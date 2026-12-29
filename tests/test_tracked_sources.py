"""源码包别被 .gitignore 吞掉（S7c 踩到的真坑）。

`.gitignore` 里原来有一条裸 `runtime/`——本意是根下那个运行态目录，
结果 `core/runtime/`（S7c 新建的 TurnBroker 包）也被一起忽略了：
`git add core/runtime` 静默跳过，提交里整个包消失，而本地跑得好好的。
只有换一台机器 clone 下来才会发现"少个模块"。

这里钉两件事：
1. 忽略规则里不许出现会吞掉 `core/` `ui/` `tests/` 下同名目录的裸目录写法；
2. `core/` 下任何含 `.py` 的子目录，都必须有文件被 git 跟踪（没被整体忽略）。
"""
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

checks = []


def check(name, ok, detail=""):
    checks.append(bool(ok))
    print(("  ok   " if ok else "  FAIL ") + name + (f" — {detail}" if detail else ""))


def git(*args) -> str:
    """跑一条 git 命令（本机有 git；没有就当"查不到"处理，不把回归拖红）。"""
    try:
        out = subprocess.run(["git", *args], cwd=str(ROOT), capture_output=True,
                             text=True, encoding="utf-8", errors="replace", timeout=30)
        return out.stdout if out.returncode == 0 else ""
    except (OSError, subprocess.SubprocessError):
        return ""


def main():
    print("— 忽略规则不许吞源码目录 —")
    lines = [ln.strip() for ln in (ROOT / ".gitignore").read_text(encoding="utf-8").splitlines()]
    rules = [ln for ln in lines if ln and not ln.startswith("#")]
    bad = [r for r in rules
           if r in ("runtime/", "core/", "ui/", "tests/", "scripts/", "assets/")
           or r in ("runtime", "core", "ui", "tests", "scripts", "assets")]
    check("没有会吞掉 core/ui/tests/scripts 同名子目录的裸目录规则", not bad, str(bad))

    print("— core/ 下每个包都得有文件进库 —")
    pkgs = sorted(d for d in (ROOT / "core").iterdir()
                  if d.is_dir() and d.name != "__pycache__"
                  and any(d.rglob("*.py")))
    check("core/ 下确实有子包（不是空跑）", len(pkgs) >= 5, str(len(pkgs)))
    missing = []
    for d in pkgs:
        rel = d.relative_to(ROOT).as_posix()
        tracked = git("ls-files", rel)
        if not tracked.strip():
            missing.append(rel)
    check("每个子包都有文件被 git 跟踪", not missing, str(missing))

    print("— S7c 的包确实在库里 —")
    tracked_runtime = git("ls-files", "core/runtime").strip().splitlines()
    names = {Path(x).name for x in tracked_runtime}
    check("core/runtime/broker.py 在库里", "broker.py" in names, str(sorted(names)))
    check("core/runtime/context.py 在库里", "context.py" in names)
    check("core/runtime/__init__.py 在库里", "__init__.py" in names)
    check("git 当前没有「本该进库却被忽略」的源码文件",
          not [x for x in git("status", "--short", "--ignored", "core").splitlines()
               if x.startswith("!!") and x.rstrip().endswith(".py")],
          git("status", "--short", "--ignored", "core").strip()[:120])

    ok = sum(1 for c in checks if c)
    print(f"\n源码入库完整性 {ok}/{len(checks)}: " + ("通过" if ok == len(checks) else "有失败"))
    return 0 if ok == len(checks) else 1


if __name__ == "__main__":
    sys.exit(main())
