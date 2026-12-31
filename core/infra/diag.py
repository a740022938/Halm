"""诊断包：把排障要用的东西收成一个 zip，一次交出去。

为什么要有它：用户在手机上说「刚才那一下没反应」，另一边要判断是哪一版、什么环境、
日志里有没有痕迹。让他自己去 `data/logs` 里翻文件名、一个个发过来，来回三四轮还
凑不齐——还常常发错那天的文件。收成一个包，一次到位。

包里有什么、各管什么：

| 条目 | 回答什么问题 |
|---|---|
| `env.txt` | 哪一版、什么系统、哪张卡哪个驱动、盘还剩多少、装了几台引擎 |
| `logs/agent-*.log` | 程序级痕迹：启动横幅、崩溃栈、Qt 告警、工具账、内部故障（**正文脱敏**，见下） |
| `logs/mcp-*.log` `engine-*.log` | 子进程自己的账——插头起不来、引擎没响应都在这儿 |
| `obs/metrics.jsonl` | 一轮一行：这轮为什么慢、为什么失败 |
| `obs/errors.jsonl` | 故障一处一行，带 `HALM-E-…` 稳定码 |
| `obs/trace/*.jsonl` | 最近三个会话的事件流水（压到尾部，不带全量） |
| `config.json` | 配置（密钥/令牌/密码一律打成 `***`） |
| `problems.txt` | 内存里最近 50 条内部故障（还没落盘的那些） |
| `README.txt` | 上面这些的说明，将来自己翻也看得懂 |

两条硬规矩：
  · **不装依赖**——`zipfile` 是标准库，打包态也不用额外带东西；
  · **单文件截尾**——每个文本最多带尾部 2MB（日志是追加写的，要的是"刚出事那段"）。
"""
from __future__ import annotations

import json
import os
import platform
import re
import shutil
import subprocess
import sys
import time
import zipfile
from pathlib import Path

from core.infra import config, home
from core.infra import logging as runlog

TAIL_BYTES = 2 * 1024 * 1024          # 单个文本最多带的字节数（取尾部）

_EXACT_SECRET = {"token", "secret", "password", "passwd", "authorization",
                 "cookie", "credential", "session_id"}
_SUB_SECRET = ("api_key", "apikey", "api-key", "access_key", "secret_key",
               "private_key", "auth_token", "api_secret")
# 「别打码」的名单：`max_tokens` / `token_budget` / `tokenizer` 这些名字里带 token，
# 但它们是**参数**不是密钥——把上下文长度打掉，排障时就少了最要紧的一个数。
_NOT_SECRET = ("max_token", "min_token", "token_budget", "token_limit",
               "token_count", "num_token", "tokens", "tokeniz")


def _looks_secret(name: str) -> bool:
    """键名像不像装密钥的。宁可多打几个码，但**不能把参数打残**。"""
    low = str(name or "").lower()
    if any(bad in low for bad in _NOT_SECRET):
        return False
    if low in _EXACT_SECRET:
        return True
    if any(h in low for h in _SUB_SECRET):
        return True
    return "token" in low



def _mask_string(s: str) -> str:
    """长串「密钥形状」的字符串也打码：sk-xxx、32 位以上的纯字母数字串。"""
    t = s.strip()
    if t.startswith("sk-") and len(t) >= 12:
        return "***"
    if len(t) >= 24 and t.replace("-", "").replace("_", "").isalnum() and " " not in t:
        return "***"
    return s


def mask(obj):
    """递归打码：值不动结构、结构不动键名，只把「像密钥的东西」换成 ***。"""
    if isinstance(obj, dict):
        return {k: ("***" if _looks_secret(k) else mask(v)) for k, v in obj.items()}
    if isinstance(obj, list):
        return [mask(v) for v in obj]
    if isinstance(obj, str):
        return _mask_string(obj)
    return obj


# --------------------------------------------------------------------------- #
# 日志正文脱敏（#7）
# --------------------------------------------------------------------------- #
# config.json 早就打码了，但**日志正文没打**：`[exec] run_shell OK … args={"command":
# "Get-ChildItem …"}` 里就可能是对话里让它干的原话、write_file 的整篇内容、grep 的
# 搜索词。诊断包是要发给别人的，所以导出时过一道。
#
# 边界（2026-01-01 定，写死在这儿免得以后有人随手放宽）：
#   · **落盘日志一个字节不动**——本地排障还要翻全量，只清洗要进包的那份；
#   · 键名全留、结构全留——看得出调了哪个工具、参数叫什么名字；
#   · 短值原样（≤40 字）——路径、模式名、数字、布尔都在；
#   · 长值截成「前 24 字…（共 N 字）」——知道它塞了多大一坨，塞的是什么不带走；
#   · 像密钥的键/值一律 ***（复用 mask 那套判据，不另立一套口径）。
_LONG_ARG = 40          # 参数值超过这么长就截
_KEEP_HEAD = 24         # 截的时候留几十个字当锚：命令前 24 字才认得出是干嘛的
_MAX_LINE = 2000        # 单行硬顶：再长一律截，防将来别处塞大段正文进来
_ARG_RE = re.compile(r"args=(\{.*)")
_JSON = json.JSONDecoder()


def _short(s: str) -> str:
    """长串截成「前 24 字…（共 N 字）」。换行压成 \\n，一行别炸成多行。"""
    t = str(s).replace("\r", "").replace("\n", "\\n")
    if len(t) <= _LONG_ARG:
        return t
    return "%s…（共 %d 字）" % (t[:_KEEP_HEAD], len(t))


def _scrub_json(obj):
    """和 mask 同构，但长字符串也截——打码只管密钥，这里还管内容。"""
    if isinstance(obj, dict):
        return {k: ("***" if _looks_secret(k) else _scrub_json(v)) for k, v in obj.items()}
    if isinstance(obj, list):
        return [_scrub_json(v) for v in obj]
    if isinstance(obj, str):
        return _mask_string(_short(obj))
    return obj


def scrub_line(line: str) -> str:
    """一行日志过一遍：`args={...}` 拆出来洗干净，其余原样（只有超长才截）。"""
    if len(line) > _MAX_LINE:
        line = line[:_MAX_LINE] + "…（此行共 %d 字，诊断包已截断）\n" % len(line)
    m = _ARG_RE.search(line)
    if not m:
        return line
    head, raw = line[:m.start(1)], m.group(1)
    try:
        obj, end = _JSON.raw_decode(raw)
    except ValueError:
        # 解不开（参数里带裸换行、或几行糊在一起）→ 整段不带，但把长度留下
        return head + "**<解不开，共 %d 字，整段不带>**\n" % len(raw)
    return head + json.dumps(_scrub_json(obj), ensure_ascii=False) + raw[end:]


def scrub_text(text: str) -> str:
    """逐行洗。非 args 的行原样保留——启动横幅、引擎起停、崩溃栈都要能读。"""
    return "\n".join(scrub_line(ln) for ln in text.splitlines())


def scrub_bytes(data: bytes) -> bytes:
    """把要进包的那份文本洗一遍。解不成文本（二进制、被尾巴截断的半个字）也不硬来。"""
    try:
        text = data.decode("utf-8", "replace")
    except Exception:        # noqa: BLE001  silent-ok: 上面给了 replace，理论上不会抛
        return data
    return scrub_text(text).encode("utf-8")


def _gpu() -> str:
    exe = shutil.which("nvidia-smi")
    if not exe:
        return "没有 nvidia-smi（核显，或驱动没装）"
    try:
        r = subprocess.run([exe, "--query-gpu=name,driver_version,memory.total",
                            "--format=csv,noheader"],
                           capture_output=True, text=True, timeout=5)
    except (OSError, subprocess.SubprocessError) as e:
        return f"查不了：{type(e).__name__}: {e}"
    out = (r.stdout or "").strip().replace("\r", "")
    if not out:
        return f"没返回（exit={r.returncode}）"
    return " | ".join(ln.strip() for ln in out.split("\n") if ln.strip())


def _engines() -> str:
    folder = home.ROOT / "engines"
    try:
        names = [p.name for p in sorted(folder.iterdir()) if p.is_dir()]
    except OSError:
        return "没有 engines 目录"
    return f"{len(names)} 台：{'、'.join(names)}" if names else "空"


def _disk(label: str, p: Path) -> str:
    try:
        u = shutil.disk_usage(str(p))
    except OSError as e:
        return f"{label} {p} 读不到：{type(e).__name__}"
    return f"{label} {p} 剩 {u.free // 1024 ** 3} GB / 共 {u.total // 1024 ** 3} GB"


def env_text() -> str:
    """环境快照：判断「是不是这一版、是不是这张卡、盘是不是满了」用。"""
    v = sys.version_info
    mode = "打包" if getattr(sys, "frozen", False) else "源码"
    lines = [
        f"Halm {config.APP_VERSION} · {mode} · pid={os.getpid()}",
        f"Python {v.major}.{v.minor}.{v.micro} · {platform.python_implementation()} · {sys.platform}",
        f"解释器 {sys.executable or '?'}",
        f"系统 {platform.platform()}",
        f"机器 {platform.node()} · CPU {platform.processor() or '?'} · 核 {os.cpu_count()}",
        f"数据根 {config.DATA_DIR}",
        f"日志 {runlog.log_dir()}",
        _disk("数据盘", Path(config.DATA_DIR)),
        _disk("程序盘", home.ROOT),
        f"GPU {_gpu()}",
        f"引擎 {_engines()}",
        f"打包时间 {time.strftime('%Y-%m-%d %H:%M:%S')}",
    ]
    return "\n".join(lines) + "\n"


def _tail(p: Path, limit: int) -> bytes:
    """读文件尾部 `limit` 字节（超长时从头截断，并留一行标注）。"""
    try:
        size = p.stat().st_size
        with p.open("rb") as f:
            if size > limit:
                f.seek(size - limit)
                data = f.read(limit)
                return ("[诊断包] 这个文件原有 %d 字节，只带最后 %d 字节\n" % (size, limit)
                        ).encode("utf-8") + data
            return f.read()
    except OSError as e:
        return f"[读不到：{type(e).__name__}]".encode("utf-8")


def _pick_logs() -> list[Path]:
    """挑要带走的日志：自己那份最近三天 + 子进程各自的（各限最新 8 个）。"""
    picked: list[Path] = []
    folder = runlog.log_dir()
    try:
        mine = sorted(folder.glob("agent-*.log"),
                      key=lambda p: p.stat().st_mtime, reverse=True)[:3]
        picked.extend(mine)
    except OSError:   # silent-ok: 自己那份读不到就不带它，其余条目照样能打出去
        pass
    for pattern in ("mcp-*.log", "engine-*.log", "browser-host.err.log"):
        try:
            found = sorted(folder.glob(pattern),
                           key=lambda p: p.stat().st_mtime, reverse=True)[:8]
        except OSError:   # silent-ok: 某一类子进程日志挑不出来时跳过这一类，别让整包打不成
            continue
        picked.extend(found)
    return picked


_README = """Halm 诊断包

env.txt            环境快照：版本 / 系统 / 显卡与驱动 / 磁盘余量 / 引擎清单
config.json        配置（密钥、令牌、密码已打成 ***）
problems.txt       最近 50 条内部故障（带错误码）
logs/agent-*.log   程序自己的日志：启动横幅、崩溃栈、Qt 告警、工具账
                   （正文已脱敏：工具参数里的长内容截成「前 24 字…（共 N 字）」，
                    像密钥的键和值一律 ***；本地那份日志一字未改）
logs/mcp-*.log     插头进程的日志
logs/engine-*.log  引擎进程的日志
obs/metrics.jsonl  一轮一行的指标（步数 / 工具 / 失败 / 耗时）
obs/errors.jsonl   故障一处一行，带 HALM-E-… 稳定码
obs/trace/*.jsonl  最近三个会话的事件流水

日志是追加写的，单文件只带尾部 2MB —— 要找「刚出事那段」往文件末尾看。
"""


def collect(*, tail: int = TAIL_BYTES) -> dict[str, bytes]:
    """把该带走的东西全收进内存（键是包内路径）。导出与测试都走它。"""
    items: dict[str, bytes] = {}
    items["README.txt"] = _README.encode("utf-8")
    items["env.txt"] = env_text().encode("utf-8")
    items["config.json"] = json.dumps(mask(config.load()), ensure_ascii=False,
                                      indent=2).encode("utf-8")

    rows = runlog.recent_problems(50)
    lines = ["时间\t错误码\t位置\t详情"]
    for r in rows:
        lines.append(f"{time.strftime('%Y-%m-%d %H:%M:%S', time.localtime(r['time']))}"
                     f"\t{r['code']}\t{r['where']}\t{r['detail']}")
    items["problems.txt"] = scrub_text("\n".join(lines) + "\n").encode("utf-8")

    for p in _pick_logs():
        items[f"logs/{p.name}"] = scrub_bytes(_tail(p, tail))

    obs = home.ROOT / "var" / "log"
    for name in ("metrics.jsonl", "errors.jsonl"):
        p = obs / name
        if p.is_file():
            items[f"obs/{name}"] = scrub_bytes(_tail(p, tail))
    trace_dir = obs / "trace"
    if trace_dir.is_dir():
        try:
            recent = sorted(trace_dir.glob("*.jsonl"),
                            key=lambda p: p.stat().st_mtime, reverse=True)[:3]
        except OSError:
            recent = []
        for p in recent:
            # 会话流水比日志啰嗦得多（一个会话能到几 MB），只带尾部 512KB：
            # 要的是"出事前最后那段"，不是全程流水账。
            items[f"obs/trace/{p.name}"] = scrub_bytes(_tail(p, min(tail, 512 * 1024)))
    return items


def export(dest: Path | None = None) -> Path:
    """打一个诊断包，返回 zip 的绝对路径。默认落在 `data/diagnostics/`。"""
    folder = Path(dest) if dest else Path(config.data_dir("diagnostics"))
    folder.mkdir(parents=True, exist_ok=True)
    out = folder / ("Halm-诊断-" + time.strftime("%Y%m%d-%H%M%S") + ".zip")
    items = collect()
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
        for rel, data in items.items():
            z.writestr(rel, data)
    return out


def size_text(n: int) -> str:
    n = max(0, int(n or 0))
    if n >= 1024 ** 2:
        return f"{n / 1024 ** 2:.1f} MB"
    if n >= 1024:
        return f"{n / 1024:.0f} KB"
    return f"{n} B"
