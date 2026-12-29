"""面板注册表（S7l / U02）：加一个面板 = 一个文件 + 一行注册。

**要解决的问题**：右栏那几页（计划 / 任务 / 自治 / 信息）现在是在主窗口里
一个个 `PlanPanel(...)`、`JobsPanel(...)` 硬写出来的，摆哪、什么顺序、
有没有角标，全散在 `_build_ui` 里。再加一页就得改主窗口的三处地方，
并且「还差哪一页」这种话没地方写。

**这里定三件事**：

1. `PanelSpec` 是一页的身份证：`id`（稳定，别改名）、`label`（人看的）、
   `icon`、`where`（right/side/center）、`status`（ready/planned）、
   `factory(parent)`、`note`（planned 的说明：为什么还没做、去哪先看）。
2. `status="planned"` 也是**一等公民**：它会在界面上占一张「规划中」的占位卡，
   而不是从列表里消失。留着位置，比只在文档里写一行更不容易忘。
3. `make(id)` 只造一件东西：ready 的交真控件，planned 的交占位卡。
   谁调都一样——这样主窗口、能力页、将来的命令面板看到的是同一份事实。

**注册是幂等的**：`builtin()` 重复调用不会重复登记（同名直接覆盖），
进程里只有一份 `REGISTRY`。
"""
from dataclasses import dataclass, field
from typing import Callable

READY = "ready"
PLANNED = "planned"


@dataclass(frozen=True)
class PanelSpec:
    id: str
    label: str
    icon: str = ""
    where: str = "right"                     # right / side / center
    status: str = READY
    factory: Callable = None                 # factory(parent=None) -> QWidget
    note: str = ""                           # planned 时写清「为什么还没有、先看哪儿」
    order: int = 100                         # 同一栏里的排序（小的在前）
    extra: dict = field(default_factory=dict)

    def is_ready(self) -> bool:
        return self.status == READY and callable(self.factory)

    def brief(self) -> dict:
        """给界面 / 日志 / 测试用的短描述（不含 factory，别把函数塞进 JSON）。"""
        return {"id": self.id, "label": self.label, "icon": self.icon,
                "where": self.where, "status": self.status,
                "note": self.note, "order": self.order,
                "ready": self.is_ready()}


class PanelRegistry:
    def __init__(self):
        self._items: dict[str, PanelSpec] = {}

    def register(self, spec: PanelSpec) -> PanelSpec:
        if not spec.id:
            raise ValueError("面板 id 不能为空")
        if spec.status not in (READY, PLANNED):
            raise ValueError(f"面板状态只能是 {READY}/{PLANNED}：{spec.status!r}")
        if spec.status == READY and not callable(spec.factory):
            # 说自己是 ready 却拿不出控件，界面上就是一页空白；当场拒掉比运行时才发现好
            raise ValueError(f"ready 面板必须给 factory：{spec.id}")
        self._items[spec.id] = spec
        return spec

    def get(self, pid: str) -> PanelSpec | None:
        return self._items.get(pid)

    def all(self, where: str = "", status: str = "") -> list[PanelSpec]:
        items = [s for s in self._items.values()
                 if (not where or s.where == where)
                 and (not status or s.status == status)]
        return sorted(items, key=lambda s: (s.order, s.id))

    def planned(self) -> list[PanelSpec]:
        return self.all(status=PLANNED)

    def ids(self) -> list[str]:
        return [s.id for s in self.all()]

    def clear(self) -> None:
        self._items.clear()

    def make(self, pid: str, parent=None):
        """按 id 造控件。ready 造真控件，planned 造占位卡，没有这个 id 就报错。

        占位卡在这里才 import Qt：注册表本身要能被无界面测试直接跑。
        """
        spec = self.get(pid)
        if spec is None:
            raise KeyError(f"没有这个面板：{pid}")
        if spec.is_ready():
            return spec.factory(parent)
        from ui.widgets.placeholder import PlaceholderCard
        return PlaceholderCard(spec.label, spec.note, spec.icon, parent=parent)


REGISTRY = PanelRegistry()


def _mk(cls_path: str):
    """惰性工厂：注册表 import 时不碰 Qt，真造的时候才 import 控件模块。"""
    mod, name = cls_path.rsplit(":", 1)

    def build(parent=None):
        from importlib import import_module
        cls = getattr(import_module(mod), name)
        return cls(parent) if parent is not None else cls()
    return build


def _capability_page(parent=None):
    """能力页：造出来顺手装一遍数据，别造一个空壳给人看。

    （`_mk` 不能直接用：`CapabilityPage(load, parent)` 的第一个位置是数据源，
    被当成 parent 传进去就会把窗口当函数调。）
    """
    from ui.views.capability import CapabilityPage
    page = CapabilityPage(parent=parent)
    page.reload()
    return page


def _observe_page(parent=None):
    """观测页：造出来先读一遍账，别造个空壳等三秒。"""
    from ui.views.observe import ObservePage
    page = ObservePage(parent=parent)
    page.reload()
    return page


def builtin() -> PanelRegistry:
    """登记现有面板 + 还没做的面板。幂等：重复调用只是覆盖同 id 的那几条。"""
    specs = [
        # —— 已有的四页（右栏「进度」里那几块）——
        PanelSpec("plan", "计划", "▤", where="right", order=10,
                  factory=_mk("ui.views.plan:PlanPanel")),
        PanelSpec("jobs", "任务", "⏱", where="right", order=20,
                  factory=_mk("ui.views.jobs:JobsPanel")),
        PanelSpec("autonomous", "自治", "🤖", where="right", order=30,
                  factory=_mk("ui.views.autonomous:AutonomousPanel")),
        PanelSpec("info", "信息", "ℹ", where="right", order=40,
                  factory=_mk("ui.views.info:InfoPanel")),
        # —— 能力页：S7o-14 接上了。它不在右栏里挤着，是一扇独立的清点窗
        #    （左：能力域 / 中：工具 / 右：接入状态），where 写 window 就是这个意思。
        PanelSpec("capability", "能力", "🧩", where="window", order=50,
                  factory=_capability_page),
        PanelSpec("observe", "观测", "📈", where="window", order=60,
                  factory=_observe_page),
    ]
    for s in specs:
        REGISTRY.register(s)
    return REGISTRY
