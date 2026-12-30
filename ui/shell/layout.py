"""主窗怎么摆：顶栏 / 三栏 / 对话区 / 输入区 / 右栏面板（S7n-1）。

这一整套「把控件摆出来」原先写在 `main_window.py` 里，和事件分发、窗口生命周期
混在同一份 689 行的文件里——改个间距得从头翻一遍。搬到这儿以后分工是：
`main_window.py` 管「装起来 + 收事件」，摆件的事都在这一个文件里。

约定：这里的函数都收一个 `w`（MainWindow 实例），一律写 `w.xxx = ...`。
调用方只留一行转调，方法签名与老的一致，别的 mixin 和测试不用改。
"""
from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import (
    QLabel, QPushButton, QScrollArea, QSizePolicy, QSplitter, QStackedWidget,
    QVBoxLayout, QWidget,
)

from core import abilities
from ui.widgets import chat_view
from ui.widgets.chat_view import ChatView
from ui.widgets.panel import Panel
from ui.widgets.preview import PreviewPanel
from ui.widgets.top_bar import TopBar
from ui.shell.controls import (
    ACCESS_ITEMS, MAX_W, MIN_CENTER_W, RIGHT_INIT, THINK_ITEMS,
    _ColBox, _Composer, _ComposerBox, _FitScroll,
)
from ui.shell.panels import REGISTRY as PANELS
from ui.shell.sidebar import Sidebar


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
    return w.sidebar


def build_center(w) -> QWidget:
    """中栏：对话流 + 待发附件条 + 输入框 + 底下那一条下拉行。"""
    from PySide6.QtWidgets import QHBoxLayout

    center = QWidget()
    # 对话区能被挤窄，但不该被它自己的内容定死：QWidget 的 minimumSizeHint
    # 是「按内容算出来的最小宽」，一条长路径/长代码就能把它顶到 900，
    # 于是右栏拖到一半就撞墙——鼠标还在拖，宽度不动，像卡住了（第八十一刀）。
    # 显式给一条底线，让「自由大小」真的自由。
    center.setMinimumWidth(MIN_CENTER_W)
    cv = QVBoxLayout(center)
    cv.setContentsMargins(0, 0, 0, 0)
    cv.setSpacing(8)

    w.chat = ChatView()
    w.chat.retry_requested.connect(w._retry)
    w.chat.edit_requested.connect(w._edit)
    w.chat.files_dropped.connect(w._on_files_dropped)
    w.chat.preview_requested.connect(w._preview_artifact)
    w.chat.answer_ready.connect(w._on_answer)
    cv.addWidget(w.chat, 1)

    # 输入区是一个整体（圆角外壳），不是「框 + 旁边一根按钮」。
    # 身高归 _fit_input 管：单行 44，随内容长到 200。
    w.input = _Composer()
    w.input.setPlaceholderText(
        "描述任务，Enter 发送 · Shift+Enter 换行 · 拖图或直接粘贴截图")
    w.input.setFixedHeight(44)
    w.input.textChanged.connect(w._fit_input)
    w.input.submitted.connect(w._send)
    w.input.image_pasted.connect(w._on_image_pasted)

    # 待发附件条：粘了图就在这排小预览，发出去之前随时能删
    w._atts = []
    w.att_bar = QWidget()
    w.att_bar.setObjectName("attBar")
    w._att_row = QHBoxLayout(w.att_bar)
    w._att_row.setContentsMargins(0, 0, 0, 0)
    w._att_row.setSpacing(6)
    w.att_bar.hide()

    # 发送和停止是同一个动作的两种状态：空闲是「↑」，跑起来变「■」。
    # 拆成两个常驻按钮，等于一半时间摆着个灰的，还白占输入框里那块地儿。
    # 字面用符号不给文字：30px 的圆钮塞不下「发送」两个字，含义交给 tooltip。
    w.run_btn = QPushButton("↑")
    w.run_btn.setObjectName("runBtn")
    w.run_btn.setCursor(Qt.PointingHandCursor)
    w.run_btn.setToolTip("发送（Enter / Ctrl+Enter）")
    w.run_btn.setAccessibleName("发送")
    w.run_btn.clicked.connect(w._on_run_btn)

    w._composer_box = _ComposerBox()
    w._composer_box.attach(w.input, w.run_btn)

    # 输入框这一条必须和正文同宽、同位置。上面居中、下面拉满整屏，
    # 看着就是排版错版——"书页"得从顶到底都是同一条边。
    w._bottom = _ColBox()
    w._bottom.resized.connect(w._sync_bottom_col)
    bh = QHBoxLayout(w._bottom)
    bh.setContentsMargins(0, 0, 0, 0)
    bh.setSpacing(0)
    w._bcol = QWidget()
    bc = QVBoxLayout(w._bcol)
    bc.setContentsMargins(20, 0, 20, 0)   # 和 ChatView 的列内边距对齐
    bc.setSpacing(8)
    bc.addWidget(w.att_bar)
    bc.addWidget(w._composer_box)
    bc.addWidget(build_bar(w))
    bh.addStretch(1)
    bh.addWidget(w._bcol)
    bh.addStretch(1)
    cv.addWidget(w._bottom)
    return center


def sync_bottom_col(w) -> None:
    """把输入区收到和正文一样宽，两处用同一个上限。"""
    if not hasattr(w, "_bcol"):
        return
    avail = max(360, w._bottom.width())
    want = min(avail, ChatView.MAX_COL)
    if w._bcol.width() != want:
        w._bcol.setFixedWidth(want)


def build_bar(w) -> QWidget:
    """输入框下面那一行。整条只有两个文字下拉和一个提示位，没有彩色开关。

    思考做成三态（开 / 关 / 自动）用**文字**，不用三种颜色：
    颜色在这套界面里只表示「状态」，拿颜色表示「模式」会和引擎灯撞车，
    最后谁都不知道那个黄点是"在准备"还是"选了自动"。

    模型不在这儿——它在顶栏，和灯挨着。原来这里既有一个模型下拉、
    又有一个「⚡ 本地服务」，看着像两件事，实际上是一件事的两层
    （先要有服务在跑，再要在这家名下选个名字），
    结果就长出了「我只是换个模型，怎么把引擎启动了」这种误会。
    """
    from PySide6.QtWidgets import QComboBox, QHBoxLayout

    bar = QWidget()
    bar.setObjectName("composerBar")
    h = QHBoxLayout(bar)
    h.setContentsMargins(2, 0, 2, 0)
    h.setSpacing(8)

    w.think_box = QComboBox()
    w.think_box.setObjectName("thinkBox")
    for key, label in THINK_ITEMS:
        w.think_box.addItem(label, key)
    w.think_box.setToolTip(
        "开：先推理再回答，慢一些但更稳，过程显示在回复上方\n"
        "关：直接答，最快\n"
        "自动：不发这个参数，交给模型自己判断")
    w.think_box.currentIndexChanged.connect(w._on_think_changed)
    h.addWidget(w.think_box)

    w.access_box = QComboBox()
    w.access_box.setObjectName("accessBox")
    for key, label in ACCESS_ITEMS:
        w.access_box.addItem(label, key)
    cur = w.cfg.get("access") or "standard"
    idx = max(0, w.access_box.findData(cur))
    w.access_box.setCurrentIndex(idx)
    w.access_box.setToolTip(
        "只读：只能看，不能改文件\n"
        "标准：能改文件（改前自动备份），跑命令要你确认\n"
        "完全：全部放行，跑命令也不再问你")
    w.access_box.currentIndexChanged.connect(w._on_access_changed)
    h.addWidget(w.access_box)

    # 角色（专家档）：这一场按哪套流程干活（core/personas.py）。
    # 排在能力胶囊左边——它答的是「谁在说话」，比「能开哪些工具」更靠前。
    # 长相一样但行为不同：这是单选菜单，不是按一下就切换的开关。
    persona_btn = w._make_persona_btn()
    h.addWidget(persona_btn)

    # 能力胶囊：人明说要哪套工具（core/abilities.py）。
    # 和上面两个下拉同一种药丸长相，点亮只换字和浅底。
    # 高度不写死——取旁边下拉的 sizeHint，DPI 缩放到 150% 也跟得上。
    w.ability_chips = {}
    for cap in abilities.items():
        b = QPushButton(cap["name"])
        b.setObjectName("abilityChip")
        b.setCheckable(True)
        b.setCursor(Qt.PointingHandCursor)
        b.setToolTip(cap["hint"] + "\n点一下按开，再点一下关掉；下一轮生效")
        b.clicked.connect(lambda on, k=cap["key"]: w._on_ability(k, on))
        h.addWidget(b)
        w.ability_chips[cap["key"]] = b
    ref_h = w.think_box.sizeHint().height()
    persona_btn.setFixedHeight(ref_h)
    for b in w.ability_chips.values():
        b.setFixedHeight(ref_h)

    h.addStretch(1)

    # 提示位不在这儿了（S7n-1 顺手）：这一行原本挤着两个下拉 + 角色 + 五颗胶囊，
    # 再加一句「MCP: 63 个外部工具已就绪」就把「思考·自」「角色…」全挤成截字。
    # 它答的本来也是「状态」，现在归到最底那行小字右边（见 build_ui 的 status_row），
    # 那儿一条空得能放下整句。
    w._sync_bar()        # 启动时 apply_config 跑在 bar 建出来之前，这里补一次
    w._sync_abilities()  # 记住的能力开关（会话里存着）按回来，别让按钮假装全关
    w._sync_persona()    # 角色同理：别让按钮显示的和实际下发的不一样
    return bar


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
