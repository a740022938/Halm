"""拆分的形状护栏：`core/agent/` 里那八件必须一直长这样。

拆大文件最怕的不是某一刀跑不通（那种当场就发现），是**下一刀悄悄把边界挪了**：
把 `self` 又塞回 `prompt.py`、让 mixin 反过来 import `core/agent/loop`、
或者搬着搬着少了一个方法没人吭声。这个测试只钉形状，不测行为：

1. 四个 mixin 都在 `Agent` 的 MRO 里，且 `Agent` 自己没有重复定义它们的方法；
2. 33 个已搬走的方法一个不少，还挂在对应的 mixin 上（名字不能改，UI 靠它）；
3. `prompt.py` 里没有 `self`、没有副作用入口（只有纯函数）；
4. 新文件不 import `core.agent.loop`（成环），`prompt` 单独导入不牵出主循环。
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


from core import agent as A  # noqa: E402
from core.agent.dialog import DialogsMixin  # noqa: E402
from core.agent.emit import EmitMixin  # noqa: E402
from core.agent.finish import FinishMixin  # noqa: E402
from core.agent.state import StateMixin  # noqa: E402
from core.agent.tools import LoopToolsMixin  # noqa: E402

MIXIN_METHODS = {
    DialogsMixin: ["_ask", "resolve_approval", "_ask_user", "resolve_answer",
                   "_need_confirm", "_confirm_grant", "resolve_grant"],
    EmitMixin: ["_emit_artifact", "_emit_marked", "_unwrap_plan", "_ui_tool",
                "_ui_brief_data", "_on_progress", "_on_metrics", "_on_usage",
                "_image_turn", "_img_note"],
    StateMixin: ["_pickup", "_save", "_save_open", "_face_fields", "use_session",
                 "_ratio_key", "_reconcile_vision", "thinking_on", "add_user",
                 "reset", "_memory_candidates"],
    FinishMixin: ["_finish", "_abort", "_close_turn", "_wall_stop", "_limit_wrap"],
    LoopToolsMixin: ["_guard", "_par_ok", "_batches", "_run_group", "_exec_one",
                     "_hide_secrets", "_trace_tool", "_call_key"],
}

print("mixin 组成")
mro = A.Agent.__mro__
for m in MIXIN_METHODS:
    ok(m in mro, f"{m.__name__} 在 Agent 的 MRO 里")

print("41 个方法各就各位")
for m, names in MIXIN_METHODS.items():
    missing = [n for n in names if not hasattr(m, n)]
    ok(not missing, f"{m.__name__} 的 {len(names)} 个方法齐" + (f"，缺 {missing}" if missing else ""))

# 方法只能住在 mixin 里，不能两边各留一份（留一份就会出现「改了没生效」）
own = {n for n in A.Agent.__dict__ if not n.startswith("__")}
dup = sorted(own & {n for names in MIXIN_METHODS.values() for n in names})
ok(not dup, f"Agent 自己没重复定义已搬走的方法（多出 {dup}）" if dup else "Agent 自己没重复定义已搬走的方法")

# 循环骨架只该剩这三样：构造、一轮、停
ok(own == {"run", "stop"} and "__init__" in A.Agent.__dict__,
   f"Agent 自己只剩 __init__ / run / stop（实际 {sorted(own)}）")

total = sum(len(v) for v in MIXIN_METHODS.values())
ok(total == 41, f"搬走的正好 41 个（数到 {total}）")
ok(A.Agent.MAX_PAR == 4 and "MAX_PAR" in LoopToolsMixin.__dict__,
   "MAX_PAR 跟着 _batches 走（Agent.MAX_PAR 靠继承仍是 4）")

print("prompt 是纯函数区")
src = (ROOT / "core" / "agent" / "prompt.py").read_text(encoding="utf-8")
tree = ast.parse(src)
selfs = [n.lineno for n in ast.walk(tree) if isinstance(n, ast.Name) and n.id == "self"]
ok(not selfs, "没有任何 self 引用" + (f"（行 {selfs}）" if selfs else ""))
kinds = {type(n).__name__ for n in tree.body}
ok("ClassDef" not in kinds, "里面没有类（只有函数与常量）")
ok("global " not in src and "nonlocal " not in src, "没有 global / nonlocal（不共享可变状态）")

print("不成环")
for f in ("prompt", "dialog", "emit", "state", "finish", "tools", "turn_prompt"):
    p = ROOT / "core" / "agent" / f"{f}.py"
    hits = []
    for n in ast.walk(ast.parse(p.read_text(encoding="utf-8"))):
        # 只认「拉整包/拉主循环」这一种成环写法；同层兄弟用完整路径 import 是正常依赖
        mod = getattr(n, "module", None) or ""
        if isinstance(n, ast.ImportFrom) and mod in ("core.agent", "core.agent.loop"):
            hits.append(n.lineno)
        elif isinstance(n, ast.Import) and any(a.name in ("core.agent", "core.agent.loop") for a in n.names):
            hits.append(n.lineno)
    ok(not hits, f"{f}.py 不 import 整包/主循环 core.agent[.loop]" + (f"（行 {hits}）" if hits else ""))

code = ("import sys;sys.path.insert(0,r'%s');import core.agent.prompt;"
        "print('LOOP' if 'core.agent.loop' in sys.modules else 'CLEAN')" % ROOT)
r = subprocess.run([sys.executable, "-X", "utf8", "-c", code],
                   cwd=ROOT, capture_output=True, text=True, encoding="utf-8")
ok("CLEAN" in (r.stdout or ""),
   "单导入 core.agent.prompt 不会牵出主循环 core.agent.loop" + ("" if "CLEAN" in (r.stdout or "") else f"：{r.stdout}{r.stderr[-300:]}"))

print()
if fails:
    print(f"拆分形状测试：{len(fails)} 项失败")
    for f in fails:
        print("  -", f)
    sys.exit(1)
print("拆分形状测试：全过")
