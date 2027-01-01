"""#43 引擎「装好了、一启动就静默死」：app-local 摆运行库 + 起不来要说理由。

现场（Win10 22H2 精简镜像）：System32 里只有 `vcruntime140_clr0400.dll` /
`msvcp140_clr0400.dll` 这对 **CLR 专用版**，标准的 `vcruntime140.dll` /
`vcruntime140_1.dll` / `msvcp140.dll` 一个都没有。`llama-server.exe` 直接跑 =
VBoxManage 返 126、进程**零行输出**（Windows 侧 `0xc0000135`）；补三个 DLL 后同一台
机器立刻 `version: 1.3.0-dev (build 13876)`、`/health` 回 ok。

两条一起修：
1. **解压完就把三件摆到 exe 同目录**（app-local，Windows 优先用 exe 目录那份，
   不用管理员、不装组件、不受系统有没有 Redist 影响）；
2. **起不来不许静默**：进程刚起就退时按退出码说人话（缺 DLL 那句点名运行库），
   并把上游日志末尾原样带上。
"""
import os
import sys
import tempfile
import time
import traceback
import types

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from core.infra.engine import release as rl      # noqa: E402
from core.infra.engine import runtime as rt     # noqa: E402

n = 0


def ok(cond, what):
    global n
    assert cond, what
    n += 1


# ---------------- 1. 三件运行库 ----------------

def case_dll_list():
    ok(rl.RUNTIME_DLLS == ("vcruntime140.dll", "vcruntime140_1.dll", "msvcp140.dll"),
       f"要的是这三份（顺序也一样），实际 {rl.RUNTIME_DLLS}")


def case_dirs_point_at_repo():
    dirs = rl.runtime_dll_dirs()
    ok(dirs, "至少得有一个候选目录")
    ok(dirs[0].replace("\\", "/").endswith("assets/runtime"),
       f"第一候选该是壳自带的 assets/runtime，实际 {dirs[0]}")
    ok(os.path.isdir(dirs[0]), "源码态这个目录得真在（不然三件永远找不到）")


def case_dlls_present():
    """仓里必须真带着这三份——不然打包出来照样缺。"""
    miss = [f for f in rl.RUNTIME_DLLS if not rl.find_runtime_dll(f)]
    ok(not miss, f"壳里没找到这几份：{miss}")


def case_place_copies():
    with tempfile.TemporaryDirectory() as d:
        got = rl._place_runtime_dlls(d)
        ok(set(got) == set(rl.RUNTIME_DLLS), f"三件都该摆进去，实际 {got}")
        for f in rl.RUNTIME_DLLS:
            p = os.path.join(d, f)
            ok(os.path.isfile(p), f"{f} 没落到引擎目录")
            ok(os.path.getsize(p) > 1000, f"{f} 太小了，不像真 DLL")


def case_place_idempotent():
    """重复装同一版：同名同体积的跳过，不白拷。"""
    with tempfile.TemporaryDirectory() as d:
        rl._place_runtime_dlls(d)
        before = {f: os.path.getmtime(os.path.join(d, f)) for f in rl.RUNTIME_DLLS}
        time.sleep(0.05)
        got = rl._place_runtime_dlls(d)
        after = {f: os.path.getmtime(os.path.join(d, f)) for f in rl.RUNTIME_DLLS}
        ok(set(got) == set(rl.RUNTIME_DLLS), "第二次也该报三件就位")
        ok(before == after, "已经就位的不该被重写一遍")


def case_install_calls_place():
    """install() 里解压完必须调它——不然「解压干净了、起来缺 DLL」原样复现。"""
    with open(os.path.join(ROOT, "core/infra/engine/release.py"), encoding="utf-8") as f:
        t = f.read()
    ok("_place_runtime_dlls(vdir)" in t, "install() 解压完没摆运行库")


# ---------------- 2. 起不来要说理由 ----------------

class _DeadProc:
    """已经退了的进程：poll() 立刻回退出码。"""

    def __init__(self, code):
        self.returncode = code
        self.args = ["C:\\Halm\\engines\\llama-server\\b13876-cuda-12.4\\llama-server.exe"]

    def poll(self):
        return self.returncode


class _AliveProc(_DeadProc):
    def poll(self):
        return None


def _proc_with(proc, log_text=""):
    """造一台假引擎进程。`log_path` 是只读 property（真实现指向 data/logs），
    测试里临时把它换成临时文件——不改实现，只借位。"""
    from pathlib import Path
    p = rt.EngineProcess.__new__(rt.EngineProcess)
    p._proc = proc
    p.engine = types.SimpleNamespace(name="llama-server",
                                     manifest=types.SimpleNamespace(name="llama-server"))
    log = os.path.join(tempfile.gettempdir(), "halm-test-engine.log")
    with open(log, "w", encoding="utf-8") as f:
        f.write(log_text)
    rt.EngineProcess.log_path = property(lambda self: Path(log))
    return p


def case_dead_dll_code():
    ok(3221225781 in rt.DEAD_DLL_CODES, "0xC0000135 得认")
    ok(-1073741515 in rt.DEAD_DLL_CODES, "0xC0000135 的有符号形式也得认")
    p = _proc_with(_DeadProc(3221225781))
    try:
        p._catch_instant_death()
        ok(False, "缺 DLL 的瞬退必须抛出来，不能静默")
    except RuntimeError as e:
        msg = str(e)
        ok("缺 VC++ 运行库" in msg, f"得点名运行库，实际：{msg}")
        ok("0xc0000135" in msg.lower(), "得把退出码写出来，排障要用")
        ok("llama-server" in msg or "engines" in msg, "要告诉人 DLL 该摆在哪里")


def case_dead_other_code():
    p = _proc_with(_DeadProc(1), log_text="line1\nerror: bad params\nline3\n")
    try:
        p._catch_instant_death()
        ok(False, "非零退出也得抛（不然还是静默）")
    except RuntimeError as e:
        msg = str(e)
        ok("退出码 1" in msg, f"要报退出码，实际：{msg}")
        ok("bad params" in msg, "要把上游最后几行原样带上，别自己编原因")


def case_dead_no_log():
    p = _proc_with(_DeadProc(3221225781), log_text="")
    try:
        p._catch_instant_death()
        ok(False, "没日志也得抛")
    except RuntimeError as e:
        ok("一个字都没输出" in str(e), f"没输出时要明说这是缺 DLL 的典型样子：{e}")


def case_alive_stays_quiet():
    """正常起来的引擎不许被这条误伤。"""
    p = _proc_with(_AliveProc(0))
    p._catch_instant_death()
    ok(p._proc is not None, "还活着的句柄不能被动掉")


def case_start_calls_check():
    with open(os.path.join(ROOT, "core/infra/engine/runtime.py"), encoding="utf-8") as f:
        t = f.read()
    ok("self._catch_instant_death()" in t, "start() 末尾没接这条检查")
    ok("def tail(self, lines: int = 20) -> list:" in t,
       "tail() 必须返 list——EngineHost.tail() 那边兜底是 []，返字符串会被当字符逐个迭代")


CASES = [
    ("三件 DLL 的名单", case_dll_list),
    ("候选目录指向壳自带那份", case_dirs_point_at_repo),
    ("仓里真带着三份", case_dlls_present),
    ("摆进引擎目录", case_place_copies),
    ("重复摆不重拷", case_place_idempotent),
    ("install 接上摆放", case_install_calls_place),
    ("缺 DLL 的退出码要抛人话", case_dead_dll_code),
    ("别的退出码也抛，带上游尾巴", case_dead_other_code),
    ("没日志也抛", case_dead_no_log),
    ("活着的引擎不误伤", case_alive_stays_quiet),
    ("start 接上检查", case_start_calls_check),
]


def main():
    global n
    failed = 0
    for name, fn in CASES:
        try:
            before = n
            fn()
            print(f"  ok  {name} ({n - before})")
        except AssertionError as e:
            failed += 1
            print(f"  FAIL {name}: {e}")
        except Exception:
            failed += 1
            print(f"  ERR  {name}")
            traceback.print_exc()
    print(f"{n}/{n + failed} 项通过")
    return 0 if failed == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
