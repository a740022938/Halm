"""运行日志：按天落文件到 data/logs/，记录工具调用与异常，排障用。

三层各管一段，别混：
  · 本模块 `agent-YYYYMMDD.log` —— **程序级**：启动横幅、崩溃栈、Qt 告警、工具账、
    内部故障。出了「点了没反应 / 一闪就没了」这类问题，先翻这里。
  · `core/runtime/observe.py`（`var/log/`）—— **会话级**：一轮一行的指标、错误码账。
    想知道「这轮为什么慢/为什么失败」翻那儿。
  · 子进程各自的日志（`mcp-*.log` / `engine-*.log` / `browser-host.err.log`）—— 它们自己写，
    本模块不碰、也不清。
"""
import json
import os
import sys
import threading
import time
import traceback
from pathlib import Path

from core.infra import config


def log_dir() -> Path:
    """日志往哪个目录写。

    环境变量 `AGENT_LOG_DIR` 优先——回归脚本会把它指到临时目录。
    不这么做的话，测试里那些「故意造出来的假错误」（模型 500、命令失败、
    收尾落盘失败）会跟真运行混进同一份 `agent-YYYYMMDD.log`：
    真出问题时翻日志，半屏是 mock 的账，排障先得扒一遍垃圾。
    """
    env = (os.environ.get("AGENT_LOG_DIR") or "").strip()
    if env:
        p = Path(env)
        p.mkdir(parents=True, exist_ok=True)
        return p
    return config.data_dir("logs")


def log(message: str) -> None:
    path = log_dir() / f"agent-{time.strftime('%Y%m%d')}.log"
    with path.open("a", encoding="utf-8") as f:
        f.write(f"[{time.strftime('%H:%M:%S')}] {message}\n")


_RECENT: list[tuple[float, str, str, str]] = []
_RECENT_KEEP = 50

# 可观测层（S7j）挂上来的口子：每记一条内部故障，顺带告诉它一声（它负责落
# errors.jsonl、算错误码的检索面）。设成回调而不是直接 import，
# 是为了让日志层不依赖 runtime（否则 logging → runtime → bus → logging 成环）。
ON_PROBLEM = None


def problem(where: str, exc: object) -> str:
    """记一条「本该办成、实际没办成」的内部故障：一条进日志，同时留一份在内存里。

    用在兜底路径上（读配置文件、删临时记录、杀进程、存会话）。这些位置为什么不能
    raise：抛出去会把上层一整个动作带塌，本来只是「这一小步没成」。

    为什么也不能 `except: pass`——#218 的教训：`stop()` 里静默 `return False`，
    端口没放、服务还活着，界面上却写着「已关闭」，事后无任何痕迹可查。折中是
    **调用方照旧降级，但这件事留下名字**：`[problem] core.searxng.stop —— ...`
    一行进当天日志，内存里留最近 50 条给自检和测试看。

    where 用「模块.函数」的点分名，别写中文句子——日志要能 grep。

    返回这条故障的**错误码**（S7j）：同一个 where 永远是同一个码，凭码能翻全链路。
    码缀在行尾而不是行首，老日志的老格式 grep 习惯不受影响。
    """
    from core.infra import errcode
    detail = exc if isinstance(exc, str) else f"{type(exc).__name__}: {exc}"
    detail = " ".join(str(detail).split())[:300] or "-"
    code = errcode.code_for(where)
    _RECENT.append((time.time(), where, detail, code))
    del _RECENT[:-_RECENT_KEEP]
    try:
        log(f"[problem] {where} —— {detail} · {code}")
    except OSError:
        pass          # 连日志都写不成就算了，别在兜底路径上再抛一次
    hook = ON_PROBLEM
    if hook is not None:
        try:
            hook(where, detail, code)
        except Exception:        # silent-ok: 观测层自己的故障不许把「原本只是降级」的路径变成抛异常
            pass
    return code


def recent_problems(limit: int = 20) -> list[dict]:
    """最近的内部故障（新的在后）。给测试、自检、排障用。"""
    items = _RECENT[-max(1, int(limit)):]
    return [{"time": t, "where": w, "detail": d, "code": c} for t, w, d, c in items]


def clear_problems() -> None:
    """清空内存里的那份（测试之间要互相隔离）。日志文件不动。"""
    _RECENT.clear()


def log_exec(name: str, ok: bool, kind: str, elapsed: float,
             out_len: int, cached: bool, args: dict | None = None) -> None:
    """工具执行账本：一行结构化记录，落当天日志（测试期随 AGENT_LOG_DIR 改道）。

    记的是排障用的硬指标：工具名、成败、失败类别、耗时、输出字节数、是否缓存命中、
    参数摘要。完整输出不进日志，免得把敏感内容和大段正文写进文件。
    """
    args_s = json.dumps(args or {}, ensure_ascii=False, sort_keys=True)[:300]
    mark = "OK" if ok else "FAIL"
    cache = " cached" if cached else ""
    line = (f"[exec] {name} {mark} kind={kind} {elapsed:.2f}s "
            f"out={out_len}B{cache} args={args_s}")
    log(line)


# ── 诊断底座（S7o-1）：崩溃痕迹 / 启动横幅 / 过期清理 ─────────────────────
#
# 为什么非要有这一层：打包态是 windowed（runw.exe），**没有控制台**——`sys.stdout` /
# `sys.stderr` 是 None。GUI 里一个槽函数抛异常，Qt 的默认行为是打到 stderr，那儿是
# 空的，于是「一点痕迹都没有」：用户只看到点了没反应、或者窗口一闪就没了，事后既没有
# 栈、也不知道是哪一版。查这类问题只能靠**事先把钩子装好**。

_SETUP_DONE = False


def _write(tag: str, text: str) -> None:
    """把一段（可能多行的）文字逐行写进当天日志，每行都带 `[tag]`。

    崩栈有几十行，不能塞成一行：排障时要能按行 grep、能看出第几行抛的。
    """
    body = str(text).replace("\r\n", "\n").rstrip("\n")
    for ln in (body.split("\n") or ["-"]):
        log(f"[{tag}] {ln}")


def banner_lines() -> list[str]:
    """启动横幅：出事时第一眼要回答「这是哪一版、跑在什么环境」。"""
    frozen = bool(getattr(sys, "frozen", False))
    mode = "打包" if frozen else "源码"
    v = sys.version_info
    return [
        f"[启动] Halm {config.APP_VERSION} · {mode} · Python {v.major}.{v.minor}.{v.micro}"
        f" · {sys.platform} · pid={os.getpid()}",
        f"[启动] 解释器 {sys.executable or '?'}",
        f"[启动] 数据根 {config.DATA_DIR}",
        f"[启动] 日志 {log_dir()}",
        f"[启动] 参数 {list(sys.argv[1:])}",
    ]


def _hook_except(exc_type, exc, tb) -> None:
    """主线程未捕获异常：整段栈进日志，再交回系统默认处理器。"""
    try:
        _write("crash", f"{getattr(exc_type, '__name__', 'Exception')}: {exc}")
        _write("crash", "".join(traceback.format_exception(exc_type, exc, tb)))
    except OSError:
        pass          # silent-ok: 连日志都写不成时没有可修复的动作，别在崩溃路径上再抛一次
    try:
        sys.__excepthook__(exc_type, exc, tb)
    except Exception:     # silent-ok: windowed 下 stderr 是 None，默认处理器自己也会哑，这里只兜住不许再炸
        pass


def _hook_thread(args) -> None:
    """子线程里没接住的异常（后台线程、定时器、下载器都走这条）。"""
    name = getattr(getattr(args, "thread", None), "name", "?")
    try:
        _write("crash", f"线程 {name} 里没接住："
                        f"{getattr(args.exc_type, '__name__', 'Exception')}: {args.exc_value}")
        _write("crash", "".join(traceback.format_exception(
            args.exc_type, args.exc_value, args.exc_traceback)))
    except OSError:
        pass          # silent-ok: 同上，兜底路径不能二次抛出


def qt_message(mode, ctx, msg) -> None:
    """Qt 自己的告警（GUI 层用 `qInstallMessageHandler` 挂上来）。

    只记 warning 及以上：qDebug/qInfo 在发行态本就是噪声，记了反而把真线索冲淡。
    mode：0=Debug 1=Warning 2=Critical 3=Fatal 4=Info
    """
    level = {0: "debug", 1: "warn", 2: "critical", 3: "fatal", 4: "info"}.get(
        int(mode.value) if hasattr(mode, "value") else int(mode), "qt")
    if level in ("debug", "info"):
        return
    where = ""
    try:
        if ctx is not None and getattr(ctx, "file", None):
            where = f" ({Path(ctx.file).name}:{ctx.line})"
    except Exception:     # silent-ok: 上下文对象是 Qt 侧给的，取不到位置就别带，不影响这句告警本身
        where = ""
    try:
        _write(f"qt.{level}", f"{msg}{where}")
    except OSError:
        pass          # silent-ok: Qt 告警写不成不重试，再抛会把 Qt 的事件循环带塌


def prune(keep_days: int = 14) -> list[str]:
    """删过期的 `agent-*.log`（**只动自己写的这些**）。

    别人的日志（`mcp-*.log` / `engine-*.log` / `browser-host.err.log`）一律不碰：
    那是子进程正在追加的句柄，Windows 上删正在写的文件会报错；它们各自有收尾策略。
    """
    folder = log_dir()
    cut = time.time() - max(1, int(keep_days)) * 86400
    killed: list[str] = []
    for p in folder.glob("agent-*.log"):
        try:
            if p.stat().st_mtime < cut:
                p.unlink()
                killed.append(p.name)
        except OSError:   # silent-ok: 单个文件删不掉（被子进程占着）就跳过，下次再清
            continue
    return killed


def setup(*, keep_days: int = 14) -> dict:
    """起壳装一次：横幅 + 两个 excepthook + 清过期。返回「装了什么」，给自检和测试看。

    幂等：重复调不会重复写横幅。Qt 的处理器**不在这里装**——core 层不该认识 Qt，
    由 `app.py` 把 `qt_message` 交给 `qInstallMessageHandler`。
    """
    global _SETUP_DONE
    info = {"banner": False, "hooks": False, "pruned": []}
    if not _SETUP_DONE:
        for line in banner_lines():
            try:
                log(line)
            except OSError:
                pass      # silent-ok: 磁盘满/权限问题不该挡住起壳，界面照常起
        sys.excepthook = _hook_except
        if hasattr(threading, "excepthook"):
            threading.excepthook = _hook_thread
        _SETUP_DONE = True
        info["banner"] = True
        info["hooks"] = True
    info["pruned"] = prune(keep_days)
    return info


def for_diag() -> dict:
    """给诊断包用的自我描述：现在这套日志落在哪、开了几天、有多少。"""
    folder = log_dir()
    files = []
    try:
        for p in sorted(folder.glob("agent-*.log")):
            try:
                files.append({"name": p.name, "bytes": p.stat().st_size})
            except OSError:   # silent-ok: 单个文件量不到大小就跳过，界面少算一格不算错
                continue
    except OSError:           # silent-ok: 日志目录整个读不到时返回空清单，这一页不该因此弹错
        pass
    return {"dir": str(folder), "files": files, "recent": recent_problems(50)}

