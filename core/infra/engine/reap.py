"""关壳收工：把引擎与服务的 pid 记在 `data/run/`，退出时按「温柔 → 硬停」带走（#53）。

**为什么要有这一层。** 句柄只在内存里（`EngineHost._procs`）。壳正常退出时那条收口是把
句柄逆序关掉，够用；但壳崩溃、被任务管理器结束、或者上一次退出时某台引擎 15 秒没理
`CTRL_BREAK`，内存账就断了——引擎还活着、显存还占着、端口还听着，用户下次看到
「8686 被占用」却找不到是谁，只能自己去任务管理器里翻。

记账要解决三件事：

1. **退出时清干净**：壳退出收口里再扫一遍 `data/run/`，hanlde 里没有的（孤儿）也带走；
2. **温柔**：和 `runtime.EngineProcess.stop` 同一口径——`CTRL_BREAK` 先请它自己收尾，
   等不到再 `terminate`，最后才 `kill`（不新发明一套）；
3. **不误杀**：pid 会被系统复用。所以记录里写下当时的 exe 全路径，动手前核对
   「现在这个 pid 的映像还是不是那支 exe」，不是就不动，只把记录删掉。

**不杀的边界**：端口被别的机器/别的工具占着，本来就不在账上，`sweep()` 不会碰它——
那不是 Halm 起的，Halm 无权关。这种情况留给界面说一句「这台是外部起的」。
"""
from __future__ import annotations

import os
import sys
import time
from pathlib import Path

from core.infra.home import DATA_DIR

_FMT = 4          # 记录文件里 pid 那一行的列数下限（pid、exe、port、起了多久）

PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
PROCESS_TERMINATE = 0x0001


def run_dir() -> Path:
    return Path(DATA_DIR) / "run"


def _safe(name: str) -> str:
    """名字进文件名之前过一遍：引擎名来自清单，但没理由信它拼路径。"""
    keep = [c for c in str(name) if c.isalnum() or c in "-_"]
    return "".join(keep) or "engine"


def pid_path(name: str) -> Path:
    return run_dir() / f"{_safe(name)}.pid"


# ---------- 记账 ----------

def record(name: str, pid: int, exe: str = "", port: int = 0) -> bool:
    """起成功之后记一笔。落不了盘不抛（日志目录不可写不该让引擎起不来）。"""
    try:
        d = run_dir()
        d.mkdir(parents=True, exist_ok=True)
        text = f"{int(pid)}\n{exe or ''}\n{int(port or 0)}\n{int(time.time())}\n"
        pid_path(name).write_text(text, encoding="utf-8")
        return True
    except OSError:                     # silent-ok: 记不了账就退回只有内存句柄的旧行为
        return False


def forget(name: str) -> None:
    try:
        pid_path(name).unlink()
    except (OSError, FileNotFoundError):  # silent-ok: 本来就没有记录，等于已经清干净
        pass


def read(name: str) -> dict:
    """读一笔：`{name, pid, exe, port, at}`；没有/读不动回空 dict。"""
    try:
        lines = pid_path(name).read_text(encoding="utf-8").splitlines()
    except (OSError, FileNotFoundError):
        return {}
    if not lines:
        return {}
    try:
        pid = int((lines[0] or "0").strip())
    except ValueError:
        return {}
    if pid <= 0:
        return {}
    def at(i, cast=int):
        try:
            return cast((lines[i] if i < len(lines) else "").strip() or 0)
        except ValueError:
            return 0
    return {"name": name, "pid": pid,
            "exe": (lines[1].strip() if len(lines) > 1 else ""),
            "port": at(2), "at": at(3)}


def ledger() -> list:
    """`data/run/` 里现在还记着谁（按文件排序，输出稳定好测）。"""
    d = run_dir()
    try:
        files = sorted(d.glob("*.pid"))
    except OSError:                     # silent-ok: 目录都没了，等于没账
        return []
    out = []
    for f in files:
        got = read(f.stem)
        if got:
            out.append(got)
    return out


# ---------- 问进程 ----------

def alive(pid: int) -> bool:
    """这个 pid 现在还有进程在吗（只问，不碰）。"""
    pid = int(pid or 0)
    if pid <= 0:
        return False
    if sys.platform == "win32":
        return bool(_image_path(pid))
    try:
        os.kill(pid, 0)
        return True
    except PermissionError:
        return True
    except OSError:
        return False


def _image_path(pid: int) -> str:
    """Windows：取进程映像全路径；取了（无论为什么）失败返回空串 = 视为不存在。"""
    try:
        import ctypes
        import ctypes.wintypes as wt
        k = ctypes.windll.kernel32
        h = k.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, int(pid))
        if not h:
            return ""
        try:
            buf = ctypes.create_unicode_buffer(2048)
            size = wt.DWORD(2048)
            if k.QueryFullProcessImageNameW(h, 0, buf, ctypes.byref(size)):
                return str(buf.value or "")
            return ""
        finally:
            k.CloseHandle(h)
    except Exception:                   # noqa: BLE001  ctypes 不可用就当没这个进程
        return ""


def _same_exe(rec: dict) -> bool:
    """记录的 exe 与这个 pid 现在的映像是不是同一支（防 pid 复用误杀）。"""
    want = os.path.basename(str(rec.get("exe") or "")).lower()
    if not want:
        return True                     # 老记录没写 exe（或本来就没 exe），只能信 pid
    got = os.path.basename(_image_path(int(rec["pid"]))).lower()
    return got == want


# ---------- 动手 ----------

def _stop(pid: int, timeout: float = 15.0) -> str:
    """温柔停：CTRL_BREAK → terminate → kill。返回走了哪一级（"break"/"term"/"kill"/"gone"）。"""
    pid = int(pid or 0)
    if not alive(pid):
        return "gone"
    from core.infra.engine import runtime      # 复用壳里那套 console/CTRL_BREAK 口径，不另写一份
    if runtime.ctrl_break(pid):
        end = time.time() + max(float(timeout), 1.0)
        while time.time() < end:
            if not alive(pid):
                return "break"
            time.sleep(0.2)
    if _terminate(pid):
        end = time.time() + 5.0
        while time.time() < end:
            if not alive(pid):
                return "term"
            time.sleep(0.2)
        _kill(pid)
        return "kill"
    return "gone"


def _terminate(pid: int) -> bool:
    try:
        if sys.platform == "win32":
            import ctypes
            k = ctypes.windll.kernel32
            h = k.OpenProcess(PROCESS_TERMINATE, False, int(pid))
            if not h:
                return False
            try:
                return bool(k.TerminateProcess(h, 1))
            finally:
                k.CloseHandle(h)
        os.kill(int(pid), 15)
        return True
    except Exception:                   # noqa: BLE001  停不掉下面还有 kill 兜
        return False


def _kill(pid: int) -> None:
    try:
        if sys.platform == "win32":
            _terminate(pid)            # Windows 上 TerminateProcess 本身就是硬杀
        else:
            os.kill(int(pid), 9)
    except Exception:                   # silent-ok: 已经没了
        pass


def sweep(keep=(), timeout: float = 15.0) -> list:
    """关壳收工时扫一遍账：还活着的带走，已经没了的只清记录，**不认识的 pid 不动**。

    `keep` = 此刻还有句柄、由调用方自己关的名字（宿主先关完再叫这一手，通常传空）。
    返回 `[{"name","pid","how"}]`，`how` 见 `_stop()`。
    """
    out = []
    for rec in ledger():
        name = rec["name"]
        if name in set(keep or ()):
            continue
        pid = rec["pid"]
        if not alive(pid) or not _same_exe(rec):
            forget(name)                # 进程已退 / pid 被复用：这条账作废，不动手
            continue
        how = _stop(pid, timeout=timeout)
        forget(name)
        out.append({"name": name, "pid": pid, "how": how})
    return out


__all__ = ["run_dir", "pid_path", "record", "forget", "read", "ledger",
           "alive", "sweep"]
