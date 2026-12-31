"""设置对话框那条路径别把工具配两遍（S8-6 / 待修 #1）。

`_open_settings` 收工时做两件事：`apply_config(cfg)`（里头已经 `tools.configure(cfg)`）
和 `_after_switch()`（里头**也** `tools.configure(self.cfg)`）。同一份 cfg 连配两遍——
幂等、代价小，但它是「同一件事在两个地方各说一遍」，最容易被后来的人改歪：哪天有人
把 configure 的入参从 cfg 换成 p，第二遍就悄悄配成另一档账。

**这条去重成立的前提**（也是本测试真正要钉的东西）：`configure` 认的只有四样——
`tools.disabled`（按 provider 分档）、`web`、权限根、调度超时；而 `_after_switch` 改的
只有模型窗口与步数。四样一个都不沾，所以第二遍纯属白跑。**只要有人让 configure
开始依赖 model ctx，这条去重就是错的**，那时 test 必须红。

钉五件事：
1. `_after_switch` 有 `reconfigure` 开关、默认 True（从模型菜单过来照旧要配）；
2. 设置那条路径传的是 False（且同一行注释写明为什么）；
3. modelmenu 里 configure 确实被 `if reconfigure:` 包着，不是摆设；
4. `configure` 读的键与模型窗口无关（去重前提）；
5. `apply_model_ctx` / `apply_model_steps` 不碰那四样。
"""
import ast
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

checks = []


def check(name, ok, detail=""):
    checks.append(bool(ok))
    print(("  OK  " if ok else "  FAIL") + f" {name}" + (f" — {detail}" if detail else ""))


def parse(rel):
    src = (ROOT / rel).read_text(encoding="utf-8")
    return src, ast.parse(src)


def func(tree, name, cls=None):
    scope = tree.body
    if cls:
        scope = next(n for n in tree.body if isinstance(n, ast.ClassDef) and n.name == cls).body
    return next(n for n in scope if isinstance(n, ast.FunctionDef) and n.name == name)


# ---------- 1 / 3：modelmenu 的开关 ----------
mm_src, mm = parse("ui/shell/modelmenu.py")
f = func(mm, "_after_switch", "ModelMenuMixin")
args = [a.arg for a in f.args.args]
check("_after_switch 有 reconfigure 参数", "reconfigure" in args, str(args))
defaults = dict(zip(args[-len(f.args.defaults):], f.args.defaults)) if f.args.defaults else {}
check("reconfigure 默认 True（模型菜单过来时照旧要配）",
      isinstance(defaults.get("reconfigure"), ast.Constant) and defaults["reconfigure"].value is True,
      ast.dump(defaults.get("reconfigure")) if "reconfigure" in defaults else "没给默认值")

guarded = False
for node in ast.walk(f):
    if isinstance(node, ast.If):
        names = {n.id for n in ast.walk(node.test) if isinstance(n, ast.Name)}
        calls = [x for x in ast.walk(node) if isinstance(x, ast.Call)
                 and isinstance(x.func, ast.Attribute) and x.func.attr == "configure"]
        if "reconfigure" in names and calls:
            guarded = True
check("tools.configure 被 if reconfigure: 包着（不是放着好看）", guarded)

bare = [x for x in ast.walk(f) if isinstance(x, ast.If) and
        isinstance(x.test, ast.Constant) and x.test.value is True]
check("没有「if True:」这种假开关", not bare)

# ---------- 2：设置那条路径 ----------
st_src, st = parse("ui/shell/settings.py")
osf = func(st, "_open_settings", "SettingsMixin")
calls = [c for c in ast.walk(osf) if isinstance(c, ast.Call)
         and isinstance(c.func, ast.Attribute) and c.func.attr == "_after_switch"]
check("_open_settings 里调了 _after_switch", len(calls) == 1, str(len(calls)))
kw = calls[0].keywords if calls else []
check("传的是 reconfigure=False（同一份 cfg 刚配过，别再配一遍）",
      any(k.arg == "reconfigure" and isinstance(k.value, ast.Constant) and k.value.value is False
          for k in kw),
      str([(k.arg, getattr(k.value, "value", "?")) for k in kw]))
check("apply_config 那行的注释点名它已经 configure 过",
      "tools.configure" in st_src and "里头已经 tools.configure" in st_src)
check("_after_switch 那行注释写明「白跑」的理由", "白跑" in st_src or "别再" in st_src)

# ---------- 4：去重前提——configure 认什么 ----------
reg_src, reg = parse("core/tools/_framework/registry.py")
cf = func(reg, "configure")
body = ast.dump(cf)
read_keys = set()
for node in ast.walk(cf):
    if isinstance(node, ast.Constant) and isinstance(node.value, str) and len(node.value) < 24:
        read_keys.add(node.value)
for k in ("disabled", "provider", "web"):
    check(f"configure 读 {k}", k in read_keys, "")
check("configure 不读窗口相关键（ctx / window / max_tokens 都不该出现）",
      not ({"ctx", "window", "max_tokens"} & read_keys),
      str({"ctx", "window", "max_tokens"} & read_keys))

disp_src, disp = parse("core/tools/_framework/dispatch.py")
dcf = func(disp, "configure")
dkeys = {n.value for n in ast.walk(dcf)
         if isinstance(n, ast.Constant) and isinstance(n.value, str) and len(n.value) < 24}
check("dispatch.configure 只从 tools.scheduler 读超时/缓存/重试",
      "scheduler" in dkeys and "timeout" in dkeys and "ctx" not in dkeys, str(sorted(dkeys))[:80])

# ---------- 5：_after_switch 改的东西不碰那四样 ----------
# 注意别把 docstring 算进来：那段注释里本来就要点名 "tools.disabled"，那不是代码
body_only = "".join(ast.dump(n) for n in f.body if not (isinstance(n, ast.Expr)
                                                        and isinstance(n.value, ast.Constant)))
check("_after_switch 里没有写 tools.disabled", "disabled" not in body_only)
check("_after_switch 里没有写 web 配置", "web" not in body_only)
touched = set()
for node in ast.walk(f):
    if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute):
        touched.add(node.func.attr)
check("_after_switch 只套窗口 / 步数 / 运行时同步（不碰权限根）",
      {"apply_model_ctx", "apply_model_steps"} <= touched and "set_perm" not in touched,
      str(sorted(touched)))

print()
if all(checks):
    print(f"设置路径去重 {len(checks)}/{len(checks)} 通过")
else:
    print(f"失败 {checks.count(False)} 项 / 共 {len(checks)}")
    sys.exit(1)
