"""中栏怎么摆：对话流 + 待发附件条 + 输入框 + 底下一排下拉（S7n-2 从 layout.py 切出）。

为什么单独一份：这是「每分钟都在看」的那一栏——对话、输入、发送钮、思考档、权限档、
角色、能力胶囊。改间距、加一颗胶囊、调输入框随内容长高，都只在这份文件里转，
不必再从整窗骨架和右栏里翻。

约定同 `layout.py`：收一个 `w`（MainWindow 实例），一律写 `w.xxx = ...`。
"""
from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QComboBox, QHBoxLayout, QMenu, QPushButton, QToolButton, QVBoxLayout, QWidget,
)

from core import abilities
from ui.shell.controls import (
    ACCESS_ITEMS, MIN_CENTER_W, THINK_ITEMS,
    _ColBox, _Composer, _ComposerBox,
)
from ui.widgets.chat_view import ChatView


def build_center(w) -> QWidget:
    """中栏：对话流 + 待发附件条 + 输入框 + 底下那一条下拉行。"""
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
    bar = QWidget()
    bar.setObjectName("composerBar")
    h = QHBoxLayout(bar)
    h.setContentsMargins(2, 0, 2, 0)
    h.setSpacing(8)

    w.think_box = QComboBox()
    w.think_box.setObjectName("thinkBox")
    # 先按「只认开关」那套填个底，拿到真正模型能力之后由 _sync_bar 重建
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
    #
    # 只摆 bar_items()；长尾那几套收在右边「更多」菜单里（104 件工具 / 20 个组，
    # 全摆一排一定截字）。预留位（ready=False）也占一格，但画虚线、点不动。
    w.ability_chips = {}
    for cap in abilities.bar_items():
        b = QPushButton(cap["name"])
        b.setObjectName("abilityChip")
        b.setCheckable(True)
        b.setCursor(Qt.PointingHandCursor)
        b.setToolTip(cap["hint"] + "\n点一下按开，再点一下关掉；下一轮生效")
        b.clicked.connect(lambda on, k=cap["key"]: w._on_ability(k, on))
        if not abilities.ready(cap["key"]):
            b.setEnabled(False)
            b.setProperty("reserved", True)
            b.setToolTip(cap["hint"])
        h.addWidget(b)
        w.ability_chips[cap["key"]] = b

    # 「更多」：长尾能力的多选菜单。跟角色那颗（单选）长得像，但语义是开关，
    # 所以菜单项带勾、按钮文字跟着「开了几个」走（见 abilitybar._sync_abilities）。
    w.ability_more = {}
    w.more_btn = None
    more = abilities.more_items()
    if more:
        mb = QToolButton()
        mb.setObjectName("moreChip")
        mb.setCursor(Qt.PointingHandCursor)
        mb.setPopupMode(QToolButton.InstantPopup)
        mb.setToolButtonStyle(Qt.ToolButtonTextOnly)
        menu = QMenu(mb)
        for cap in more:
            a = menu.addAction(cap["name"])
            a.setCheckable(True)
            a.setToolTip(cap["hint"])
            a.triggered.connect(lambda on, k=cap["key"]: w._on_ability(k, on))
            w.ability_more[cap["key"]] = a
        mb.setMenu(menu)
        mb.setText("更多 ▾")
        w.more_btn = mb
        h.addWidget(mb)

    ref_h = w.think_box.sizeHint().height()
    persona_btn.setFixedHeight(ref_h)
    for b in w.ability_chips.values():
        b.setFixedHeight(ref_h)
    if w.more_btn is not None:
        w.more_btn.setFixedHeight(ref_h)

    h.addStretch(1)

    # 提示位不在这儿了（S7n-1 顺手）：这一行原本挤着两个下拉 + 角色 + 五颗胶囊，
    # 再加一句「MCP: 63 个外部工具已就绪」就把「思考·自」「角色…」全挤成截字。
    # 它答的本来也是「状态」，现在归到最底那行小字右边（见 layout.build_ui 的
    # status_row），那儿一条空得能放下整句。
    w._sync_bar()        # 启动时 apply_config 跑在 bar 建出来之前，这里补一次
    w._sync_abilities()  # 记住的能力开关（会话里存着）按回来，别让按钮假装全关
    w._sync_persona()    # 角色同理：别让按钮显示的和实际下发的不一样
    return bar
