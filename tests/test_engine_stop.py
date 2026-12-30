"""引擎怎么停（S7m-2c-13p）：先请它自己收尾，再谈硬停。

作者口径（2026-12-31）：「每次一定要优雅退出，尽量不强制。」
背景是 12-31 那次显卡掉到 `CM_PROB_FAILED_POST_START`——查清了是快速启动叠上
反复 OOM / 硬杀引擎，而 Windows 上 `Popen.terminate()` 就是 `TerminateProcess`，
跟 PowerShell 的 `Stop-Process -Force` 同性质，都是硬杀。

验这些：
    1. 没起过 / 已经死了 → 一下都不碰；
    2. `ctrl_c` + Ctrl+Break 送进去了 + 它自己退了 → **不调 terminate / kill**；
    3. Ctrl+Break 送不进去（老引擎不认、或非 Windows）→ 退回 terminate；
    4. 送进去了但它 15 秒还没退 → terminate 顶上；terminate 也不退 → kill；
    5. 清单写 `stop: kill` 的引擎跳过第一级（保持它原来的硬停）；
    6. 等它退的那段时间**比平常长**（sd.cpp 要释放 CUDA、写完尾部）。
"""
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from core.infra.engine import runtime as rt                          # noqa: E402

checks = []


def chk(name, ok, detail=""):
    checks.append(bool(ok))
    print(("  OK  " if ok else "  FAIL") + f" {name}" + (f" — {detail}" if detail else ""))


TMP = Path(tempfile.mkdtemp(prefix="halm_stop_"))


class FakeProc:
    """假进程：只记「被怎么对待」，死没死自己演。"""

    def __init__(self, pid=4321, alive=True, waits=(True,)):
        self.pid = pid
        self._alive = alive
        self.calls = []
        self.waits = list(waits)

    def poll(self):
        return None if self._alive else 0

    def wait(self, timeout=None):
        self.calls.append(("wait", timeout))
        ok = self.waits.pop(0) if self.waits else True
        if not ok:
            raise subprocess.TimeoutExpired("fake", timeout or 0)
        self._alive = False
        return 0

    def terminate(self):
        self.calls.append(("terminate", None))
        self._alive = False

    def kill(self):
        self.calls.append(("kill", None))
        self._alive = False


class FakeManifest:
    def __init__(self, stop):
        self.stop = stop


class FakeEngine:
    def __init__(self, stop="ctrl_c", name="fake"):
        self.name = name
        self.manifest = FakeManifest(stop)


def proc_engine(stop="ctrl_c", fake=None):
    e = rt.EngineProcess(FakeEngine(stop), log_dir=TMP)
    e._proc = fake
    return e


_break_calls = []
_break_ok = [True]


def fake_break(pid):
    _break_calls.append(pid)
    return _break_ok[0]


_orig_break = rt.ctrl_break
rt.ctrl_break = fake_break
try:
    # ---- 1. 没起过 / 已经死了 ----
    print("— 没东西可停时不要乱动 —")
    e = proc_engine()
    e.stop()
    chk("没起过 → 不碰任何东西", _break_calls == [])

    _break_calls.clear()
    e = proc_engine(fake=FakeProc(alive=False))
    dead = e._proc
    e.stop()
    chk("早就死了 → 不发 Ctrl、不落刀", _break_calls == [] and dead.calls == [], str(dead.calls))

    # ---- 2. 优雅路径：它自己退了 ----
    print("— 先请它自己收尾 —")
    _break_calls.clear()
    p = FakeProc(waits=[True])
    e = proc_engine(fake=p)
    e.stop()
    chk("发了 Ctrl+Break（带 pid）", _break_calls == [p.pid], str(_break_calls))
    chk("它自己退了 → 一次 terminate/kill 都没落",
        not any(c[0] in ("terminate", "kill") for c in p.calls), str(p.calls))
    chk("等它的时间比平常长（≥15s）",
        p.calls and p.calls[0][0] == "wait" and (p.calls[0][1] or 0) >= 15, str(p.calls))
    chk("句柄放干净了", e._proc is None)

    # ---- 3. 送不进去 → 退回 terminate ----
    print("— 送不进去就退回硬停 —")
    _break_ok[0] = False
    p = FakeProc(waits=[True])
    e = proc_engine(fake=p)
    e.stop()
    chk("Ctrl 送不进去 → terminate", p.calls and p.calls[0][0] == "terminate", str(p.calls))
    chk("terminate 完没再多动刀", not any(c[0] == "kill" for c in p.calls), str(p.calls))
    _break_ok[0] = True

    # ---- 4. 收到但不退 → terminate → kill ----
    print("— 收到也不退，才一级一级往下压 —")
    p = FakeProc(waits=[False, False, True])
    e = proc_engine(fake=p)
    e.stop()
    seq = [c[0] for c in p.calls]
    chk("顺序是 wait → terminate → wait → kill",
        seq[:4] == ["wait", "terminate", "wait", "kill"], str(seq))
    chk("最后收干净了", e._proc is None)

    # ---- 5. 清单说 kill 的就别试 ----
    print("— 清单里写明硬停的，别去打扰它 —")
    _break_calls.clear()
    p = FakeProc(waits=[True])
    e = proc_engine(stop="kill", fake=p)
    e.stop()
    chk("stop=kill → 不发 Ctrl", _break_calls == [], str(_break_calls))
    chk("直接 terminate", p.calls and p.calls[0][0] == "terminate", str(p.calls))

    # ---- 6. 默认值 ----
    print("— 清单默认值 —")
    from core.infra.engine import manifest as mf
    chk("新清单默认走 ctrl_c", mf.Manifest.stop == "ctrl_c", str(mf.Manifest.stop))
    chk("STOPS 里三种都在", set(mf.STOPS) == {"kill", "ctrl_c", "manual"}, str(mf.STOPS))

    # ---- 6b. 起法：只有「能优雅停 + 拿得到 console」才不用 NO_WINDOW ----
    print("— 起引擎用哪套 flags —")
    no_win = getattr(__import__("subprocess"), "CREATE_NO_WINDOW", 0)
    chk("ctrl_c + 有 console → 不带 NO_WINDOW（好让 Ctrl+Break 进得去）",
        not (rt.flags_for("ctrl_c", True) & no_win), str(rt.flags_for("ctrl_c", True)))
    chk("ctrl_c 但没 console → 老老实实带 NO_WINDOW（宁可硬停也不闪黑窗）",
        bool(rt.flags_for("ctrl_c", False) & no_win), str(rt.flags_for("ctrl_c", False)))
    chk("stop=kill → 不管有没有 console 都带 NO_WINDOW",
        bool(rt.flags_for("kill", True) & no_win), str(rt.flags_for("kill", True)))
    try:
        rt.ctrl_break(999999)
        quiet = True
    except Exception as e:                             # noqa: BLE001
        quiet = False
        print("       ", e)
    chk("ctrl_break 对不存在的 pid 不抛（API 不校验进程在不在，返回真假都无妨）", quiet)
finally:
    rt.ctrl_break = _orig_break


# ---- 7. 真清单是不是都改过来了 ----
print("— 现役三个清单 —")
import json                                                        # noqa: E402
from pathlib import Path as _P                                      # noqa: E402

mans = _P(ROOT, "core", "infra", "engine", "manifests")
for f in sorted(mans.glob("*.json")):
    body = json.loads(f.read_text(encoding="utf-8"))
    chk(f"{f.stem} 是优雅停", body.get("stop") == "ctrl_c", str(body.get("stop")))

fails = checks.count(False)
print(f"\n{len(checks) - fails}/{len(checks)} 通过")
sys.exit(1 if fails else 0)
