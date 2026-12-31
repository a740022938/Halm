"""右栏怎么摆：进度（计划 + 任务 + 自治）在主场，预览随时接管（S7n-2 从 layout.py 切出）。

为什么单独一份：这一栏有「一场两用」（进度 ↔ 预览）、面板一律走注册表、还有一串
「谁接管」的连线（全场只许一处出声的 hush hook、回到看过的那件、进度角标）。
它跟中栏的输入区没有一处共用，混在一份文件里改哪边都得先扫一遍另一边。

约定同 `layout.py`：收一个 `w`（MainWindow 实例），一律写 `w.xxx = ...`。
"""
from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QPushButton, QScrollArea, QStackedWidget, QVBoxLayout, QWidget,
)

from ui.shell.controls import _FitScroll
from ui.shell.panels import REGISTRY as PANELS
from ui.widgets import chat_view
from ui.widgets.panel import Panel
from ui.widgets.preview import PreviewPanel


def build_panels(w) -> QWidget:
    """右栏：进度（计划 + 任务 + 自治）在主场，预览随时接管。"""
    right = QWidget()
    rv = QVBoxLayout(right)
    rv.setContentsMargins(0, 0, 0, 0)
    rv.setSpacing(8)

    # ① 进度 = 计划 + 任务。它们答的是同一个问题「这活儿走到哪了」：
    #    计划是模型自己排的步骤，任务是后台在跑的活。分成两个面板，
    #    等于让用户在两个都关着的盒子里找同一件事。
    # 面板一律从注册表取（S7l）：摆哪、什么顺序、有没有占位，都由
    # `ui/shell/panels.py` 那份清单说了算；这里只负责连线与布局。
    w.plan = PANELS.make("plan")
    w.plan.changed.connect(w._fit_plan_view)
    w.plan.changed.connect(w._sync_plan_badge)
    w.plan.changed.connect(w._follow_plan)   # 有计划就把收着的右栏叫出来
    w.plan_view = _FitScroll()
    w.plan_view.resized.connect(w._fit_plan_view)
    w.plan_view.setWidgetResizable(True)
    w.plan_view.setFrameShape(QScrollArea.NoFrame)
    w.plan_view.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
    w.plan_view.setWidget(w.plan)
    w.plan_view.setMaximumHeight(150)

    w.task_list = PANELS.make("jobs")
    w.task_list.changed.connect(w._on_tasks_changed)
    w.task_list.ask_model.connect(w.ask_about_job)
    w.task_view = QScrollArea()
    w.task_view.setWidgetResizable(True)
    w.task_view.setFrameShape(QScrollArea.NoFrame)
    w.task_view.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
    w.task_view.setWidget(w.task_list)

    w.progress_box = QWidget()
    pv = QVBoxLayout(w.progress_box)
    pv.setContentsMargins(0, 0, 0, 0)
    pv.setSpacing(6)
    pv.addWidget(w.plan_view, 0)
    pv.addWidget(w.task_view, 1)
    w.auto_panel = PANELS.make("autonomous")
    w.auto_panel.delete_requested.connect(w._on_panel_delete_auto)
    w.auto_panel.open_observer.connect(w._open_observer)
    w.auto_panel_box = Panel("自治任务", w.auto_panel, expanded=False)
    w.auto_panel_box.hide()      # 平时右栏只剩进度；开自治任务时再摊出来
    pv.addWidget(w.auto_panel_box, 0)
    w.progress_panel = Panel("进度", w.progress_box, expanded=True)

    # 右栏一场两用（第七十七刀）：
    #   平时  —— 进度（计划 + 任务 + 流程），地标在这儿，用户认这个位置
    #   出制品 —— 换成预览：点对话里哪张卡就看哪张，✕ 回进度
    # 为什么不两栏并排：右栏本来就只有 380px，竖着再切一半，图和字都看不清；
    # 而且「正在排队干活」和「这件东西长什么样」从来不是同时要看的两件事。
    w.preview = PreviewPanel()
    w.preview.closed.connect(w._show_progress)
    # 全场只许一处出声（第八十三刀）：对话里那张卡开始播时，把右栏这台按停。
    # 反方向不用挂——右栏 load 时自己会 _hush(None)。
    chat_view.set_hush_hook(w.preview.stop_media)

    # 回到看过的那一件（第七十九刀）：产物卡一滚出屏幕，就再没有入口回预览了。
    # 这行只在「进度的页面上、而且右栏确实记得一件」时出现——
    # 它回答的是「你刚才在看什么」，所以摆在进度页的题头上，不占底栏。
    w.last_seen = QPushButton("")
    w.last_seen.setObjectName("lastSeen")
    w.last_seen.setCursor(Qt.PointingHandCursor)
    w.last_seen.setToolTip("回到刚才那件的预览")
    w.last_seen.clicked.connect(lambda: w._back_to_preview())
    w.last_seen.hide()

    w.progress_page = QWidget()
    pg = QVBoxLayout(w.progress_page)
    pg.setContentsMargins(0, 0, 0, 0)
    pg.setSpacing(4)
    pg.addWidget(w.last_seen, 0)
    pg.addWidget(w.progress_panel, 1)

    w.right_stack = QStackedWidget()
    w.right_stack.addWidget(w.progress_page)
    w.right_stack.addWidget(w.preview)
    rv.addWidget(w.right_stack, 1)

    # ② 运行信息：退休。Token / 上下文 / 工具数属于「要查才查」的东西，
    #    不值得常驻一列——真正随时要看的（模型、能不能用）已经在顶栏了。
    #    对象留着不删：`_update_info` 照常写，将来想恢复一行 show() 就行。
    w.info = PANELS.make("info")
    w.info_panel = Panel("运行信息", w.info, expanded=False)
    w.info_panel.hide()

    w._fit_plan_view()
    return right
