"""工具设置：左边分类，右边卡墙，每张卡一个拨动开关。

为什么单独一页、而不是留在右侧那一栏：右侧五个面板共享一个竖列，
工具清单被压到几百像素，四十多个工具要滚半天才找得到。而开关是**低频操作**——
你偶尔调一次，不该常驻占位置。挪进设置，位置还给主界面。

为什么拨一下立即生效、不走「保存」：开关的心智就是「拨了就是拨了」。
攒着等保存，拨完看不出区别，还会和「取消」打架——拨了三下再点取消，
该不该回滚？不设这个歧义。

为什么中文名当主标题、英文名收进悬停提示：界面是给人看的。85 张卡每张都挂一行
`read_file write_file ...`，整页就像开发者的调试面板。英文名仍有两条出路：
搜索能搜到，悬停能看到——真出问题时照样能照着去日志里对。

为什么卡片排成两列、而不是一条一行：85 行一行一张，一屏两张卡，滚到第十屏就忘了
自己在找什么。两列之后一屏能站六七张，也才有"墙"的样子。
"""
from PySide6.QtCore import (QEvent, QPoint, QRectF, Qt, QTimer,
                            QVariantAnimation, Signal)
from PySide6.QtGui import QColor, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import (QFrame, QGridLayout, QHBoxLayout, QLabel, QLineEdit,
                               QListWidget, QListWidgetItem, QScrollArea, QSizePolicy,
                               QToolButton, QVBoxLayout, QWidget)

from core import tokens, toolnames, tools
from ui.theme.theme import colors
from ui.widgets import kit

MODE_LABEL = {"read": "只读", "write": "写文件", "exec": "执行命令"}
MODE_TIP = {
    "read": "只读：不会改动任何文件",
    "write": "写文件：会创建、覆盖或回退文件",
    "exec": "执行命令：能改系统状态，权限不够时会被拦",
}
# 卡高定死：一列里高矮不齐的卡片，扫起来像被谁咬过一口
CARD_H = 62
# 两列的门限：滚动区窄到这个数以下就退回一列。按滚动区**视口**量，
# 不按面板：面板还要减去左边 150 的分类栏，按面板量会永远差一截。
TWO_COL_W = 560


def _title(g: str) -> str:
    """分组标题只留中文：左边那栏 150px，`desktop  桌面   7/10` 放不下，
    末尾的账目会被截成 `7/1…`——账目截断比英文名少一行更糟。
    英文名不留着裸丢，改挂到组标题的悬停提示里（日志里对得上就行）。
    """
    full = toolnames.group(g)
    if g.startswith("mcp:"):
        return full
    return full.split("  ", 1)[1] if "  " in full else full


class Toggle(QWidget):
    """拨动开关：38×22 药丸，圆点带动画。

    比 13×13 的勾选框好在两点：一眼看出「开还是关」（勾选框空着和灰着很难分），
    以及整块可点，不用精准戳那个小方块。
    """

    toggled = Signal(bool)

    W, H, PAD = 38, 22, 3

    def __init__(self, on: bool = False, danger: bool = False, parent=None):
        super().__init__(parent)
        self._on = bool(on)
        self._danger = danger
        self._k = 1.0 if on else 0.0
        self._c = colors()
        self._anim = QVariantAnimation(self)
        self._anim.setDuration(120)
        self._anim.valueChanged.connect(self._tick)
        self.setFixedSize(self.W, self.H)
        self.setCursor(Qt.PointingHandCursor)
        self.setAttribute(Qt.WA_Hover)
        self._hint = ""

    # ---- 外部 ----
    def set_hint(self, text: str) -> None:
        self._hint = text or ""
        self.setToolTip(self._hint)

    def is_on(self) -> bool:
        return self._on

    def set_on(self, on: bool, animate: bool = False) -> None:
        on = bool(on)
        if on == self._on:
            return
        self._on = on
        target = 1.0 if on else 0.0
        if animate:
            self._anim.stop()
            self._anim.setStartValue(self._k)
            self._anim.setEndValue(target)
            self._anim.start()
        else:
            self._k = target
            self.update()

    def _tick(self, v) -> None:
        self._k = float(v)
        self.update()

    # ---- 交互 ----
    def mousePressEvent(self, ev):
        if ev.button() == Qt.LeftButton and self.isEnabled():
            self.set_on(not self._on, animate=True)
            self.toggled.emit(self._on)
            ev.accept()
            return
        super().mousePressEvent(ev)

    # ---- 绘制 ----
    def paintEvent(self, _ev):
        c = self._c
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)

        r = QRectF(1, 1, self.W - 2, self.H - 2)
        rad = r.height() / 2
        path = QPainterPath()
        path.addRoundedRect(r, rad, rad)

        if not self.isEnabled():
            p.setPen(QPen(QColor(c["border"]), 1.4))
            p.setBrush(Qt.NoBrush)
            p.drawPath(path)
        elif self._on:
            fill = QColor(c["warn"] if self._danger else c["accent"])
            p.setPen(Qt.NoPen)
            p.fillPath(path, fill)
        else:
            p.setPen(QPen(QColor(c["dot_idle"]), 1.4))
            p.setBrush(Qt.NoBrush)
            p.drawPath(path)

        d = r.height() - 2 * self.PAD
        x = r.left() + self.PAD + self._k * (r.width() - d - 2 * self.PAD)
        y = r.top() + self.PAD
        if not self.isEnabled():
            knob = QColor(c["border"])
        elif self._on:
            knob = QColor(c["on_accent"])
        else:
            knob = QColor(c["muted"])
        p.setPen(Qt.NoPen)
        p.setBrush(knob)
        p.drawEllipse(QRectF(x, y, d, d))
        p.end()


class Elided(QLabel):
    """单行说明：宽度不够就自己截，末尾补省略号，全文留在悬停提示里。

    直接用 QLabel 会怎样：要么不换行被切掉半个字（看不出还有话），
    要么自动换行把卡片撑成三行高（85 张卡全歪）。都不行。
    """

    def __init__(self, text: str = "", parent=None):
        super().__init__(parent)
        self._full = text
        self.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)
        self.setText(text)

    def full(self) -> str:
        return self._full

    def set_full(self, text: str) -> None:
        if text == self._full:
            return
        self._full = text
        self._elide()

    def resizeEvent(self, ev):
        super().resizeEvent(ev)
        self._elide()

    def _elide(self) -> None:
        fm = self.fontMetrics()
        w = max(0, self.width() - 2)
        one = fm.elidedText(self._full, Qt.ElideRight, w)
        if one != self.text():
            self.setText(one)


class ToolCard(QFrame):
    """一个工具：中文名 + 风险胶囊 + 一句人话，右边开关，左边一条风险色。

    左边那道 3px 的色条是这一刀的主意：85 张卡里，「会不会动我的文件」
    比「它叫什么」更要紧。只读灰、写文件蓝、执行琥珀——扫一列就分得出来。
    """

    def __init__(self, name: str, tool, on: bool, why: str, on_toggle, parent=None):
        super().__init__(parent)
        self.setObjectName("toolCard")
        self.setFixedHeight(CARD_H)
        self.name = name
        self._on_toggle = on_toggle

        zh = toolnames.zh(name, tool.description or "") or name
        desc = (tool.description or "").strip()
        mode = tool.mode or ""

        lay = QHBoxLayout(self)
        lay.setContentsMargins(12, 12, 12, 12)   # 与设置里另外三页同一个页边
        lay.setSpacing(8)

        # 风险色条：只读灰、写蓝、执行琥珀。独立一条，不用卡片边框——
        # 圆角一开，border-left 的端头会在角上鼓出一颗圆点。
        self.bar = QFrame()
        self.bar.setObjectName("riskBar")
        self.bar.setFixedWidth(3)
        self.bar.setProperty("mode", mode if mode in MODE_LABEL else "read")
        lay.addWidget(self.bar)

        left = QVBoxLayout()
        left.setContentsMargins(0, 0, 0, 0)
        left.setSpacing(2)

        top = QHBoxLayout()
        top.setContentsMargins(0, 0, 0, 0)
        top.setSpacing(6)

        self.lbl_zh = QLabel(zh)
        self.lbl_zh.setObjectName("cardZh")
        top.addWidget(self.lbl_zh)

        # 中文名和模式标签撞词时不重复：write_file 的短名就是「写文件」，
        # 后面再跟一个「写文件」标签，看起来像界面出错了
        if mode in MODE_LABEL and MODE_LABEL[mode] != zh:
            tag = QLabel(MODE_LABEL[mode])
            tag.setObjectName(f"tag_{mode}")
            tag.setToolTip(MODE_TIP.get(mode, ""))
            top.addWidget(tag)

        top.addStretch(1)
        left.addLayout(top)

        # 第二行交替：正常显示一句话，被权限挡住时显示原因（红）
        self.lbl_desc = Elided(_short(desc) if not why else f"用不了：{why}")
        self.lbl_desc.setObjectName("cardWhy" if why else "cardDesc")
        left.addWidget(self.lbl_desc)

        lay.addLayout(left, 1)

        # 只有「执行命令」用琥珀开关：它真能改系统状态。写文件也是常事（存个笔记、
        # 存个产物），一屏几十颗琥珀药丸就把这套颜色的分量提前用光了。
        self.toggle = Toggle(on=on, danger=(mode == "exec"))
        self.toggle.set_on(on)
        self.toggle.setEnabled(not why)
        lay.addWidget(self.toggle, 0, Qt.AlignVCenter)

        tip = [f"{zh}（{name}）"]
        if mode in MODE_LABEL:
            tip.append(MODE_TIP.get(mode, ""))
        if desc:
            tip.append(desc)
        if why:
            tip.append(f"用不了：{why}")
        self.setToolTip("\n".join(tip))
        self.toggle.setToolTip(why or "开 / 关")

        self.toggle.toggled.connect(lambda v: self._on_toggle and self._on_toggle(name, v))
        self.set_on_state(on, why)

    def risk(self) -> str:
        """这张卡的风险档：read / write / exec（测试与图例共用同一套词）。"""
        return str(self.bar.property("mode") or "")

    def set_on_state(self, on: bool, why: str = "") -> None:
        """关掉后整张卡变淡——不然一屏四十张卡，看不出哪些是停的。"""
        self.setProperty("off", not on and not why)
        self.style().unpolish(self)
        self.style().polish(self)


def _short(text: str, limit: int = 78) -> str:
    """一句话说完。卡片上放整段描述会挤成三行，反而看不清。

    顺手去掉 `**`：工具描述是给模型读的 Markdown，卡片是纯文本 label，
    不去掉就会把星号原样露出来（`**图上任意一点的坐标**`）。
    """
    one = " ".join(text.replace("**", "").replace("`", "").split())
    return one if len(one) <= limit else one[: limit - 1].rstrip() + "…"


class FilterChip(QToolButton):
    """一枚筛选胶囊：既是筛选器，也是这一页的图例。

    用户那份点评里要「开关图例」——说明三种风险色各是什么意思。
    做成一排能点的胶囊，图例和筛选就合成一件事：点「执行命令」，
    剩下的卡片就只剩会动系统的那批。
    """

    def __init__(self, key: str, text: str, parent=None):
        super().__init__(parent)
        self.key = key
        self.setObjectName("filterChip")
        self.setText(text)
        self.setCheckable(True)
        self.setCursor(Qt.PointingHandCursor)
        self.setAutoExclusive(False)

    def set_count(self, n: int) -> None:
        base = self.property("label") or self.text().split("  ")[0]
        self.setProperty("label", base)
        self.setText(f"{base}  {n}")


class ToolSettingsPanel(QWidget):
    """设置里的「工具」页。

    左：分类竖排，带 `8/8` 账目，一眼看出哪组有关有漏。
    右：当前筛选下的工具卡墙（两列）。
    顶：搜索 + 七枚筛选胶囊 + 全开/全关 + 总账。
    """

    def __init__(self, on_toggle=None, on_bulk=None, provider_label="", parent=None,
                 on_builtin=None):
        super().__init__(parent)
        self._on_toggle = on_toggle
        self._on_bulk = on_bulk
        self._on_builtin = on_builtin
        self.provider_label = provider_label or ""
        self._cards: dict = {}
        self._heads: dict = {}
        self._sections: list = []
        self._groups: list = []
        self._cur = ""
        self._mode = "all"          # 当前筛选键
        self._cols = 0              # 当前卡墙列数，0 = 还没排过
        self._pending = ""          # 等布局落地后要滚到哪一组

        v = QVBoxLayout(self)
        v.setContentsMargins(0, 0, 0, 0)
        v.setSpacing(tokens.SPACE["md"])

        # ---- 第一行：搜索 / 全开全关 / 内置服务 ----
        bar = QHBoxLayout()
        bar.setContentsMargins(0, 0, 0, 0)
        bar.setSpacing(tokens.SPACE["sm"])

        self.search = QLineEdit()
        self.search.setPlaceholderText("搜工具：名字、英文名、干什么都行")
        self.search.setClearButtonEnabled(True)
        self.search.textChanged.connect(self._filter)
        bar.addWidget(self.search, 1)

        self.btn_all_on = kit.button("全开", "ghost")
        self.btn_all_on.setToolTip("把所有工具都打开")
        self.btn_all_on.clicked.connect(lambda: self._bulk(True))
        bar.addWidget(self.btn_all_on)

        self.btn_all_off = kit.button("全关", "ghost")
        self.btn_all_off.setToolTip("全部关掉，用到哪个再开——本地小模型工具少反而选得准")
        self.btn_all_off.clicked.connect(lambda: self._bulk(False))
        bar.addWidget(self.btn_all_off)

        # 内置能力（browser / disk / beer / freedl 那几台）的入口放这儿：
        # 它们不是第三方插件，跟「我装的」分在两页；停用/权限/重置都在那个小窗里管。
        if self._on_builtin is not None:
            self.btn_builtin = kit.button("内置服务", "ghost")
            self.btn_builtin.setToolTip(
                "随壳发行的那几台工具进程：能停用、配权限、重置为出厂，"
                "但不能卸——它们是壳的一部分，不是插件")
            self.btn_builtin.clicked.connect(self._on_builtin)
            bar.addWidget(self.btn_builtin)
        v.addLayout(bar)

        # ---- 第二行：七枚胶囊 + 总账 ----
        chips = QHBoxLayout()
        chips.setContentsMargins(0, 0, 0, 0)
        chips.setSpacing(6)
        self.chips: dict = {}
        for key, text in (("all", "全部"), ("on", "已开"), ("off", "已关"),
                          ("read", "只读"), ("write", "写文件"), ("exec", "执行命令"),
                          ("mcp", "MCP")):
            chip = FilterChip(key, text)
            chip.clicked.connect(lambda _c=False, k=key: self._pick_mode(k))
            self.chips[key] = chip
            chips.addWidget(chip)
        self.chips["all"].setChecked(True)
        chips.addStretch(1)

        self.summary = QLabel("")
        self.summary.setObjectName("toolsSummary")
        chips.addWidget(self.summary)
        v.addLayout(chips)

        self.hint = QLabel(self._hint_text())
        self.hint.setObjectName("muted")
        self.hint.setWordWrap(True)
        v.addWidget(self.hint)

        # ---- 主体：左分类 + 右卡墙 ----
        body = QHBoxLayout()
        body.setContentsMargins(0, 0, 0, 0)
        body.setSpacing(tokens.SPACE["md"])

        self.nav = QListWidget()
        self.nav.setObjectName("groupNav")
        self.nav.setFixedWidth(150)
        self.nav.setFrameShape(QFrame.NoFrame)
        # 竖排列表不需要横滚；不关会挂一条空白槽在底下，像多出个控件
        self.nav.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.nav.currentRowChanged.connect(self._pick_group)
        body.addWidget(self.nav)

        self.scroll = QScrollArea()
        self.scroll.setObjectName("settingsScroll")
        self.scroll.setWidgetResizable(True)
        self.scroll.setFrameShape(QFrame.NoFrame)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.holder = QWidget()
        self.holder.setObjectName("cardHolder")
        self.flow = QVBoxLayout(self.holder)
        self.flow.setContentsMargins(0, 0, 8, 10)
        self.flow.setSpacing(tokens.SPACE["lg"])
        self.scroll.setWidget(self.holder)
        body.addWidget(self.scroll, 1)
        # 视口宽度要等布局算完才准，而那一刻面板自己的 resizeEvent 早就过去了。
        # 不听视口的 resize，抓出来的永远是「该两列却排成一列」。
        self.scroll.viewport().installEventFilter(self)
        self.scroll.verticalScrollBar().rangeChanged.connect(self._on_range)

        v.addLayout(body, 1)

        self.reload()

    # ---------- 数据 ----------

    def _hint_text(self) -> str:
        who = f"「{self.provider_label}」" if self.provider_label else "当前"
        return (f"正在设置{who}这一档的工具。拨一下立刻生效，不用点保存；"
                f"各服务商各存一套，换模型自动换成那一档，关掉的工具不占上下文。")

    def reload(self) -> None:
        groups = tools.groups()
        order = sorted(groups, key=lambda g: (g.startswith("mcp:"), g))
        self._groups = order

        self.nav.blockSignals(True)
        self.nav.clear()
        for g in order:
            item = QListWidgetItem("")
            item.setData(Qt.UserRole, g)
            self.nav.addItem(item)
        self.nav.blockSignals(False)

        self._build_all(order, groups)
        self._paint_nav()
        self._refresh_counts()

        # 默认停在「文件」组：那是日常调得最多的一组。
        # 落在 ask（只有 ask_user 一个）会显得这页是空的。
        home = "fs" if "fs" in order else (order[0] if order else "")
        keep = self._cur if self._cur in order else home
        self._cur = keep
        self._jump(keep)

    def _paint_nav(self) -> None:
        """组名 + `8/8` 账目。关着的组一进列表就看得出。"""
        groups = tools.groups()
        for i in range(self.nav.count()):
            item = self.nav.item(i)
            g = item.data(Qt.UserRole)
            names = groups.get(g) or []
            on = sum(1 for n in names
                     if n not in tools.DISABLED
                     and not (tools.REGISTRY[n].blocked_reason()
                              if n in tools.REGISTRY else None))
            title = _title(g)
            item.setText(f"{title}   {on}/{len(names)}")
            item.setToolTip(toolnames.group(g))

    # ---------- 卡片 ----------

    @staticmethod
    def _state(t):
        """返回 (开关该在的位置, 真正的权限说明)。

        blocked_reason() 是给模型看的：它把「你自己把它关了」也当成一条理由
        （`工具 xxx 已在配置里禁用`）。这页不能照单全收——照那样判，
        关掉一个工具之后它的开关就变灰，再也打不开了。
        所以先问 DISABLED（那是开关自己的事），剩下拿到的才是真权限问题。
        """
        if t.name in tools.DISABLED:
            return False, ""
        why = t.blocked_reason() or ""
        return (not why), why

    def _build_all(self, order, groups) -> None:
        """一次把 85 张卡全建出来，每组一块「标题 + 两列网格」。

        为什么不按分类现建现删：那样搜索就得跨组重建，切回来会丢滚动位置，
        而且「搜到一个不在当前组的东西」只能把你硬拽走。全建好之后，
        分类只是滚动锚点，搜索只是显隐——两件事互不干扰。
        """
        while self.flow.count():
            it = self.flow.takeAt(0)
            w = it.widget()
            if w is not None:
                w.setParent(None)
                w.deleteLater()
        self._cards = {}
        self._heads = {}
        self._sections = []
        self._vis = {}

        for g in order:
            sec = QWidget()
            sec.setObjectName("cardSection")
            sv = QVBoxLayout(sec)
            sv.setContentsMargins(0, 0, 0, 0)
            sv.setSpacing(tokens.SPACE["sm"])

            head = QWidget()
            head.setObjectName("groupHeadRow")
            hv = QHBoxLayout(head)
            hv.setContentsMargins(2, 0, 2, 0)
            hv.setSpacing(tokens.SPACE["sm"])
            title = QLabel(_title(g))
            title.setObjectName("groupTitle")
            title.setToolTip(toolnames.group(g))
            hv.addWidget(title)
            hv.addStretch(1)
            tally = QLabel("")
            tally.setObjectName("groupTally")
            hv.addWidget(tally)
            sv.addWidget(head)

            grid = QGridLayout()
            grid.setContentsMargins(0, 0, 0, 0)
            grid.setHorizontalSpacing(tokens.SPACE["sm"])
            grid.setVerticalSpacing(tokens.SPACE["sm"])
            sv.addLayout(grid)

            self.flow.addWidget(sec)
            self._heads[g] = head
            self._sections.append({"group": g, "head": head, "tally": tally,
                                   "grid": grid, "cards": []})

            # 排序：真用不了的垫底，其余按中文名。
            # 注意不能用 blocked_reason() 判断——它对「已禁用」也返回非空，
            # 那样每关一个工具，它就跑到组末尾去了；关掉该留在原位变暗。
            for n in sorted(groups.get(g) or [],
                            key=lambda n: (bool(self._state(tools.REGISTRY[n])[1]),
                                           toolnames.zh(n) or n)):
                t = tools.REGISTRY[n]
                on, why = self._state(t)
                card = ToolCard(n, t, on, why, self._toggle)
                self._cards[n] = card
                self._vis[n] = True
                self._sections[-1]["cards"].append(card)

        self._cols = 0
        self._layout_cards(self._want_cols())

    def _want_cols(self) -> int:
        """宽度够就两列。按滚动区视口量（面板还要减去分类栏，按面板量会永远差一截）。"""
        w = self.scroll.viewport().width()
        if w <= 0:
            w = self.width() - 190
        return 2 if w >= TWO_COL_W else 1

    def _layout_cards(self, cols: int) -> None:
        """按列数把卡片铺进各组自己的网格。

        每组的网格独立，但都 `setColumnStretch(0/1, 1)` 且卡片横向 Expanding，
        所以两列的宽度在各组之间是一致的——滚动时不会一会儿宽一会儿窄。
        """
        cols = max(1, int(cols))
        changed = cols != self._cols
        self._cols = cols
        self._arrange()
        if not changed:
            return
        # 列数一变，整页的高度就变了：不重新对齐，滚动条会停在「某个组的中间」，
        # 看起来像这一页自己滚到了莫名其妙的地方（抓图时踩到过）。
        head = self._heads.get(self._cur)
        if head is not None:
            self._pending = self._cur
            QTimer.singleShot(0, lambda h=head: self._snap_top(h))

    def _arrange(self) -> None:
        """只把**看得见**的卡片排进网格。

        按全部卡片的下标排会留下窟窿：筛「执行命令」时，一组里前七张被藏起来，
        第八张仍按 8//2 落在第四排——屏幕上就是一块空白加一张飘在右边的卡。
        所以先全摘下来，再按可见顺序重排；摘下来的牌子还留着，下次显出来会自动归位。
        """
        cols = max(1, self._cols)
        for rec in self._sections:
            grid = rec["grid"]
            for card in rec["cards"]:
                grid.removeWidget(card)
            # 用自己记的一份「该不该显示」，不读 isHidden()：Qt 里「从没显示过」
            # 也算 hidden，首帧 read 到的全是 hidden，一张都排不进去（整页空白）。
            shown = [c for c in rec["cards"] if self._vis.get(c.name, True)]
            for i, card in enumerate(shown):
                grid.addWidget(card, i // cols, i % cols)
            grid.setColumnStretch(0, 1)
            grid.setColumnStretch(1, 1 if cols > 1 else 0)

    def resizeEvent(self, ev):
        super().resizeEvent(ev)
        self._layout_cards(self._want_cols())

    def eventFilter(self, obj, ev):
        if obj is self.scroll.viewport() and ev.type() == QEvent.Resize:
            self._layout_cards(self._want_cols())
        return super().eventFilter(obj, ev)

    def _jump(self, gname: str) -> None:
        """滚到某组的标题，并把左边列表选中同步过去（不再重建卡片）。"""
        head = self._heads.get(gname)
        if head is not None:
            # 记下「还没落地的对齐」：布局没算完时滚动条范围是 0，怎么算都算不出位置。
            # 等范围一出来（rangeChanged）立刻补一次，比按毫秒猜好几次稳得多。
            self._pending = gname
            self.scroll.ensureWidgetVisible(head, 0, 0)
            for delay in (0, 60):
                QTimer.singleShot(delay, lambda h=head: self._snap_top(h))
        for i in range(self.nav.count()):
            if self.nav.item(i).data(Qt.UserRole) == gname:
                self.nav.blockSignals(True)
                self.nav.setCurrentRow(i)
                self.nav.blockSignals(False)
                break

    def _on_range(self, _lo: int, hi: int) -> None:
        if self._pending and hi > 0:
            self._snap_top(self._heads.get(self._pending))

    def _snap_top(self, head) -> None:
        """把某组标题对齐到滚动区顶部（不是「让它可见」——那个会留半截上一组）。"""
        if head is None:
            return
        bar = self.scroll.verticalScrollBar()
        if bar.maximum() <= 0 or not head.isVisible():
            return
        # 标题现在住在「组块」里，own.y() 是相对组块的；必须换算到 holder
        y = head.mapTo(self.holder, QPoint(0, 0)).y()
        bar.setValue(max(0, y - 4))
        self._pending = ""

    def showEvent(self, ev):
        """第一次显示时补滚一次。

        构造期 reload 里那次 _jump 是空转的：窗口还没显示，滚动区没有真实尺寸，
        ensureWidgetVisible 算不出位置。结果就是左边亮着「文件」、右边停在最顶上。
        """
        super().showEvent(ev)
        if self._cur:
            self._jump(self._cur)

    # ---------- 交互 ----------

    def _pick_group(self, row: int) -> None:
        if row < 0:
            return
        g = self.nav.item(row).data(Qt.UserRole)
        self._cur = g
        self.search.clear()          # 手动选组＝从这组从头看，别让旧搜索词挡着
        self._jump(g)

    def _pick_mode(self, key: str) -> None:
        """点胶囊＝换筛选。再点一下当前那枚不取消——「全部」永远是安全的退路。"""
        self._mode = key
        for k, chip in self.chips.items():
            chip.setChecked(k == key)
        self._filter()

    def _passes(self, name: str) -> bool:
        t = tools.REGISTRY.get(name)
        if t is None:
            return False
        m = self._mode
        if m == "all":
            return True
        if m == "on":
            return self._state(t)[0]
        if m == "off":
            return not self._state(t)[0]
        if m in ("read", "write", "exec"):
            return (t.mode or "") == m
        if m == "mcp":
            return (t.group or "").startswith("mcp:")
        return True

    def _filter(self, text: str = "") -> None:
        """搜索与胶囊一起做显隐，不切组：命中的卡片和它所属的组留下，其余藏起来。"""
        q = (text or "").strip().lower()
        hit_groups = set()
        for name, card in self._cards.items():
            ok = self._passes(name)
            if ok and q:
                t = tools.REGISTRY[name]
                hay = " ".join([name, toolnames.zh(name) or "",
                                t.description or ""]).lower()
                ok = q in hay
            card.setVisible(ok)
            self._vis[name] = ok
            if ok:
                hit_groups.add(tools.REGISTRY[name].group)
        for g, head in self._heads.items():
            head.setVisible(g in hit_groups)
        # 显隐变了，排布也要跟着重算：不重排，藏掉的那几张会在网格里留窟窿
        self._arrange()
        if hit_groups:
            self.scroll.verticalScrollBar().setValue(0)

    def _toggle(self, name: str, on: bool) -> None:
        if self._on_toggle:
            self._on_toggle(name, on)
        self._refresh_counts()

    def _bulk(self, on: bool) -> None:
        if not self._on_bulk:
            return
        all_names = set(tools.REGISTRY)
        disabled = set() if on else set(all_names)
        self._on_bulk(disabled)
        self.reload()

    def _refresh_counts(self) -> None:
        total = len(tools.REGISTRY)
        on_n = sum(1 for t in tools.REGISTRY.values() if self._state(t)[0])
        self.summary.setText(f"{total} 个 · 开 {on_n}")
        self._paint_nav()
        # 胶囊上的数字跟着变：筛「已关」的时候，那枚胶囊本来就该显示现在的关闭数
        counts = {
            "all": total,
            "on": on_n,
            "off": total - on_n,
            "read": sum(1 for t in tools.REGISTRY.values() if (t.mode or "") == "read"),
            "write": sum(1 for t in tools.REGISTRY.values() if (t.mode or "") == "write"),
            "exec": sum(1 for t in tools.REGISTRY.values() if (t.mode or "") == "exec"),
            "mcp": sum(1 for t in tools.REGISTRY.values()
                       if (t.group or "").startswith("mcp:")),
        }
        for k, chip in getattr(self, "chips", {}).items():
            chip.set_count(counts.get(k, 0))
        # 组标题右边的账目：`开 14/14`，关到零的组一眼看得出来
        for rec in self._sections:
            names = tools.groups().get(rec["group"]) or []
            on_g = sum(1 for n in names if n in tools.REGISTRY
                       and self._state(tools.REGISTRY[n])[0])
            rec["tally"].setText(f"开 {on_g}/{len(names)}")
            rec["tally"].setProperty("done", on_g == len(names))
        for name, card in self._cards.items():
            t = tools.REGISTRY.get(name)
            if t is None:
                continue
            on, why = self._state(t)
            # 开关本身也要拉回一致：别处（全关/configure/reload）改了停用集合，
            # 只改卡片背景不改开关，就会出现「卡片是暗的、开关还亮着」
            card.toggle.set_on(on)
            card.set_on_state(on, why)
