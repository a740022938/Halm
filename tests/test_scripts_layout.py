"""`scripts/` 形状护栏：四域归位、锚点一律钉到仓库根、跑法路径不许 404。

为什么要钉这一刀：S2 把 `scripts/` 从「根下平铺 84 个 py」改成 `dev/bench/shots/ops`
四域之后，位置搬了、锚点没搬——六处 `parents[1]`（指到了 `scripts/` 而不是仓库根）、
十几处 `sys.path.insert(0, ".")`（只在 cwd 恰好在仓库根时才活着）、外加一堆跑法注释
还写着老路径（`scripts\\check_moved.py` 之类，照着抄必然 404）。最贵的一处是
`tests/regress.ps1 -Smoke`：它 Join-Path 的是 `scripts\\try_smoke_live.py`，
S2 之后这个文件已经在 `scripts\\dev\\` 下面，`-Smoke` 一按就是 `python 不存在的路径`，
而平时不带 `-Smoke` 跑全量回归根本不经过那一行，静默了很久。

所以钉六件事：

1. `scripts/` 根下没有裸 `.py`，且只认 `dev / bench / shots / ops` 四个域；
2. 四个域各自都还有脚本（外挂能力不凭空消失）；
3. 每个脚本的根锚点都是 `parents[2]`——不许 `parents[1]`、`parent.parent`、
   `os.path.dirname(os.path.dirname(...))`，也不许 `sys.path.insert(0, ".")`；
4. 脚本里写到的 `scripts/<域>/x.py` 必须真实存在（跑法注释不许骗人）；
5. 脚本里不许出现写死本机仓库根的字符串（`Path(r"D:\\Halm")`），换机器就废；
6. `tests/` 只留回归件：除了 `test_*.py` 与 `regress.ps1` / `assets` / `fixtures`
   之外不许再放手动脚本（演练脚本归 `scripts/dev/`）。

只做形状与静态证据，不 import 任何业务模块——这一刀要能在任何机器上秒跑。
"""
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SCRIPTS = ROOT / "scripts"
DOMAINS = ("dev", "bench", "shots", "ops")

PATHREF = re.compile(r"scripts[/\\]([A-Za-z_0-9./\\]+\.py)")
BANNED = (
    'Path(__file__).resolve().parents[1]',
    "Path(__file__).resolve().parent.parent",
    "os.path.dirname(os.path.dirname(os.path.abspath(__file__)))",
    'sys.path.insert(0, ".")',
    "sys.path.insert(0, '.')",
)
HARDROOT = re.compile(r"""Path\(\s*r?["']D:[\\/]+(?:Halm|halm|agent-shell|Agent-Shell)["']""")

fails = []


def ok(cond, msg):
    print(("  ok   " if cond else "  FAIL ") + msg)
    if not cond:
        fails.append(msg)


def py_files():
    return sorted(SCRIPTS.rglob("*.py"))


# 1. 四域 + 根下无裸文件
tops = sorted(p.name for p in SCRIPTS.iterdir() if p.is_dir())
loose = sorted(p.name for p in SCRIPTS.glob("*.py"))
ok(tops == sorted(DOMAINS), f"scripts/ 下正好四个域 {list(DOMAINS)}（实际 {tops}）")
ok(not loose, "scripts/ 根下没有裸 .py" + (f"（{loose}）" if loose else ""))

# 2. 每域都有脚本
counts = {d: len(list((SCRIPTS / d).glob("*.py"))) for d in DOMAINS}
ok(all(n > 0 for n in counts.values()), f"四个域各有脚本（{counts}）")

files = py_files()
ok(len(files) > 60, f"脚本总数没塌方（{len(files)}）")


# 3. 锚点统一
bad_anchor = []
for p in files:
    for i, ln in enumerate(p.read_text(encoding="utf-8").splitlines(), 1):
        b = ln.strip()
        for token in BANNED:
            if token in b:
                bad_anchor.append(f"{p.relative_to(ROOT).as_posix()}:{i} {b}")
ok(not bad_anchor, "每个脚本都锚到仓库根 parents[2]，无相对 cwd 兜底"
   + (f"（{len(bad_anchor)} 处：{bad_anchor[:4]}）" if bad_anchor else ""))

# 4. 跑法路径不 404
missing = []
for p in files:
    text = p.read_text(encoding="utf-8")
    for m in sorted({x.group(0) for x in PATHREF.finditer(text)}):
        rel = m.replace("\\", "/")
        if not (ROOT / rel).is_file():
            missing.append(f"{p.relative_to(ROOT).as_posix()} -> {rel}")
ok(not missing, "脚本里引用的每个 scripts/…/x.py 都真实存在"
   + (f"（{len(missing)} 条：{missing[:4]}）" if missing else ""))

# 5. 不许写死本机仓库根
hard = []
for p in files:
    for i, ln in enumerate(p.read_text(encoding="utf-8").splitlines(), 1):
        if HARDROOT.search(ln):
            hard.append(f"{p.relative_to(ROOT).as_posix()}:{i} {ln.strip()}")
ok(not hard, "脚本里没有写死 D:\\Halm 一类的仓库根"
   + (f"（{len(hard)} 处：{hard[:4]}）" if hard else ""))

# 6. tests/ 只留回归件
TESTDIR = ROOT / "tests"
stray_py = sorted(p.name for p in TESTDIR.glob("*.py") if not p.name.startswith("test_"))
stray_other = sorted(
    p.name for p in TESTDIR.iterdir()
    if p.is_file() and p.suffix not in (".py", ".ps1")
)
ok(not stray_py, "tests/ 下没有非 test_*.py 的手动脚本" + (f"（{stray_py}）" if stray_py else ""))
ok(not stray_other, "tests/ 下没有多余的非 .py/.ps1 文件"
   + (f"（{stray_other}）" if stray_other else ""))
ok((TESTDIR / "regress.ps1").is_file(), "regress.ps1 还在原位")

print()
if fails:
    print(f"scripts 形状测试：{len(fails)} 项失败")
    for f in fails:
        print("  -", f)
    sys.exit(1)
print("scripts 形状测试：全过")
