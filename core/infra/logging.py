"""运行日志：按天落文件到 data/logs/，记录工具调用与异常，排障用。"""
import json
import os
import time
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
