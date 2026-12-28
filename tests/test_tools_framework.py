"""工具框架层的形状护栏：`core/tools/_framework/` 那五件必须一直长这样。

为什么要有这个测试：`_framework` 是「怎么挂工具」的机制层，一旦有人往里塞
具体工具、或者反过来让它 import `core.agent` / `ui`，工具系统就会从「可插拔」
退化成「一坨」——那种退化不会当场报错，只会在下一次搬家时爆炸。

钉住四件事：

1. 五件都在 `_framework/` 下，`core/tools/` 根下**没有**同名旧副本（留一份就是双份状态）；
2. `core.tools` 门面对外符号齐全，且不再兼任「顺手拿到 registry 模块」的通道；
3. `_framework/*.py` 只依赖标准库 / `core.infra` / 本包兄弟，不碰 agent、ui、具体工具域；
4. 单导入框架入口不牵出任何内置工具域（`core.tools.builtin.*`），装载期报错为 0。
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

print("五件在 _framework 下，根下没有旧副本")
for name in FIVE:
    ok((FW_DIR / f"{name}.py").is_file(), f"_framework/{name}.py 存在")
    ok(not (TOOLS_DIR / f"{name}.py").exists(), f"core/tools/{name}.py 没有残留副本")
ok((FW_DIR / "__init__.py").is_file(), "_framework/__init__.py 存在（带分层纪律说明）")

import core.tools as T  # noqa: E402

print("门面符号齐全")
FACADE = ["Tool", "tool", "configure", "resolve", "is_inside", "call", "schemas",
          "groups", "register_remote", "load_all", "load_builtin", "load_user_tools",
          "REGISTRY", "WORK_DIR", "DISABLED"]
missing = [n for n in FACADE if not hasattr(T, n)]
ok(not missing, "门面 15 个符号都在" + (f"，缺 {missing}" if missing else ""))

# 门面是「名字」而不是「模块通道」：不许再顺手把 registry 模块挂成属性
for name in FIVE:
    ok(not hasattr(T, name), f"core.tools 不再暴露 {name} 模块属性（要摸去 _framework）")

print("分层纪律：框架只认标准库 / core.infra / 兄弟")
BANNED_PREFIX = ("core.agent", "ui", "core.tools.builtin")
for name in FIVE:
    p = FW_DIR / f"{name}.py"
    tree = ast.parse(p.read_text(encoding="utf-8"))
    hits = []
    for n in ast.walk(tree):
        mod = getattr(n, "module", None) or ""
        if isinstance(n, ast.ImportFrom) and mod:
            bad = mod.startswith(BANNED_PREFIX) or (
                mod.startswith("core.tools.") and not mod.startswith("core.tools._framework"))
            if bad:
                hits.append((n.lineno, mod))
        elif isinstance(n, ast.Import):
            for a in n.names:
                if a.name.startswith(BANNED_PREFIX) or (
                        a.name.startswith("core.tools.") and not a.name.startswith("core.tools._framework")):
                    hits.append((n.lineno, a.name))
    ok(not hits, f"_framework/{name}.py 不向下越界 import" + (f"（{hits}）" if hits else ""))

print("装载：框架入口不牵出具体工具域，装载期 0 报错")
code = ("import sys;sys.path.insert(0,r'%s');import core.tools._framework.loader as L;"
        "print('SEEN' if any(m.startswith('core.tools.builtin') for m in sys.modules) else 'CLEAN')" % ROOT)
r = subprocess.run([sys.executable, "-X", "utf8", "-c", code],
                   cwd=ROOT, capture_output=True, text=True, encoding="utf-8")
ok("CLEAN" in (r.stdout or ""),
   "单导入 _framework.loader 不牵出 core.tools.builtin.*" + ("" if "CLEAN" in (r.stdout or "") else f"：{r.stdout}{r.stderr[-300:]}"))

errs = T.load_builtin()
ok(not errs, f"load_builtin() 报错为 0" + (f"（{errs[:3]}）" if errs else ""))
n = len(T.REGISTRY)
ok(n >= 80, f"内置工具注册数正常（{n} 个）")

print()
if fails:
    print(f"工具框架形状测试：{len(fails)} 项失败")
    for f in fails:
        print("  -", f)
    sys.exit(1)
print("工具框架形状测试：全过")
