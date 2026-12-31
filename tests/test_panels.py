"""面板注册表与内核门面测试（S7l / U01、U02）。

验五件事：
    1. 注册表规矩：ready 必须给工厂、planned 必须能说清「为什么还没有」、
       同名覆盖而不是重复登记、排序按 order + id；
    2. `builtin()` 幂等：反复调还是那六页（四可真造、二是占位）；
    3. `make()`：ready 出门面控件、planned 出占位卡（带说明文字）、瞎 id 直接报错；
    4. 门面只读不改：会话/忙碌/指标/汇总/错误码/能力域都有出口，且**不 import Qt**
       （门面要能被无界面脚本直接跑，这是它能被测试的前提）；
    5. 命令口有默认命令（S7l），stop/ sessions/ busy 真能答。
"""
import os
import sys
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from PySide6.QtWidgets import QApplication            # noqa: E402

app = QApplication.instance() or QApplication([])

from ui.shell import panels as P                      # noqa: E402
from ui.shell.adapter import KERNELS                  # noqa: E402
from ui.widgets.placeholder import PlaceholderCard    # noqa: E402

checks = []


def chk(name, ok, detail=""):
    checks.append(bool(ok))
    print(("  OK  " if ok else "  FAIL") + f" {name}" + (f" — {detail}" if detail else ""))


reg = P.PanelRegistry()

# ---------- 1. 规矩 ----------
reg.register(P.PanelSpec("b", "乙", order=20, factory=lambda parent=None: None))
reg.register(P.PanelSpec("a", "甲", order=10, factory=lambda parent=None: None))
chk("按 order 排，同序按 id", [s.id for s in reg.all()] == ["a", "b"],
    str([s.id for s in reg.all()]))

for bad, why in (
    (P.PanelSpec("", "空 id", factory=lambda parent=None: None), "空 id"),
    (P.PanelSpec("x", "没工厂", status=P.READY), "ready 没工厂"),
    (P.PanelSpec("y", "瞎状态", status="soon", factory=lambda parent=None: None), "状态非法"),
):
    try:
        reg.register(bad)
        ok = False
    except ValueError:
        ok = True
    chk(f"拒收：{why}", ok)

reg.register(P.PanelSpec("a", "甲改", order=10, factory=lambda parent=None: None))
chk("同名覆盖不重复", len(reg.all()) == 2 and reg.get("a").label == "甲改")
chk("planned 单独列", reg.planned() == [])
chk("brief 不含工厂函数", callable(reg.get("a").brief().get("factory")) is False)

# planned 仍是「一等公民」：现役六页都接上了，但这条通道本身还得能走
# （以后加新页一定是先写 planned 再补实现）。
reg2 = P.PanelRegistry()
reg2.register(P.PanelSpec("soon", "以后", status=P.PLANNED, note="还没做，先占个位"))
ph = reg2.make("soon")
chk("planned 造出占位卡", isinstance(ph, PlaceholderCard), ph.__class__.__name__)
chk("planned 单独列", reg2.planned() != [] and reg2.planned()[0].id == "soon")

# ---------- 2. builtin 幂等 ----------
P.REGISTRY.clear()
P.builtin()
first = P.REGISTRY.ids()
P.builtin()
chk("builtin 幂等", P.REGISTRY.ids() == first, str(first))
chk("六页都在", set(first) == {"plan", "jobs", "autonomous", "info", "capability", "observe"})
chk("六页全真造（没有占位页了）",
    len(P.REGISTRY.all(status=P.READY)) == 6 and len(P.REGISTRY.planned()) == 0,
    str([(s.id, s.status) for s in P.REGISTRY.all()]))

# ---------- 3. make ----------
plan = P.REGISTRY.make("plan")
chk("ready 造出真控件", plan is not None and plan.__class__.__name__ == "PlanPanel",
    plan.__class__.__name__)
cap = P.REGISTRY.make("capability")
chk("能力页造出真控件（S7o-14 接上了）",
    cap.__class__.__name__ == "CapabilityPage", cap.__class__.__name__)
obs = P.REGISTRY.make("observe")
chk("观测页造出真控件（S7o-18 接上了）",
    obs.__class__.__name__ == "ObservePage", obs.__class__.__name__)
chk("观测页出窗时账已装好", getattr(obs, "_data", None) is not None)
try:
    P.REGISTRY.make("不存在")
    raised = False
except KeyError as e:
    raised = "没有这个面板" in str(e)
chk("瞎 id 直接报错", raised)

# ---------- 4. 门面 ----------
src = (ROOT / "ui" / "shell" / "adapter.py").read_text(encoding="utf-8")
chk("门面不 import Qt", "PySide6" not in src and "QtWidgets" not in src)
import ast                                            # noqa: E402
_tree = ast.parse(src)
_agent_calls = [n for n in ast.walk(_tree)
                if isinstance(n, ast.Call) and isinstance(n.func, ast.Name)
                and n.func.id == "Agent"]
chk("门面不造 Agent（代码里没有这个调用）", not _agent_calls, f"{len(_agent_calls)} 处")
chk("指标是列表", isinstance(KERNELS.metrics(5), list))
summ = KERNELS.summary()
chk("汇总有累计字段", {"turns", "tool_calls", "tool_fails", "avg_elapsed"} <= set(summ), str(summ))
dom = KERNELS.domains()
chk("九个能力域都读得到", len(dom["domains"]) == 9 and dom["errors"] == [],
    str(list(dom["domains"])))
chk("能力简报每域一条", len(KERNELS.capabilities()) == 9
    and all({"name", "label", "caps"} <= set(b) for b in KERNELS.capabilities()))
chk("会话表是列表", isinstance(KERNELS.sessions(), list))
chk("没跑的会话 busy 为空", KERNELS.busy("nope") == "")

got = []
tok = KERNELS.watch(lambda e: got.append(e), sid="s-adapter")
KERNELS.bus().publish({"type": "step", "sid": "s-adapter", "index": 1})
chk("订阅能收到", len(got) == 1, str(got))
KERNELS.unwatch(tok)
KERNELS.bus().publish({"type": "step", "sid": "s-adapter", "index": 2})
chk("退订后不再收", len(got) == 1)
chk("退订空 token 返回假", KERNELS.unwatch(None) is False)

# ---------- 5. 默认命令 ----------
names = KERNELS.commands().names()
chk("默认命令齐了", {"stop", "sessions", "busy", "metrics", "summary", "find"} <= set(names),
    str(names))
chk("sessions 命令能答", isinstance(KERNELS.commands().send("sessions"), dict))
chk("find 不认识的码也不炸",
    KERNELS.commands().send("find", code="HALM-E-deadbeef")["known"] is True)
chk("find 瞎串给 known=False",
    KERNELS.commands().send("find", code="瞎写")["known"] is False)

# ---------- 6. 接线护栏：主窗口不再自己 new 视图页 ----------
mw = (ROOT / "ui" / "shell" / "main_window.py").read_text(encoding="utf-8")
# S7n-1：摆件代码搬进 ui/shell/layout.py，主窗只剩转调——两处合起来看才算数
# S7n-2：摆件又切成三份（layout 骨架 + layout_center 中栏 + layout_right 右栏），三份合看
lay = (ROOT / "ui" / "shell" / "layout.py").read_text(encoding="utf-8")
lay_c = (ROOT / "ui" / "shell" / "layout_center.py").read_text(encoding="utf-8")
lay_r = (ROOT / "ui" / "shell" / "layout_right.py").read_text(encoding="utf-8")
chk("主窗口不再直接 import 视图页",
    not any(f"from ui.views.{m} import" in mw for m in
            ("plan", "jobs", "autonomous", "info")))
chk("主窗口不再自己 new 视图页",
    not any(f"{cls}(" in mw for cls in ("PlanPanel", "JobsPanel", "AutonomousPanel", "InfoPanel")))
chk("面板一律从注册表取（主窗 + 三份摆件合看）",
    "PANELS.make(" in lay_r and "panels_builtin()" in mw)
chk("摆件的事不在主窗里了（只剩一行转调）",
    "_layout.build_ui(self)" in mw and "QSplitter(" not in mw)
_bar_src = lay_c.split("def build_bar(w)")[1]
chk("提示位在底栏那行、不在输入行（搬走过一次，别再搬回去）",
    "composer_hint" not in _bar_src and (lay + lay_c).count("w.composer_hint") >= 2)

ok = all(checks)
print(f"\n面板与门面测试 {sum(checks)}/{len(checks)}:", "通过" if ok else "失败")
sys.exit(0 if ok else 1)
