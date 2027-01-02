# -*- coding: utf-8 -*-
"""下载器（FreeDL）的客户端：**壳里唯一一处「跟下载队列说话」的地方**。

FreeDL 整个内置在壳里（代码 `mcp/freedl/app/`、数据 `data/freedl/`、
内核 `engines/freedl/tools/`），它自己是一台本地 HTTP 服务（`app/api.py`，18 个端点）。
模块分工：

* `mcp/freedl_server.py` —— 给**模型**用的插头，把队列翻成中文句子；
* 本文件 —— 给**界面**用的，同一批端点，取结构化数据（列表 / 进度 / 历史 / 动作）；
* `core/dlengine.py` —— 只管 yt-dlp 那个 exe 的版本；
* `core/download.py` —— 拉单个文件（拉模型权重），不进用户可见的下载列表。

**为什么界面也走 HTTP，而不是进程内 import `app/`：**
FreeDL 是作业制 + 后台线程池，进程内再 import 一份等于两套内存状态各跑各的
（它自己的 db 会双写、进度会对不上）。子进程 + HTTP 的代价是几十毫秒，
换来「下载崩了不带上壳」——这也是插头那条路一直成立的原因，两条路共用一台服务。

端口不写死：跟 `data/freedl/config.json` 的 `port` 走（`FREEDL_PORT` 环境变量优先），
兜底 18787。插头那份有一份同样口径的解析，两边读的是同一个文件，不会漂。
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request

from core.infra.home import shell_root

ROOT = shell_root()
FROZEN = bool(getattr(sys, "frozen", False))

# 壳内自带的三块：代码 / 数据 / 引擎
INNER_APP = (ROOT / "freedl" / "app") if FROZEN else (ROOT / "mcp" / "freedl" / "app")
INNER_DATA = ROOT / "data" / "freedl"
INNER_ENGINE = ROOT / "engines" / "freedl"
FREEDL_EXE = "freedl-server.exe"

# 状态字典：跟 FreeDL 的 job.status 一一对应（界面上直接念这几个词）
ST = {"queued": "排队", "running": "跑着", "paused": "暂停",
      "done": "完成", "error": "失败", "canceled": "取消"}
FINAL = ("done", "error", "canceled")
ORDER = {"running": 0, "queued": 1, "paused": 2, "error": 3, "done": 4, "canceled": 5}

LOG = os.path.join(tempfile.gettempdir(), "freedl-服务.log")

# 自己拉起来的那个后端进程句柄（S10-6）。只用于退出时兜底：优雅退出走 /api/quit，
# 它要是赖着不走，才有东西可以 terminate。别人起的后端不在这里，也就不会被我们杀。
_PROC = {"p": None}

# 问后端要到过的下载目录（S10-7）。文件里留空时用它兜住，别每轮轮询都去打一次
# `/api/config`（那边跑 find_ffmpeg_dir 要 4 秒）。
_DIR_HINT = {"v": ""}


def data_dir() -> str:
    """数据目录（`config.json` / `freedl.db` / `stats.json` 所在）。"""
    return str(INNER_DATA)


def _port_of(home: str) -> int:
    """顺序：`FREEDL_PORT` 环境变量 > `config.json` 里的 `port` > 18787。"""
    env = (os.environ.get("FREEDL_PORT") or "").strip()
    if env.isdigit():
        return int(env)
    try:
        with open(os.path.join(home, "config.json"), encoding="utf-8-sig") as f:
            p = json.load(f).get("port")
        if isinstance(p, int) and 0 < p < 65536:
            return p
        if isinstance(p, str) and p.strip().isdigit():
            return int(p.strip())
    except Exception:                       # noqa: BLE001 silent-ok: 没配置就是没配置，走兜底
        pass
    return 18787


PORT = _port_of(data_dir())
BASE = "http://127.0.0.1:%d" % PORT


# ---------------------------------------------------------------- 传输

def _req(path: str, query: dict | None = None, body: dict | None = None,
         timeout: float = 30) -> dict:
    """打一个端点。4xx 也是 JSON，读出来才算把话说清。"""
    url = BASE + path
    if query:
        url += "?" + urllib.parse.urlencode(
            {k: v for k, v in query.items() if v is not None})
    data, headers = None, {}
    if body is not None:
        data = json.dumps(body, ensure_ascii=False).encode("utf-8")
        headers["Content-Type"] = "application/json"
    req = urllib.request.Request(
        url, data=data, headers=headers,
        method="POST" if body is not None else "GET")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            raw = r.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as e:
        raw = e.read().decode("utf-8", "replace")
        try:
            return json.loads(raw or "{}")
        except ValueError:
            raise RuntimeError(f"HTTP {e.code}：{raw[:200] or e.reason}")
    except urllib.error.URLError as e:
        raise RuntimeError(f"连不上下载器（{BASE}）：{e.reason}")
    try:
        return json.loads(raw or "{}")
    except ValueError:
        raise RuntimeError(f"回的不是 JSON：{raw[:200]}")


def ping(timeout: float = 1.2) -> dict | None:
    try:
        return _req("/api/ping", timeout=timeout)
    except Exception:                       # noqa: BLE001 silent-ok: 探活失败就是「没起」，不算错
        return None


def available() -> bool:
    """服务在不在。**只探不拉**——界面每秒轮询一次，不能每次都去起进程。"""
    return ping() is not None


# ---------------------------------------------------------------- 拉起

def _start_mark() -> str:
    return os.path.join(data_dir(), ".starting")


def _claim_start(fresh: float = 60.0) -> bool:
    """抢「我正在拉起服务」的锁（跨进程有效，超时当过期）。"""
    path = _start_mark()
    try:
        if time.time() - os.path.getmtime(path) < fresh:
            return False
        os.remove(path)
    except OSError:                         # silent-ok: 没有标记文件正是常态
        pass
    try:
        os.close(os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY))
        return True
    except FileExistsError:                 # silent-ok: 抢不到=别人在起，让路
        return False
    except OSError:                         # silent-ok: 数据目录不可写，宁可多起一次
        return True


def _release_start() -> None:
    try:
        os.remove(_start_mark())
    except OSError:                         # silent-ok: 删不掉只让下次多等一会儿
        pass


def _server_cmd() -> list:
    """源码态用壳自己的解释器跑 `server.py`；打包态换成后端自己的 exe。

    （打包后 `sys.executable` 是 Halm.exe 自己，再拿它跑 `server.py` 只会把主壳
    重开一遍、参数对不上、静默退出。）

    `--no-browser`：后端默认起完会自己开一个浏览器页，那是它独立运行时的入口。
    壳内已经有「下载器」页了，由壳拉起时再弹一个 Edge 就是重复入口（S10-6 现场：
    关掉 Halm 后浏览器里还留着一张 127.0.0.1:18787 的 FreeDL 页）。
    """
    if FROZEN:
        return [str(ROOT / "freedl" / FREEDL_EXE), "--no-browser"]
    return [sys.executable, "server.py", "--no-browser"]


def ensure(timeout: float = 40.0) -> tuple[bool, str]:
    """探活；没起就拉起来。返回 (ok, 一句说明)。

    懒拉起而不是常驻：没人用它就不该占端口，跟 MCP 进程懒启动一个道理。
    """
    if ping():
        return True, ""
    if not _claim_start():
        t0 = time.time()
        while time.time() - t0 < timeout:
            time.sleep(0.35)
            if ping():
                return True, "有另一个进程正在起它，等到了"
        return False, (f"有别的进程正在拉起服务，等了 {timeout:.0f} 秒没通。"
                       f"端口 {PORT} 可能被占，看日志：{LOG}")
    cmd = _server_cmd()
    env = dict(os.environ,
               FREEDL_DATA=str(INNER_DATA),
               FREEDL_ROOT=str(INNER_ENGINE),
               FREEDL_PORT=str(PORT))
    if not os.path.isfile(cmd[0]):
        _release_start()
        return False, f"找不到下载器后端：{cmd[0]}"
    if not FROZEN and not os.path.isfile(str(INNER_APP / "server.py")):
        _release_start()
        return False, f"找不到 {INNER_APP}\\server.py"
    kw = {}
    if os.name == "nt":
        kw["creationflags"] = 0x08000000     # CREATE_NO_WINDOW，别弹黑框
    try:
        fh = open(LOG, "ab")
        _PROC["p"] = subprocess.Popen(cmd, cwd=str(INNER_APP), env=env, stdout=fh, stderr=fh,
                                      stdin=subprocess.DEVNULL, **kw)
    except Exception as e:                  # noqa: BLE001
        _release_start()
        return False, f"拉不起来：{type(e).__name__}: {e}"
    t0 = time.time()
    while time.time() - t0 < timeout:
        time.sleep(0.35)
        if ping():
            _release_start()
            return True, f"服务本来是停的，已顺手拉起（{time.time() - t0:.1f} 秒）"
    _release_start()
    return False, (f"拉起后 {timeout:.0f} 秒没探通。端口 {PORT} 可能被别的程序占了，"
                   f"或者它自己报错——看日志：{LOG}")


def _kill_pid(pid: int) -> bool:
    """按 pid 硬收（只在 ping 已经确认「端口上那一台自称 FreeDL」之后才用）。"""
    try:
        if os.name == "nt":
            r = subprocess.run(["taskkill", "/PID", str(int(pid)), "/F"],
                               capture_output=True, timeout=10,
                               creationflags=0x08000000)      # 不弹黑框
            return r.returncode == 0
        os.kill(int(pid), 15)
        return True
    except Exception:                       # noqa: BLE001 silent-ok: 收不掉就让上层如实报
        return False


def stop(timeout: float = 8.0) -> tuple[bool, str]:
    """退出壳时把下载器后端收掉（S10-6 / S10-11）。

    它是 `CREATE_NO_WINDOW` 起的**独立进程**，壳退出不会带走它——用户视角就是
    「Halm 都关了，下载器还在跑，浏览器里那张 127.0.0.1:18787 还活着，端口也被占着」。
    先走 `/api/quit` 让它自己收工（它会顺手带走 POT 子进程、把活跃任务标停）；
    优雅这条路走不通，再硬收。

    **不再只认「我自己起的」**（S10-11）：端口上那一台只要自报 `app=FreeDL`，就是
    本产品的组件——可能是上一版 Halm 起的、也可能是别的拷贝起的。`_PROC` 里没账
    就不碰，等于让它在 18787 上永远占着，用户根本没办法从界面里关掉它。所以顺序是：
    有账 → terminate/kill；没账 → 问 ping 要 pid → taskkill。**ping 认不出是 FreeDL
    就一律不动**，那不归我们管。
    """
    info = ping(timeout=1.0)
    if not info:
        _PROC["p"] = None
        return True, ""
    try:
        _req("/api/quit", body={}, timeout=3)
    except Exception:                       # silent-ok: 它可能先一步关了监听，不算失败
        pass
    t0 = time.time()
    while time.time() - t0 < timeout:
        time.sleep(0.3)
        if not ping(timeout=0.6):
            _PROC["p"] = None
            return True, f"后端已收（{time.time() - t0:.1f} 秒）"
    p = _PROC.get("p")
    if p is not None and p.poll() is None:
        for how, fn in (("terminate", p.terminate), ("kill", p.kill)):
            try:
                fn()
                p.wait(timeout=3)
                _PROC["p"] = None
                return True, f"优雅退出超时，已 {how}"
            except Exception:               # noqa: BLE001 silent-ok: 换下一种更硬的收法，收不掉由末尾如实报
                continue
    pid = info.get("pid")
    if pid and _kill_pid(pid) and not ping(timeout=1.0):
        _PROC["p"] = None
        return True, f"优雅退出超时，已按 pid {pid} 硬收"
    return False, f"{timeout:.0f} 秒没收掉，端口 {PORT} 仍被占着"


# ---------------------------------------------------------------- 数据面

def human_size(v) -> str:
    try:
        n = float(v)
    except (TypeError, ValueError):         # silent-ok: 给的不是数字就不显示大小（0.0 也照实念 0 B）
        return ""
    units = ["B", "KB", "MB", "GB", "TB"]
    i = 0
    while n >= 1024 and i < len(units) - 1:
        n /= 1024.0
        i += 1
    return f"{n:.0f} {units[i]}" if i == 0 else f"{n:.1f} {units[i]}"


def mmss(sec) -> str:
    try:
        s = int(float(sec))
    except (TypeError, ValueError):         # silent-ok: 剩余时间是「有就写、没就不写」，算不出来不显示
        return ""
    if s >= 3600:
        return f"{s // 3600}:{s % 3600 // 60:02d}:{s % 60:02d}"
    return f"{s // 60}:{s % 60:02d}"


def st_label(status: str) -> str:
    return ST.get(status or "", status or "?")


BAD = "\ufffd"


def _name(*cands) -> str:
    """标题三选一：标题 > 文件名 > 链接，**坏字符的往后排**。

    FreeDL 的历史里有 GBK 时代写坏的记录（标题一长串 `�`）。原样显示等于把乱码
    推给人看；宁可退回文件名、再退回链接——那两样至少还能用来认人。
    全坏的时候仍给一个（残缺总比空着强），让界面至少有一行可点。
    """
    for v in cands:
        s = str(v or "").strip()
        if s and BAD not in s:
            return s
    for v in cands:
        s = str(v or "").strip()
        if s:
            return s
    return ""


def _size_text(v) -> str:
    """大小：数字换成「1.2 GB」，已经是字符串的就原样用。

    FreeDL 的 job 里 `size` / `speed` 有时是数字、有时是它自己格式化好的
    `"1.2 GB"` / `"3.4 MB/s"`（任务跑起来之后走的是后者），两种都得吃得下——
    一律 `human_size()` 会把已经好看的字符串转成空串。
    """
    if isinstance(v, (int, float)):
        return human_size(v)
    return str(v or "").strip()


def _job(j: dict) -> dict:
    """一条任务裁成界面要的那几个字段（原样再放一份，别丢 url/file）。"""
    st = (j.get("status") or "").strip()
    eta = j.get("eta")
    if isinstance(eta, (int, float)) or str(eta or "").strip().isdigit():
        eta_text = ("剩 " + mmss(eta)) if eta not in (None, "") else ""
    else:
        eta_text = ("剩 " + str(eta).strip()) if eta else ""
    speed = _size_text(j.get("speed"))
    if speed and "/s" not in speed:
        speed += "/s"
    file_s = (j.get("file") or "").strip()
    name = _name(j.get("title"), os.path.basename(file_s), j.get("url"))
    return {
        "id": j.get("id") or "",
        "status": st,
        "status_text": st_label(st),
        "phase": str(j.get("phase") or ""),
        "percent": j.get("percent"),
        "speed_text": speed,
        "eta_text": eta_text,
        "size_text": _size_text(j.get("size")),
        "title": name,
        "file": file_s if BAD not in file_s else "",
        "url": (j.get("url") or "").strip(),
        "error": str(j.get("error") or "")[:200],
        "done": st in FINAL,
    }


def snapshot() -> dict:
    """一次把队列拉平：`{ok, why, jobs, counts, running, waiting, dir}`。

    服务没起时**不报错**——那是常态（懒拉起），界面要的是「没起」而不是一片红。
    """
    info = {"ok": False, "why": "", "jobs": [], "counts": {}, "running": 0,
            "waiting": 0, "dir": download_dir()}
    if not available():
        info["why"] = "服务没起来（点「起下载器」拉起来）"
        return info
    try:
        r = _req("/api/jobs", timeout=15)
    except Exception as e:                  # noqa: BLE001
        info["why"] = str(e)[:200]
        return info
    jobs = [_job(j) for j in (r.get("jobs") or [])]
    jobs.sort(key=lambda j: ORDER.get(j["status"], 9))
    info["ok"] = True
    info["jobs"] = jobs
    counts: dict = {}
    for j in jobs:
        counts[j["status_text"]] = counts.get(j["status_text"], 0) + 1
    info["counts"] = counts
    info["running"] = counts.get("跑着", 0)
    info["waiting"] = counts.get("排队", 0) + counts.get("暂停", 0)
    return info


def history(q: str = "") -> list:
    r = _req("/api/history", query={"q": q or ""}, timeout=20)
    rows = []
    for h in (r.get("history") or []):
        file_s = (h.get("file") or "").strip()
        rows.append({
            "at": str(h.get("time") or h.get("at") or "")[:16],
            "title": _name(h.get("title"), os.path.basename(file_s), h.get("url")),
            "file": file_s if BAD not in file_s else "",
            "size_text": _size_text(h.get("bytes", h.get("size"))),
        })
    return rows


def add(urls: list, opts: dict | None = None) -> dict:
    """把链接丢进队列（可以一次多条）。返回服务端回执，`ok=False` 时带 `error`。"""
    clean = [u.strip() for u in (urls or []) if u and u.strip()]
    if not clean:
        raise ValueError("没给链接")
    return _req("/api/download", body={"urls": clean, "opts": opts or {}}, timeout=60)


def action(jid: str, verb: str) -> dict:
    """暂停 / 继续 / 取消。"""
    if verb not in ("pause", "resume", "cancel"):
        raise ValueError("只能 pause / resume / cancel")
    if not (jid or "").strip():
        raise ValueError("要给任务 id")
    return _req("/api/" + verb, body={"id": jid.strip()}, timeout=30)


def open_path(path: str = "") -> dict:
    """在资源管理器里打开（只能开下载目录里面的）。"""
    return _req("/api/open", body={"path": (path or "").strip()}, timeout=20)


def clear_done() -> dict:
    """清掉**所有**已结束的（完成/失败/取消/暂停）——服务端只有整清，没有单条删。

    所以界面上这颗按钮不能挂在某一行上：点它会把别人那几行也一起收走。
    """
    return _req("/api/clear", body={}, timeout=30)


def download_dir() -> str:
    """下载落到哪儿。顺序：`config.json` > 问后端 > 本机现算。

    S10-4 把出厂配置里的 `download_dir` 留空（首启动在目标机现算），壳这边要是
    只读文件，界面就一直念「不知道下载落到哪儿」——S10-7 截图里那句就是它。
    后端的 `/api/config` 会走 `load_cfg()` 自愈，所以问它就等于问「最终用哪个」。
    """
    try:
        with open(os.path.join(data_dir(), "config.json"), encoding="utf-8-sig") as f:
            v = (json.load(f).get("download_dir") or "").strip()
            if v:
                return v
    except Exception:                       # noqa: BLE001 silent-ok: 没配置就往下一档
        pass
    if _DIR_HINT["v"]:
        return _DIR_HINT["v"]
    try:
        v = (_req("/api/config", timeout=4).get("download_dir") or "").strip()
        if v:
            _DIR_HINT["v"] = v
            return v
    except Exception:                       # noqa: BLE001 silent-ok: 服务没起就问不到，落到现算
        pass
    try:
        return os.path.join(os.path.expanduser("~"), "Downloads", "FreeDL")
    except Exception:                       # noqa: BLE001 silent-ok: 连家目录都问不到就只剩空串
        return ""


__all__ = ["BASE", "PORT", "ST", "FINAL", "LOG", "data_dir", "ping", "available",
           "ensure", "snapshot", "history", "add", "action", "open_path",
           "clear_done", "download_dir", "human_size", "mmss", "st_label"]
