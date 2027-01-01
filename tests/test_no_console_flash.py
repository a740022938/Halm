"""黑框：GUI 壳里每起一条控制台命令，Windows 就现开一个黑框闪一下。

用户现场：点「关闭」/退出时屏幕上冒一块黑窗，一闪就没了。

根因：主程序本身是 `pythonw.exe` 起的、没有控制台。它去调 `tasklist` / `netstat` /
`taskkill` / `wmic` / `powershell`，这些都是**控制台程序**，Windows 会给它们各开一个
993x519 的黑框（conhost），跑完就关。不传 `CREATE_NO_WINDOW` 就是这个结果。

这组测试钉三件事：

1. **运行时**：`launchers._kill` / `_proc_table` / `_port_pid`、`searxng._run` 起子进程时
   必须带 `CREATE_NO_WINDOW`。
2. **接口**：三处 taskkill 都走 `_kill()`，不再各写一遍（免得下次漏一处）。
3. **护栏**：`core/` `ui/` `mcp/` 里起控制台命令（tasklist/netstat/taskkill/wmic/
   powershell/cmd/reg/sc/git…）的调用点，必须带 creationflags 或 start_new_session（AST 扫）。

跑法：venv\\Scripts\\python.exe tests\\test_no_console_flash.py
"""
import ast
import os
import subprocess
import sys
import traceback
import types

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from core import launchers, searxng                              # noqa: E402

n = 0
NOWIN = getattr(subprocess, "CREATE_NO_WINDOW", 0)


def ok(cond, what):
    global n
    assert cond, what
    n += 1


class _FakeRun:
    """顶掉 subprocess.run：只记账、不真跑。"""

    def __init__(self, stdout=b""):
        self.calls = []
        self.stdout = stdout

    def __call__(self, *a, **kw):
        self.calls.append((a, kw))
        return types.SimpleNamespace(stdout=self.stdout, returncode=0, stderr=b"")

    def flags(self, i=0):
        creationflags = self.calls[i][1].get("creationflags", 0)
        return int(creationflags or 0)


def _with_fake(fn, stdout=b""):
    """把 launchers/subprocess 里的 run 换掉，跑 fn，再把真货装回去。"""
    fake = _FakeRun(stdout)
    real = subprocess.run
    subprocess.run = fake
    try:
        fn()
    finally:
        subprocess.run = real
    return fake


def case_kill_hides_console():
    fake = _with_fake(lambda: launchers._kill(4242))
    ok(len(fake.calls) == 1, f"_kill 本该跑一条 taskkill，实际 {len(fake.calls)} 条")
    argv = fake.calls[0][0][0]
    ok(argv[:1] == ["taskkill"] and "/T" in argv and "/F" in argv, f"taskkill 参数不对：{argv}")
    ok(fake.flags() & NOWIN == NOWIN,
       f"_kill 没带 CREATE_NO_WINDOW（flags={fake.flags():#x}），点关闭就会冒黑框")


def case_proc_table_hides_console():
    fake = _with_fake(launchers._proc_table, stdout=b'"python.exe","1234"\r\n')
    ok(fake.calls and fake.calls[0][0][0][:1] == ["tasklist"], "没走 tasklist")
    ok(fake.flags() & NOWIN == NOWIN,
       f"_proc_table 的 tasklist 没带 CREATE_NO_WINDOW（flags={fake.flags():#x}）")


def case_port_pid_hides_console():
    fake = _with_fake(lambda: launchers._port_pid(8686))
    ok(fake.calls and fake.calls[0][0][0][:1] == ["netstat"], "没走 netstat")
    ok(fake.flags() & NOWIN == NOWIN,
       f"_port_pid 的 netstat 没带 CREATE_NO_WINDOW（flags={fake.flags():#x}）")


def case_searxng_hides_console():
    fake = _with_fake(lambda: searxng._run(["wmic", "process", "get", "ProcessId"]))
    ok(fake.calls, "searxng._run 没起子进程")
    ok(fake.flags() & NOWIN == NOWIN,
       f"searxng._run 的 wmic 没带 CREATE_NO_WINDOW（flags={fake.flags():#x}），"
       "停止搜索服务时会冒黑框")
    ok(fake.calls[0][1].get("creationflags") is not None,
       "searxng._run 连 creationflags 都没传（非 Windows 上应当是 0，但要显式给）")


# ---------------------------------------------------------------- 静态护栏

CONSOLE = {
    "tasklist", "netstat", "taskkill", "wmic", "powershell", "pwsh", "cmd",
    "where", "reg", "sc", "icacls", "takeown", "shutdown", "systeminfo",
    "nvidia-smi", "ffmpeg", "ffprobe", "git", "curl", "tar",
}
CALLS = {"run", "Popen", "check_output", "call", "check_call"}


def _first_literal(call):
    if not call.args:
        return ""
    a = call.args[0]
    if isinstance(a, ast.Constant) and isinstance(a.value, str):
        return a.value
    if isinstance(a, (ast.List, ast.Tuple)):
        for e in a.elts:
            if isinstance(e, ast.Constant) and isinstance(e.value, str):
                return e.value
    return ""


def _splat_safe_names(tree):
    """这个文件里已经装好 creationflags 的 kwargs 字典名。

    `common = dict(..., creationflags=_DETACHED)` 再 `Popen([...], **common)` 是
    合规写法，静态扫不到关键字，只能认字典本身。
    """
    names = set()
    for node in ast.walk(tree):
        if not isinstance(node, ast.Assign):
            continue
        v = node.value
        has = False
        if isinstance(v, ast.Dict):
            has = any(isinstance(k, ast.Constant) and k.value == "creationflags"
                      for k in v.keys)
        elif isinstance(v, ast.Call) and getattr(v.func, "id", "") == "dict":
            has = any(k.arg == "creationflags" for k in v.keywords)
        if not has:
            continue
        for t in node.targets:
            if isinstance(t, ast.Name):
                names.add(t.id)
    return names


def _scan(path):
    """这个文件里不带 CREATE_NO_WINDOW 的控制台命令调用。"""
    with open(path, encoding="utf-8", errors="replace") as f:
        tree = ast.parse(f.read(), path)
    safe = _splat_safe_names(tree)
    bad = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call) or not isinstance(node.func, ast.Attribute):
            continue
        if node.func.attr not in CALLS:
            continue
        kws = {k.arg for k in node.keywords if k.arg}
        if "creationflags" in kws or "start_new_session" in kws:
            continue
        splat_ok = any(k.arg is None and isinstance(k.value, ast.Name)
                       and k.value.id in safe for k in node.keywords)
        if splat_ok:
            continue
        prog = _first_literal(node).replace("\\", "/").rsplit("/", 1)[-1].lower()
        if prog in CONSOLE:
            bad.append(f"{os.path.relpath(path, ROOT)}:{node.lineno}  {prog}")
    return bad


def case_guard_no_console_flash():
    bad = []
    for base in ("core", "ui", "mcp"):
        for dirpath, dirs, files in os.walk(os.path.join(ROOT, base)):
            dirs[:] = [d for d in dirs if d not in ("__pycache__", "assets", "freedl")]
            for fn in files:
                if fn.endswith(".py"):
                    bad.extend(_scan(os.path.join(dirpath, fn)))
    ok(not bad, "这些地方起控制台命令却没要 CREATE_NO_WINDOW，会闪黑框：\n" + "\n".join(bad))


def case_kill_is_the_only_taskkill():
    """三处关闭都要走 _kill()，别再各写一遍 taskkill（漏一处就又是一次黑框）。"""
    with open(os.path.join(ROOT, "core", "launchers.py"), encoding="utf-8") as f:
        tree = ast.parse(f.read())
    raw = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) \
                and node.func.attr == "run":
            prog = _first_literal(node).replace("\\", "/").rsplit("/", 1)[-1].lower()
            if prog == "taskkill":
                raw.append(node.lineno)
    ok(len(raw) == 1, f"launchers.py 里还有 {len(raw)} 处手写 taskkill（第 {raw} 行），都该走 _kill()")


CASES = [
    ("_kill 带 CREATE_NO_WINDOW", case_kill_hides_console),
    ("读进程表不闪黑框", case_proc_table_hides_console),
    ("按端口找进程不闪黑框", case_port_pid_hides_console),
    ("SearXNG 的 wmic/powershell 不闪黑框", case_searxng_hides_console),
    ("护栏：全仓控制台命令都带 CREATE_NO_WINDOW", case_guard_no_console_flash),
    ("三处 taskkill 都走 _kill()", case_kill_is_the_only_taskkill),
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
