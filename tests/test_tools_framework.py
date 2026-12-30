"""工具子系统的形状护栏：机制层（`_framework/`）+ 能力域（`<domain>/`）必须一直长这样。

为什么要有这个测试：工具目录一乱，就会从「可插拔」退化成「一坨」——
有人往机制层塞具体工具、有人让某个域直接 import 另一个域的内部函数、
有人把新工具随手扔回根目录。这些都不会当场报错，只会在下一次搬家时爆炸。

钉住五组：

1. **机制层**：五件在 `_framework/`，根下没有同名旧副本，门面只给名字不给模块，
   机制层不 import agent / ui / 任何能力域；
2. **域结构**：域必须是这 8 个，各带 `__init__.py`，模块总数 47，`builtin/` 已不存在；
3. **域纪律**：域之间不互相 import（现存 8 处共享辅助是白名单，新增必须显式加白并写理由）；
4. **装载**：`domains()` 认得这 8 个域，`load_builtin()` 报错 0、工具数 95；
5. **不牵连**：单导入机制层入口不会牵出任何能力域模块。
"""
import ast
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

fails = []


def ok(cond, msg):
    print(("  ok   " if cond else "  FAIL ") + msg)
    if not cond:
        fails.append(msg)


FIVE = ["registry", "dispatch", "validate", "errors", "loader"]
FW_DIR = ROOT / "core" / "tools" / "_framework"
TOOLS_DIR = ROOT / "core" / "tools"

# 域清单：加域要改这里，逼着人想清楚「是不是真的一类能力」
DOMAINS = {
    "fs": 8,        # fs / fsbatch / pack / search / text / inspect / diff / codec
    "office": 8,    # office / office_patch / pdf / ppt / chart / translate / mail / query
    "media": 5,     # media / convert / image_ops / genimg（13m）/ vidgen（13o）
    "web": 4,       # web / net / download / netdiag
    "desktop": 3,   # desktop / ui / shortcut
    "dev": 4,       # pyexec / git / packexe / shell
    "system": 8,    # system / install / uninstall / authorize / groups / catalog / projects / history
    "flow": 7,      # ask / plan / flows / batch / jobs / remind / memory
}

# 域间已知的共享辅助（历史包袱，每条都能说出为什么）：
#   办公域 / 媒体域写文件前要留底 → 复用文件域的 _backup
#   系统域「装卸应用」要排队跑 → 复用编排域后台任务；_run_ps 复用开发域的 shell 定位
CROSS_OK = {
    ("media/image_ops.py", "core.tools.fs"),
    ("office/chart.py", "core.tools.fs"),
    ("office/office.py", "core.tools.fs"),
    ("office/office_patch.py", "core.tools.fs"),
    ("office/pdf.py", "core.tools.fs"),
    ("office/ppt.py", "core.tools.fs"),
    ("system/install.py", "core.tools.flow.jobs"),
    ("system/system.py", "core.tools.dev"),
}

print("机制层：五件在 _framework，根下无副本")
for name in FIVE:
    ok((FW_DIR / f"{name}.py").is_file(), f"_framework/{name}.py 存在")
    ok(not (TOOLS_DIR / f"{name}.py").exists(), f"core/tools/{name}.py 没有残留副本")
ok((FW_DIR / "__init__.py").is_file(), "_framework/__init__.py 存在（带分层纪律说明）")

import core.tools as T  # noqa: E402
from core.tools._framework.loader import domains, load_builtin  # noqa: E402

print("门面符号齐全、不兼任模块通道")
FACADE = ["Tool", "tool", "configure", "resolve", "is_inside", "call", "schemas",
          "groups", "register_remote", "load_all", "load_builtin", "load_user_tools",
          "REGISTRY", "WORK_DIR", "DISABLED"]
missing = [n for n in FACADE if not hasattr(T, n)]
ok(not missing, "门面 15 个符号都在" + (f"，缺 {missing}" if missing else ""))
for name in FIVE:
    ok(not hasattr(T, name), f"core.tools 不再暴露 {name} 模块属性（要摸去 _framework）")

print("机制层不越界")
BANNED_PREFIX = ("core.agent", "ui")
for name in FIVE:
    p = FW_DIR / f"{name}.py"
    hits = []
    for n in ast.walk(ast.parse(p.read_text(encoding="utf-8"))):
        mod = getattr(n, "module", None) or ""
        targets = [mod] if isinstance(n, ast.ImportFrom) and mod else []
        if isinstance(n, ast.Import):
            targets = [a.name for a in n.names]
        for m in targets:
            if m.startswith(BANNED_PREFIX) or (m.startswith("core.tools.") and not m.startswith("core.tools._framework")):
                hits.append((n.lineno, m))
    ok(not hits, f"_framework/{name}.py 不 import agent / ui / 能力域" + (f"（{hits}）" if hits else ""))

print("域结构")
ok(not (TOOLS_DIR / "builtin").exists(), "`builtin/` 平目录已彻底消失（没有双份真相）")
real_domains = {p.name for p in TOOLS_DIR.iterdir()
                if p.is_dir() and not p.name.startswith("_") and (p / "__init__.py").is_file()}
ok(real_domains == set(DOMAINS), f"域正好是这 8 个（实际 {sorted(real_domains)}）")
total_mods = 0
for dom, want in DOMAINS.items():
    mods = [f for f in (TOOLS_DIR / dom).glob("*.py") if f.name != "__init__.py"]
    total_mods += len(mods)
    ok(len(mods) == want, f"{dom}/ 有 {want} 个工具模块（实际 {len(mods)}）")
ok(total_mods == 47, f"工具模块总数 47（实际 {total_mods}）")

print("域纪律：不互相 import")
found = set()
for dom in DOMAINS:
    for f in sorted((TOOLS_DIR / dom).glob("*.py")):
        if f.name == "__init__.py":
            continue
        rel = f"{dom}/{f.name}"
        for n in ast.walk(ast.parse(f.read_text(encoding="utf-8"))):
            mod = getattr(n, "module", None) or ""
            if mod.startswith("core.tools.") and not mod.startswith("core.tools._framework"):
                tgt = mod.split(".")[2]
                if tgt in DOMAINS and tgt != dom:
                    found.add((rel, mod))
extra = sorted(found - CROSS_OK)
ok(not extra, "没有新增的跨域 import" + (f"（新增 {extra}）" if extra else ""))
ok(len(found) == len(CROSS_OK), f"已知跨域共享仍是 {len(CROSS_OK)} 处（实际 {len(found)}）")

print("装载")
ok(domains() == sorted(DOMAINS), f"domains() 认得 8 个域（{domains()}）")
errs = load_builtin()
ok(not errs, "load_builtin() 报错 0" + (f"（{errs[:3]}）" if errs else ""))
n = len(T.REGISTRY)
ok(n == 95, f"内置工具 95 个（实际 {n}）")

print("不牵连")
code = ("import sys;sys.path.insert(0,r'%s');import core.tools._framework.loader as L;"
        "doms=tuple('core.tools.'+d+'.' for d in L.domains());"
        "print('SEEN' if any(m.startswith(doms) for m in sys.modules) else 'CLEAN')" % ROOT)
r = subprocess.run([sys.executable, "-X", "utf8", "-c", code],
                   cwd=ROOT, capture_output=True, text=True, encoding="utf-8")
ok("CLEAN" in (r.stdout or ""),
   "单导入 _framework.loader 不牵出任何能力域" + ("" if "CLEAN" in (r.stdout or "") else f"：{r.stdout}{r.stderr[-300:]}"))

print()
if fails:
    print(f"工具子系统形状测试：{len(fails)} 项失败")
    for f in fails:
        print("  -", f)
    sys.exit(1)
print("工具子系统形状测试：全过")
