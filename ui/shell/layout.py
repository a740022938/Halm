"""主窗怎么摆：顶栏 / 左栏 / 三栏骨架 / 底下一行小字（S7n-1 搬出，S7n-2 切三份）。

这一整套「把控件摆出来」原先写在 `main_window.py` 里，和事件分发、窗口生命周期
混在同一份 689 行的文件里——改个间距得从头翻一遍。S7n-1 把它整块搬出来，S7n-2 又
按「谁的活归谁」切成三份：

* **本文件（骨架）**——整窗的框：顶栏、三栏 `QSplitter`、右栏宽度记忆、左栏导航、
  最底那行小字。这些是「一个窗只有一份」的东西，跟哪一栏装的是什么无关。
* **`layout_center.py`**——中栏：对话流、待发附件条、输入框、底下那一条下拉行。
* **`layout_right.py`**——右栏：进度（计划 + 任务 + 自治）、预览接管、运行信息。

约定不变：这里的函数都收一个 `w`（MainWindow 实例），一律写 `w.xxx = ...`。
调用方只留一行转调，方法签名与老的一致。为了让切分对调用方**完全不可见**，
另两份的函数在本文件末尾统一再导出——`main_window` 的六个 `_build_*` 与测试
都还按 `layout.build_center` 这种老名字取，一个都不用改。
"""
from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import (
    QLabel, QPushButton, QSplitter, QVBoxLayout, QWidget,
)

from ui.shell.controls import MAX_W, RIGHT_INIT
from ui.shell.sidebar import Sidebar
from ui.widgets.top_bar import TopBar

# 门面再导出：切分对 main_window 与测试**不可见**——它们还按老名字取
# （`layout.build_center` / `layout.build_panels`）。这两份都不反向 import 本文件，
# 所以放顶部不构成循环。
from ui.shell.layout_center import build_bar, build_center, sync_bottom_col  # noqa: F401
from ui.shell.layout_right import build_panels                               # noqa: F401


def build_ui(w) -> None:
    """整窗骨架：顶栏一条 + 三栏 + 底下一行小字。"""
    from PySide6.QtWidgets import QHBoxLayout

    central = QWidget()
    w.setCentralWidget(central)
    outer = QVBoxLayout(central)
    # 左右不留边：顶栏要一路铺到窗口两头（像大厂客户端那道工具栏），
    # 边距交给正文那一层自己留（见下面的 body / status_row）。
    outer.setContentsMargins(0, 0, 0, 12)
    outer.setSpacing(8)

    # 顶上那一条：灯答「能不能干活」，中间那行答「在干什么」。
    # 状态是定语、内容是主语，所以模型在左、进度在中。
    w.topbar = TopBar()
    w.topbar.stopped.connect(w._stop)
    w.topbar.picked.connect(w._model_menu)
    w.topbar.perf_clicked.connect(w._open_monitor)
    outer.addWidget(w.topbar)

    split = QSplitter(Qt.Horizontal)
    split.setHandleWidth(6)
    # 右栏能一路拖到 0：它是「制品区」，平时可以完全让出屏幕，
    # 将来代码/图片/视频要预览了再拖出来，不画"待放内容"的空框。
    split.setChildrenCollapsible(True)
    # 三栏外面这层壳负责 12px 边距：顶栏已经贴到窗口两头，正文仍要缩进来。
    body = QWidget()
    body.setObjectName("bodyWrap")
    bl = QHBoxLayout(body)
    bl.setContentsMargins(12, 0, 12, 0)
    bl.setSpacing(0)
    bl.addWidget(split)
    outer.addWidget(body, 1)
    w.split = split

    split.addWidget(build_sidebar(w))
    split.addWidget(build_center(w))
    split.addWidget(build_panels(w))

    # 右栏第一次开是收着的（RIGHT_INIT=0）：先把地方让给对话，要进度再拖出来。
    # 拖成多宽就记多宽——下次开还在那儿，别让人每次重拖（第八十一刀）。
    # 出制品时右栏会自己长回来（见 rightpane._widen_right），收着也不耽误看图。
    ui = w.cfg.get("ui") or {}
    rw = ui.get("right_width", RIGHT_INIT)
    try:
        rw = max(0, min(MAX_W, int(rw)))
    except (TypeError, ValueError):
        rw = RIGHT_INIT
    split.setSizes([220, 700, rw])
    split.setStretchFactor(0, 0)
    split.setStretchFactor(1, 1)
    split.setStretchFactor(2, 0)

    # 拖动结束才写盘（拖的过程中每像素都写一次 config.json 太浪费）
    w._width_timer = QTimer(w)
    w._width_timer.setSingleShot(True)
    w._width_timer.setInterval(400)
    w._width_timer.timeout.connect(w._remember_width)
    split.splitterMoved.connect(lambda *_: w._width_timer.start())

    # 双击中间那根把手 = 右栏回默认宽（收着的时候顺手把它拉出来）。
    # 拖偏了的人不用去猜「原来是多少」，一下回到 380。
    w._right_handle = split.handle(1)        # 0 号是导航/对话之间那根
    w._right_handle.setToolTip("双击：右栏回到默认宽")
    w._right_handle.installEventFilter(w)

    # 底下一行小字：工作目录 · 权限 · 工具数，进度事件也写这儿。
    # 以前挂在 QStatusBar 上——那条东西不吃外面的 12px 边距，字从窗口最左边
    # 起笔，和上面的三栏错开一截，看着像忘了对齐。挪进同一个布局就齐了。
    status_row = QWidget()
    sl = QHBoxLayout(status_row)
    sl.setContentsMargins(12, 0, 12, 0)   # 跟正文的 12px 边距对齐
    sl.setSpacing(8)
    w.status = QLabel("")
    w.status.setObjectName("statusText")
    sl.addWidget(w.status, 1)
    # 提示位（`_note` 的唯一出口）就摆在这条小字的右边：平时空着，有事才亮一个
    # 黄点加一句话，到点自己收。它从输入行搬过来是因为那儿挤不下——两个下拉 +
    # 角色 + 五颗胶囊已经把一行占满，再加一句话就把它们全压成截字（真件图上看出来的）。
    w.composer_hint = QLabel("")
    w.composer_hint.setObjectName("composerHint")
    w.composer_hint.setMaximumWidth(620)
    w.composer_hint.hide()
    sl.addWidget(w.composer_hint, 0, Qt.AlignRight)
    w.phone_btn = QPushButton("手机")
    w.phone_btn.setObjectName("phoneBadge")
    w.phone_btn.setCursor(Qt.PointingHandCursor)
    w.phone_btn.setFixedHeight(20)
    w.phone_btn.setToolTip("手机扫码连接本机 Agent（同一局域网）")
    w.phone_btn.clicked.connect(w._show_phone)
    if not w.phone_url:
        w.phone_btn.hide()
    sl.addWidget(w.phone_btn, 0, Qt.AlignRight)
    # 角标：右栏被预览占着的时候，「进度」还剩这么一颗小方块在地上。
    # 它同时是「进度没丢」的凭据和回进度的门——不然预览一开，人以为进度没了。
    w.plan_badge = QPushButton("")
    w.plan_badge.setObjectName("planBadge")
    w.plan_badge.setCursor(Qt.PointingHandCursor)
    w.plan_badge.setFixedHeight(20)
    w.plan_badge.setToolTip("回到进度（计划 / 任务 / 流程）")
    w.plan_badge.clicked.connect(lambda: w._show_progress())
    w.plan_badge.hide()
    sl.addWidget(w.plan_badge, 0, Qt.AlignRight)
    outer.addWidget(status_row)

    w.chat.render_history(w.ctl.session_messages())
    w._refresh_sidebar()
    w._refresh_status()
    w._sync_topbar()


def build_sidebar(w) -> QWidget:
    """左栏导航。九个信号一挂，逻辑都在各自 mixin 里。"""
    w.sidebar = Sidebar()
    w.sidebar.new_session.connect(w._new_session)
    w.sidebar.settings.connect(w._settings)
    w.sidebar.mcp_manage.connect(w._mcp_manage)
    w.sidebar.session_selected.connect(w._switch_session)
    w.sidebar.session_delete.connect(w._delete_session)
    w.sidebar.session_export.connect(w._export_session)
    w.sidebar.search_changed.connect(w._search_sessions)
    w.sidebar.autonomous_new.connect(w._start_autonomous)
    w.sidebar.capability.connect(w._capability)
    w.sidebar.observe.connect(w._observe)
    w.sidebar.browser.connect(w._browser)
    w.sidebar.imagegen.connect(w._imagegen)
    w.sidebar.videogen.connect(w._videogen)
    w.sidebar.downloads.connect(w._downloads)
    return w.sidebar


# 门面再导出见文件头部的 import——这里只声明对外名字。
__all__ = ["build_ui", "build_sidebar", "build_center", "build_bar",
           "build_panels", "sync_bottom_col"]
