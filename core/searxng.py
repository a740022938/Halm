"""本地 SearXNG 的看护：要用了就探一下，没起来就替你拉起来。

为什么放在 core 而不是启动脚本里：界面打开、CLI、以后定时任务都该共用同一套逻辑，
而且「本机搜索」这件事跟界面无关。

约定：
    web.searxng_url  SearXNG 地址，默认 http://127.0.0.1:8888
    web.autostart    没响应时是否自动拉起（False 就只探不用）
    web.home         SearXNG 所在目录，run.py 与 settings.yml 在里面

拉起用的是那套独立 venv（<home>\\.venv），不碰 Agent 自己的依赖。
"""
import json
import os
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

from core.infra.logging import problem

DEFAULT_URL = "http://127.0.0.1:8888"
STATE: dict = {"tried": None, "ok": None, "why": ""}   # 本进程只尝试拉起一次


def _cfg(cfg: dict = None) -> dict:
    if cfg is not None:
        return dict(cfg.get("web") or {})
    try:
        from core.infra import config

        return dict((config.load().get("web") or {}))
    except Exception:                                       # noqa: BLE001
        return {}


def url(cfg: dict = None) -> str:
    return ((_cfg(cfg).get("searxng_url") or DEFAULT_URL)).rstrip("/")


def ping(cfg: dict = None, timeout: float = 2.0) -> bool:
    """只问一句「在不在」，不查东西（查东西费引擎额度、也慢）。"""
    try:
        req = urllib.request.Request(url(cfg) + "/", headers={"User-Agent": "halm"})
        from core import httpopener
        with httpopener.open(url(cfg), req, timeout) as r:
            return r.status == 200
    except Exception:                                       # noqa: BLE001
        return False


def _fix_moji(s: str) -> str:
    """修「UTF-8 被当 latin-1 解」的乱码标题。

    个别引擎（bing 系）把中文页面的 UTF-8 字节当 latin-1 编码回给 SearXNG，
    屏幕上是 `å¾®ä¿¡ï¼Œæ˜¯...` 这种。这种标题一进资料段，模型读不懂、用户也认不出，
    直接拖垮「这条来源可不可信」的判断。只在**明显是乱码**时才动，别误伤正常英文。
    """
    if not isinstance(s, str) or not s:
        return s
    if not any(ch in s for ch in ("å", "æ", "ç", "ï¼", "ã")):
        return s
    try:
        fixed = s.encode("latin-1", "ignore").decode("utf-8", "ignore")
    except Exception:                                       # noqa: BLE001
        return s
    # 只有修出来「更像中文」时才采用：至少要出现一个汉字，且不比原来短一半
    if any("\u4e00" <= ch <= "\u9fa5" for ch in fixed) and len(fixed) >= len(s) // 2:
        return fixed
    return s


def search(query: str, cfg: dict = None, count: int = 6, language: str = "zh-CN",
           time_range: str = None) -> dict:
    """直接查一次，返回 SearXNG 的原始 JSON。给脚本和测试用。"""
    params = {"q": query, "format": "json", "language": language}
    if time_range:
        params["time_range"] = time_range
    req = urllib.request.Request(
        f"{url(cfg)}/search?" + urllib.parse.urlencode(params),
        headers={"User-Agent": "halm/0.1"},
    )
    from core import httpopener
    with httpopener.open(url(cfg), req, 25) as r:
        data = json.loads(r.read().decode("utf-8", "replace"))
    for it in (data.get("results") or []):
        for k in ("title", "content"):
            if isinstance(it.get(k), str):
                it[k] = _fix_moji(it[k])
    return data


def _python_of(home: Path) -> Path:
    return home / ".venv" / ("Scripts/python.exe" if sys.platform == "win32" else "bin/python")

def _child_env() -> dict:
    """给 SearXNG 子进程的环境：把当前可达的代理塞进标准代理变量。

    它用 requests 抓各引擎，认 `HTTPS_PROXY / HTTP_PROXY`（大小写都认）。
    没开代理时 `proxy.detect()` 返回空表，这里就不设，保持直连。
    """
    env = dict(os.environ)
    try:
        from core import proxy
        px = proxy.detect()
        u = (px or {}).get("https") or (px or {}).get("http") or ""
        if u and "://" not in u:
            u = "http://" + u       # 注册表里存的是 host:port，requests 要带 scheme
        if u:
            for k in ("HTTP_PROXY", "HTTPS_PROXY", "http_proxy", "https_proxy"):
                env[k] = u
            env.setdefault("NO_PROXY", "127.0.0.1,localhost")
            env.setdefault("no_proxy", "127.0.0.1,localhost")
            env.setdefault("ALL_PROXY", u)
    except Exception:                                       # noqa: BLE001
        pass                     # silent-ok: 探测失败就当没代理，直连；不挡拉起
    return env


def ensure(cfg: dict = None) -> dict:
    """确保能用。返回 {'ok': bool, 'started': bool, 'why': str}。"""
    c = _cfg(cfg)
    if ping(cfg):
        STATE.update(tried=None, ok=True, why="已经在跑")
        return {"ok": True, "started": False, "why": "已经在跑"}

    if not c.get("autostart", True):
        STATE.update(ok=False, why="没响应，且 web.autostart 关着")
        return {"ok": False, "started": False, "why": STATE["why"]}

    if STATE.get("tried") is not None:                      # 这一轮已经试过了，别反复拉
        return {"ok": False, "started": False, "why": STATE.get("why") or "上次拉起失败"}

    home = Path(c.get("home") or "~/searxng").expanduser()
    run_py = home / "run.py"
    py = _python_of(home)
    if not run_py.is_file():
        STATE.update(tried=time.time(), ok=False,
                     why=f"没找到 {run_py}（web.home 配错了？）")
        return {"ok": False, "started": False, "why": STATE["why"]}
    if not py.is_file():
        STATE.update(tried=time.time(), ok=False,
                     why=f"没找到 SearXNG 的 venv：{py}")
        return {"ok": False, "started": False, "why": STATE["why"]}

    kwargs = {
        "cwd": str(home),
        "stdout": subprocess.DEVNULL,
        "stderr": subprocess.DEVNULL,
        "stdin": subprocess.DEVNULL,
        # 它自己去外网抓结果，而它不吃 Halm 那套 urllib opener：不给环境变量，
        # 开着的代理对它是隐形的，各引擎全 timeout，搜出来 0 条（实测：
        # unresponsive_engines = duckduckgo/google cse/wikipedia 全 timeout）。
        # 引擎全死时它不报错，只回空列表——上层看起来"搜过了但没结果"，最容易被编。
        "env": _child_env(),
    }
    if sys.platform == "win32":
        # CREATE_NO_WINDOW：python.exe 是控制台程序，不给这个标志就会弹一个黑框
        # CREATE_NEW_PROCESS_GROUP：关掉主程序时别被一起带走
        kwargs["creationflags"] = 0x08000000 | 0x00000200
    else:
        kwargs["start_new_session"] = True
    try:
        subprocess.Popen([str(py), str(run_py)], **kwargs)
    except Exception as e:                                  # noqa: BLE001
        STATE.update(tried=time.time(), ok=False, why=f"拉起失败：{e}")
        return {"ok": False, "started": False, "why": STATE["why"]}

    # Flask 启动要读配置、注册引擎，给它 12 秒
    for _ in range(24):
        time.sleep(0.5)
        if ping(cfg):
            STATE.update(tried=time.time(), ok=True, why="刚拉起来")
            return {"ok": True, "started": True, "why": "刚拉起来"}

    STATE.update(tried=time.time(), ok=False,
                 why=f"拉起来了但 12 秒内没响应，看看 {home / 'err.log'}")
    return {"ok": False, "started": False, "why": STATE["why"]}


_WMIC = ["wmic", "process", "where", "name='python.exe'", "get", "ProcessId,CommandLine"]
_CIM = ["powershell", "-NoProfile", "-NonInteractive", "-Command",
        "Get-CimInstance Win32_Process -Filter \"name='python.exe'\" | "
        "ForEach-Object { \"$($_.ProcessId)`t$($_.CommandLine)\" }"]


def _run(args: list) -> str:
    """跑一条列进程的命令，拿回文本。

    `text=True` 的默认是 utf-8 **严格**解，而这两个工具的输出都是控制台代码页
    （中文系统 = GBK）。命令行里带一个中文，读线程就抛 UnicodeDecodeError，
    `run()` 不抛异常、把 stdout 留成 None，随后 splitlines() 撞 AttributeError。
    所以这里明写 encoding/errors —— 跟 system.py / shell.py 对齐（见 #218）。
    """
    # CREATE_NO_WINDOW：主程序是 pythonw 起的、没有控制台，wmic / powershell 都是
    # 控制台程序，不给这个标志就会现开一个黑框闪一下（「停止时冒黑框」）。2027-01-02
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0) if sys.platform == "win32" else 0
    return subprocess.run(args, capture_output=True, text=True, timeout=15,
                          encoding="utf-8", errors="replace",
                          creationflags=flags).stdout or ""


def _py_procs() -> dict:
    """{pid: 命令行}。先问 wmic，问不出来再走 PowerShell CIM。

    为什么要两条：wmic 从 Win11 24H2 起被微软默认从系统里移除（要手动装回「WMIC」
    可选功能），只剩它的机器会越来越少；但 CIM 得起一个 PowerShell，慢一秒左右。
    先快后慢：wmic 能答就用它，答不出（不存在 / 被裁掉）再退 CIM，别让「停不掉」
    这种静默失败换个原因又回来一次。
    """
    procs = {}
    for line in _run(_WMIC).splitlines():
        line = line.strip()
        if not line or "processid" in line.lower():
            continue
        pid = line.split()[-1]                    # wmic 的形状是「命令行…… pid」
        if pid.isdigit():
            procs[pid] = line
    if procs:
        return procs
    for line in _run(_CIM).splitlines():          # CIM 那条自己排版成「pid<TAB>命令行」
        pid, _, cmd = line.strip().partition("\t")
        if pid.isdigit() and cmd.strip():
            procs[pid] = cmd
    return procs


def stop(cfg: dict = None) -> bool:
    """把本机这个实例停掉（只认 cmdline 里带 searxng 的 python 进程）。"""
    try:
        if sys.platform != "win32":
            return False
        killed = False
        for pid, cmdline in _py_procs().items():
            if "searxng" in cmdline.lower() and "run.py" in cmdline:
                subprocess.run(["taskkill", "/PID", pid, "/F"],
                               capture_output=True, timeout=10,
                               creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
                killed = True
        return killed
    except Exception as e:                                  # noqa: BLE001
        # #218 的老坑：这里静默 False，界面写「已停」而进程还在。现在至少留痕。
        problem("core.searxng.stop", e)
        return False
