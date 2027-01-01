"""新界面的拼装件：卡片、表单行、开关、数字框、空态、按钮、胶囊、统计卡。

**为什么单开一个文件。** 这些不是业务控件，是「页面怎么拼」的公共长相。
设置页、能力页、引擎页、自治弹窗全都要用同一套；以前每页各写一段 QSS、
各调一次边距，同一件事长出三种样子——用户的原话是「外壳像 QLineEdit 拖出来的表单」。

**三条硬约束（写在这里，免得后面忘了）：**

1. **尺寸只用 token**（`tokens.SPACE/RADIUS/TYPE`），不许在本文件里出现四六八十这种数；
2. **颜色只用 token**（`theme.colors()`），`tests/test_tokens.py` 会扫本文件，
   出现十六进制字面量直接红；
3. **动效一律过 `motion.MOTION`**：总开关关掉时 `ms()` 返回 0，控件必须
   **直接到终态**，而不是播一个 0ms 动画再靠回调兜（那样关掉开关它还是会闪一下）。

控件一律按「objectName + 动态属性」选样式，**不许对单个控件 `setStyleSheet`**——
那会把它从全局样式体系里切出去，之后改主题它不跟。
"""
from __future__ import annotations

import time

from PySide6.QtCore import (QEasingCurve, QPointF, QRectF, QSize, Qt, QTimer,
                            QVariantAnimation, Signal)
from PySide6.QtGui import QColor, QPainter, QPolygonF
from PySide6.QtWidgets import (QAbstractButton, QComboBox, QDoubleSpinBox, QFrame,
                               QGridLayout, QHBoxLayout, QLabel, QLineEdit,
                               QPlainTextEdit, QPushButton, QSizePolicy, QSpinBox,
                               QTextEdit, QToolButton, QVBoxLayout, QWidget)

from core import tokens
from ui.theme import motion, theme

# 表单行左标签的固定宽度：够放「上下文长度」「最多重试次数」这种六七个字
LABEL_W = 132
# 标准行高：开关、数字框、按钮站在同一行时对齐用
ROW_H = 32
# 输入类控件要吃掉行内剩余宽度；开关、按钮、勾选框按自己大小站着。
# 数字框单独一类：它该窄——「600 秒」铺满 640px 看着像没填完的输入框。
WIDE_TYPES = (QLineEdit, QComboBox, QPlainTextEdit, QTextEdit)
NUM_TYPES = (QSpinBox, QDoubleSpinBox)
FIELD_TYPES = WIDE_TYPES + NUM_TYPES
# 数字框的宽度：够放「262144 tokens」这种最长的一档
NUM_W = 168


def _c() -> dict:
    return theme.colors()


def _label(text: str = "", parent=None) -> QLabel:
    """建一个 QLabel：**父对象当场给，字当场填**。

    为什么不写 `QLabel(text, parent)`：这台 PySide6 里它有两个重载，带 text 的那个
    要求 text 必须是 str；而有些调用方（如 `EngineCard` 的 `super().__init__(parent)`）
    会把 parent 挤进 title 位置传进来 None，直接 TypeError。

    更要紧的是顺序：以前写法是 `QLabel(title)` 先建（此时没爹 = 是个顶层窗口）、
    下一句 `setVisible(True)`、再 next 一句 `addWidget` 才认亲——中间那一两帧，
    Qt 真把这个 label 当窗口显示出来，标题栏只能回退到进程名（pythonw.exe）。
    用户看到的就是「点设置时闪出一个写着 pythonw 的小窗」。2027-01-02
    """
    lab = QLabel(parent)
    if isinstance(text, str):
        lab.setText(text)
    return lab


# ---------------------------------------------------------------- 卡片

class Card(QFrame):
    """一段内容的外框：底色比面板浅一档、圆角 12、内距 16。

    `head` 是标题行（`title` 已在里面），`body` 是内容区。要往标题行右边塞
    「全部 >」这种链接，直接 `card.head.addStretch(1)` 再 `addWidget`。
    """

    def __init__(self, title: str = "", note: str = "", parent=None):
        super().__init__(parent)
        self.setObjectName("kitCard")
        v = QVBoxLayout(self)
        v.setContentsMargins(tokens.SPACE["lg"], tokens.SPACE["md"],
                             tokens.SPACE["lg"], tokens.SPACE["md"])
        v.setSpacing(tokens.SPACE["md"])

        self.head = QHBoxLayout()
        self.head.setSpacing(tokens.SPACE["sm"])
        # 父对象必须在**建的时候**给：先 setVisible(True) 再 addWidget 的话，
        # 那一瞬间 QLabel 还没有爹 —— Qt 把它当顶层窗口真显示出来，标题栏只能
        # 回退到进程名（pythonw），用户看到的就是「点设置闪出一个小窗」。2027-01-02
        self.title = _label(title, self)
        self.title.setObjectName("kitCardTitle")
        self.title.setVisible(bool(self.title.text()))
        self.head.addWidget(self.title)
        self.head.addStretch(1)
        v.addLayout(self.head)

        self.note = _label(note, self)
        self.note.setObjectName("kitCardNote")
        self.note.setWordWrap(True)
        self.note.setVisible(bool(self.note.text()))
        v.addWidget(self.note)

        self.body = QVBoxLayout()
        self.body.setSpacing(tokens.SPACE["md"])
        v.addLayout(self.body)

    def add(self, w: QWidget) -> QWidget:
        self.body.addWidget(w)
        return w

    def add_row(self, label: str, w: QWidget = None, hint: str = "") -> "FormRow":
        row = FormRow(label, w, hint=hint)
        self.body.addWidget(row)
        return row

    def add_divider(self) -> "Divider":
        d = Divider()
        self.body.addWidget(d)
        return d

    def add_hint(self, w: QWidget, indent: bool = True) -> QWidget:
        """一排说明（已有的灰字 QLabel）缩进到控件那一列。

        以前这些说明是 `form.addRow("", label)`——从标签列起，跟控件左边缘错开 132px，
        一页里十几行全歪着。说明该跟着控件走。
        """
        box = QWidget()
        box.setObjectName("kitPlain")
        h = QHBoxLayout(box)
        h.setContentsMargins(0, 0, 0, 0)
        h.setSpacing(0)
        if indent:
            h.addSpacing(LABEL_W + tokens.SPACE["md"])
        h.addWidget(w, 1)
        self.body.addWidget(box)
        return box


class Divider(QFrame):
    """一条 1px 的横线。用它而不是给上下元素加 border——间距归布局管。"""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("kitDivider")
        self.setFixedHeight(1)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)


class Progress(QWidget):
    """3px 细进度条：只画「走到哪儿了」，不写数字。

    **为什么不带数字。** 数字旁边那行话已经说了「第 2 步 / 共 3 步」，
    条子上再写一遍「67%」就是同一件事说两次。条子的活儿是让人**扫一眼**看出
    还剩多少，不是提供精确读数。

    自己画而不是拼两个 QFrame：百分比落在半像素上时，用布局切出来的两截
    会差一个像素、边角还发毛。
    """

    def __init__(self, value: float = 0.0, parent=None):
        super().__init__(parent)
        self.setObjectName("kitProgress")
        self.setFixedHeight(3)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self._v = 0.0
        self.set_value(value)

    def value(self) -> float:
        return self._v

    def set_value(self, v: float) -> None:
        v = max(0.0, min(1.0, float(v or 0.0)))
        if abs(v - self._v) > 1e-4:
            self._v = v
            self.update()

    def paintEvent(self, event) -> None:
        from PySide6.QtGui import QColor, QPainter

        c = _c()
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing, True)
        p.setPen(Qt.NoPen)
        r = self.rect()
        p.setBrush(QColor(c["border"]))
        p.drawRoundedRect(r, 1.5, 1.5)
        if self._v > 0:
            fill = r.adjusted(0, 0, -int(r.width() * (1 - self._v)), 0)
            p.setBrush(QColor(c["accent"]))
            p.drawRoundedRect(fill, 1.5, 1.5)
        p.end()


class Band(QWidget):
    """一行横排的透明容器（放按钮、胶囊、开关）。

    **为什么要有它。** 全局 QSS 里有 `QWidget {{ background: bg }}`，
    于是往卡片里塞一个裸 `QWidget`，它会把页面底色刷在卡片中间——
    看上去像卡片被横着切了一刀（第一版自检图就是这样）。
    裸控件没有名字，QSS 也就没法单独放过它；给它一个名字 `kitBand` 最省事。
    """

    def __init__(self, parent=None, spacing: int = None):
        super().__init__(parent)
        self.setObjectName("kitBand")
        h = QHBoxLayout(self)
        h.setContentsMargins(0, 0, 0, 0)
        h.setSpacing(tokens.SPACE["sm"] if spacing is None else spacing)
        self.row = h

    def add(self, w: QWidget, stretch: int = 0) -> QWidget:
        self.row.addWidget(w, stretch)
        return w

    def stretch(self) -> None:
        self.row.addStretch(1)


# ---------------------------------------------------------------- 表单行

class FormRow(QWidget):
    """左标签 + 右控件，标签定宽 132，说明行缩进对齐控件。

    为什么标签定宽而不是用 QFormLayout：QFormLayout 的标签列宽度随文字变，
    两行并排时控件左边缘就参差——用户第一眼看到的就是那排参差。
    """

    def __init__(self, label: str, widget: QWidget = None, hint: str = "",
                 parent=None):
        super().__init__(parent)
        g = QGridLayout(self)
        g.setContentsMargins(0, 0, 0, 0)
        g.setHorizontalSpacing(tokens.SPACE["md"])
        g.setVerticalSpacing(tokens.SPACE["xs"])

        self.label = QLabel(label)
        self.label.setObjectName("kitRowLabel")
        self.label.setFixedWidth(LABEL_W)
        self.label.setAlignment(Qt.AlignLeft | Qt.AlignTop)
        self.label.setWordWrap(True)
        g.addWidget(self.label, 0, 0)

        self.holder = QWidget()
        self.holder.setObjectName("kitRowHolder")
        h = QHBoxLayout(self.holder)
        h.setContentsMargins(0, 0, 0, 0)
        h.setSpacing(tokens.SPACE["sm"])
        if widget is not None:
            self._put(widget)
        g.addWidget(self.holder, 0, 1)

        self.hint = _label(hint, self)
        self.hint.setObjectName("kitRowHint")
        self.hint.setWordWrap(True)
        self.hint.setVisible(bool(self.hint.text()))
        g.addWidget(self.hint, 1, 1)
        g.setColumnStretch(1, 1)

    def _put(self, w: QWidget) -> None:
        """宽的占满这一行，窄的按自己的宽度站左边。

        以前给每个控件后面都加一根弹簧，输入框就只按 sizeHint 站着——
        「接口地址」那条框只有一百来像素宽，右边一大片空着，看着像没填完。
        反过来，全铺满也不行：「600 秒」横跨整张卡，数字就像还没填。
        """
        lay = self.holder.layout()
        if isinstance(w, NUM_TYPES):
            w.setFixedWidth(NUM_W)
            lay.addWidget(w)
            lay.addStretch(1)
        elif isinstance(w, WIDE_TYPES):
            lay.addWidget(w, 1)
        else:
            lay.addWidget(w)
            lay.addStretch(1)

    def set_widget(self, w: QWidget) -> QWidget:
        self._put(w)
        return w

    def set_hint(self, text: str) -> None:
        self.hint.setText(text)
        self.hint.setVisible(bool(text))


# ---------------------------------------------------------------- 开关

class Switch(QAbstractButton):
    """拨动开关：36×20 的药丸，圆点在 180ms 里滑过去。

    **为什么自绘。** QSS 的 `QCheckBox::indicator` 只有「选中/未选中」两帧，
    画不出圆点停在中间的位置；而开关要好看着，恰恰靠那一段滑行。
    用户那张页面点评里也点了这条：`QCheckBox::indicator` 是三个原生控件坑之一。
    """

    W, H = 36, 20
    PAD = 3

    def __init__(self, checked: bool = False, parent=None):
        super().__init__(parent)
        self.setCheckable(True)
        self.setCursor(Qt.PointingHandCursor)
        self.setFixedSize(self.W, self.H)
        self.setFocusPolicy(Qt.StrongFocus)
        self._t = 1.0 if checked else 0.0
        self._anim = QVariantAnimation(self)
        self._anim.setEasingCurve(QEasingCurve.OutCubic)
        self._anim.valueChanged.connect(self._tick)
        super().setChecked(checked)      # 初始化不播动画：super 直设，_t 已经对了
        self.toggled.connect(self._slide)

    def _slide(self, on: bool) -> None:
        ms = motion.MOTION.ms("switch")
        self._anim.stop()
        if not ms:
            self._t = 1.0 if on else 0.0     # 关掉动画就直接到终态
            self.update()
            return
        self._anim.setDuration(ms)
        self._anim.setStartValue(self._t)
        self._anim.setEndValue(1.0 if on else 0.0)
        self._anim.start()

    def _tick(self, v) -> None:
        self._t = float(v)
        self.update()

    def setChecked(self, on: bool) -> None:      # noqa: N802  Qt 命名
        """代码里设值不播动画——那是「回填配置」，不是用户按了一下。"""
        self._anim.stop()
        super().setChecked(on)
        self._t = 1.0 if on else 0.0
        self.update()

    def pace(self) -> float:
        """圆点当前走到哪（0 = 关，1 = 开）。测试与调试用。"""
        return self._t

    def sizeHint(self):                          # noqa: N802
        return QSize(self.W, self.H)

    def paintEvent(self, ev) -> None:            # noqa: N802
        c = _c()
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        r = QRectF(self.rect()).adjusted(0, 0, -1, -1)
        rad = r.height() / 2

        if not self.isEnabled():
            track = QColor(c["ghost_bg"])
        elif self.isChecked():
            track = QColor(c["accent"])
        else:
            track = QColor(c["ghost_hover"])
        p.setPen(Qt.NoPen)
        p.setBrush(track)
        p.drawRoundedRect(r, rad, rad)

        d = r.height() - self.PAD * 2
        x = r.left() + self.PAD + self._t * (r.width() - d - self.PAD * 2)
        knob = QRectF(x, r.top() + self.PAD, d, d)
        p.setBrush(QColor(c["on_accent"] if self.isEnabled() else c["muted"]))
        p.drawEllipse(knob)

        if self.hasFocus():
            p.setBrush(Qt.NoBrush)
            p.setPen(QColor(c["accent_hover"]))
            p.drawRoundedRect(r.adjusted(0, 0, 0, 0), rad, rad)


# ---------------------------------------------------------------- 数字框

class NumberField(QFrame):
    """一个窄数字框：`−  16  +`，右边可以带单位。

    **为什么不用 QSpinBox 自带的上下箭头。** 那两个按钮在 QSS 里是
    `::up-button/::down-button` 两个小方块，深色下默认几乎看不见，且宽度算不准；
    用户点评里也点了这条。这里 `setButtonSymbols(NoButtons)` 把原生箭头关掉，
    换成两颗自己的 `QToolButton`，跟其他按钮共用一套 hover。
    """

    valueChanged = Signal(int)

    def __init__(self, value: int = 0, minimum: int = 0, maximum: int = 999,
                 step: int = 1, suffix: str = "", parent=None):
        super().__init__(parent)
        self.setObjectName("kitNum")
        self.setFixedHeight(ROW_H)
        h = QHBoxLayout(self)
        h.setContentsMargins(tokens.SPACE["sm"], 0, tokens.SPACE["xs"], 0)
        h.setSpacing(0)

        self.spin = QSpinBox()
        self.spin.setObjectName("kitSpin")
        self.spin.setButtonSymbols(QSpinBox.NoButtons)
        self.spin.setRange(minimum, maximum)
        self.spin.setSingleStep(step)
        self.spin.setValue(value)
        if suffix:
            self.spin.setSuffix(f" {suffix}")
        self.spin.valueChanged.connect(self.valueChanged)
        h.addWidget(self.spin, 1)

        self.minus = self._step_btn("−")
        self.plus = self._step_btn("＋")
        self.minus.clicked.connect(lambda: self._bump(-1))
        self.plus.clicked.connect(lambda: self._bump(+1))
        h.addWidget(self.minus)
        h.addWidget(self.plus)

    def _step_btn(self, text: str) -> QToolButton:
        b = QToolButton()
        b.setObjectName("kitStep")
        b.setText(text)
        b.setCursor(Qt.PointingHandCursor)
        b.setFixedSize(20, 20)
        b.setAutoRaise(True)
        return b

    def _bump(self, sign: int) -> None:
        self.spin.setValue(self.spin.value() + sign * self.spin.singleStep())

    def value(self) -> int:
        return self.spin.value()

    def setValue(self, v: int) -> None:          # noqa: N802
        self.spin.setValue(v)

    def setRange(self, lo: int, hi: int) -> None:  # noqa: N802
        self.spin.setRange(lo, hi)


# ---------------------------------------------------------------- 空态

class EmptyState(QFrame):
    """一块虚线框：没有东西可看的时候，说明白「这儿本该有什么」。

    虚线是刻意的——实线卡会让人以为里面该有内容，点进去才发现是空的。
    """

    def __init__(self, title: str, note: str = "", glyph: str = "＋",
                 action: QWidget = None, parent=None):
        super().__init__(parent)
        self.setObjectName("kitEmpty")
        v = QVBoxLayout(self)
        v.setContentsMargins(tokens.SPACE["lg"], tokens.SPACE["xl"],
                             tokens.SPACE["lg"], tokens.SPACE["xl"])
        v.setSpacing(tokens.SPACE["sm"])
        # 不能给布局设 AlignCenter：那会让子项退回 sizeHint 的宽度，
        # 折行的说明文字按「很宽的一行」算高度，落地却被挤窄 → 末尾一行被裁掉。
        # 居中都交给每个 QLabel 的 setAlignment。

        self.glyph = _label(glyph, self)
        self.glyph.setObjectName("kitEmptyGlyph")
        self.glyph.setAlignment(Qt.AlignCenter)
        self.title = _label(title, self)
        self.title.setObjectName("kitEmptyTitle")
        self.title.setAlignment(Qt.AlignCenter)
        self.note = _label(note, self)
        self.note.setObjectName("kitEmptyNote")
        self.note.setAlignment(Qt.AlignCenter)
        self.note.setWordWrap(True)
        self.note.setVisible(bool(self.note.text()))

        v.addWidget(self.glyph)
        v.addWidget(self.title)
        v.addWidget(self.note)

        # 有「从这儿开始」的动作时放进来到虚线上：动作跟这句话是一件事，
        # 挂在框外面会飘在下面一大截空白里（插件页空态就吃过这个亏）。
        self.action = action
        if action is not None:
            band = QHBoxLayout()
            band.setContentsMargins(0, tokens.SPACE["xs"], 0, 0)
            band.addStretch(1)
            band.addWidget(action)
            band.addStretch(1)
            v.addLayout(band)


# ---------------------------------------------------------------- 胶囊

class Chip(QLabel):
    """风险/状态胶囊：只读灰、写蓝、执行琥珀、危险红。

    按**风险语义**取色，不按「好看」取色：橙色在这套界面里固定是 warn，
    拿它表示「可以写」会跟「出事了」抢同一双眼睛（这条在能力页定过）。
    """

    TONES = ("muted", "read", "write", "exec", "danger")

    def __init__(self, text: str, tone: str = "muted", parent=None):
        super().__init__(text, parent)
        self.setObjectName("kitChip")
        self.setProperty("tone", tone if tone in self.TONES else "muted")
        self.setAlignment(Qt.AlignCenter)
        # 胶囊按字数定宽：放进 QHBoxLayout 时，默认策略会被拉成一条横贯全宽的长条，
        # 四颗连起来像一根黑色标签带，看不出「四个不同的东西」。
        self.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Fixed)

    def set_tone(self, tone: str) -> None:
        self.setProperty("tone", tone if tone in self.TONES else "muted")
        self.style().unpolish(self)
        self.style().polish(self)

    def set_text(self, text: str) -> None:
        self.setText(text)


# ---------------------------------------------------------------- 统计卡

class StatCard(QFrame):
    """一个大数字 + 一行说明 +（可选）一条小折线。

    折线不是装饰：能力页那三张卡（调用总数 / 平均响应 / 分档计数）里，
    只有数字看不出趋势，一眼扫过去会以为在看一张表。
    """

    def __init__(self, value: str, caption: str, parent=None):
        super().__init__(parent)
        self.setObjectName("kitStat")
        v = QVBoxLayout(self)
        v.setContentsMargins(tokens.SPACE["lg"], tokens.SPACE["md"],
                             tokens.SPACE["lg"], tokens.SPACE["md"])
        v.setSpacing(tokens.SPACE["xs"])

        self.num = QLabel(value)
        self.num.setObjectName("kitStatNum")
        self.cap = QLabel(caption)
        self.cap.setObjectName("kitStatCap")
        v.addWidget(self.num)
        v.addWidget(self.cap)
        v.addStretch(1)
        self._spark: list = []

    def set_value(self, text: str) -> None:
        self.num.setText(text)

    def set_spark(self, points) -> None:
        """points：一串 0~1 的数，按顺序画成折线。给空列表就只剩数字。"""
        self._spark = [float(p) for p in points][:64]
        self.update()

    def paintEvent(self, ev) -> None:            # noqa: N802
        super().paintEvent(ev)
        if len(self._spark) < 2:
            return
        # 折线只占右下那一块：左边留给数字和说明，压上去就成了「数字上划了道线」。
        c = _c()
        full = QRectF(self.rect())
        r = QRectF(full.left() + full.width() * 0.42,
                   full.top() + full.height() * 0.52,
                   full.width() * 0.58 - tokens.SPACE["lg"],
                   full.height() * 0.42)
        if r.width() < 12 or r.height() < 8:
            return
        w = r.width() / (len(self._spark) - 1)
        top, bottom = r.top(), r.bottom()
        pts = [(r.left() + i * w, bottom - p * (bottom - top))
               for i, p in enumerate(self._spark)]

        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        fill = QColor(c["accent"])
        fill.setAlpha(28)
        p.setPen(Qt.NoPen)
        p.setBrush(fill)
        poly = QPolygonF([self._pt(x, y) for x, y in pts]
                         + [self._pt(pts[-1][0], bottom), self._pt(pts[0][0], bottom)])
        p.drawPolygon(poly)

        pen = QColor(c["accent"])
        p.setPen(pen)
        p.setBrush(Qt.NoBrush)
        for i in range(len(pts) - 1):
            p.drawLine(self._pt(*pts[i]), self._pt(*pts[i + 1]))

    @staticmethod
    def _pt(x: float, y: float) -> QPointF:
        return QPointF(x, y)


# ---------------------------------------------------------------- 按钮

VARIANTS = ("primary", "ghost", "quiet", "danger", "tab")


def button(text: str, variant: str = "ghost", parent=None) -> QPushButton:
    """造一颗按钮。四种长相，语义固定：

    - `primary`：这一屏唯一的主操作（保存、批准）。一屏只许一颗；
    - `ghost`：常规操作（取消、打开）。默认长相；
    - `quiet`：低到几乎看不见（「更多」「全部 >」），hover 才亮；
    - `danger`：会删东西的（清空会话、卸载）；
    - `tab`：窄栏里并排几颗短字入口（侧栏底部那排）。左右内距几乎为零，
      只靠间距分开——ghost 的 14px 左右内距在 44px 的格子里会把「自治」
      两个字挤成半个。
    """
    b = QPushButton(text, parent)
    b.setProperty("kitVariant", variant if variant in VARIANTS else "ghost")
    b.setCursor(Qt.PointingHandCursor)
    b.setMinimumHeight(ROW_H)
    return b


def plain(vertical: bool = True, spacing: int = None, parent=None) -> QWidget:
    """透明容器：卡片里装一组控件用（勾选组、路径框 + 按钮那一排）。

    直接用裸 `QWidget` 会把页面底色刷进卡片（全局 QSS 给所有 QWidget 配了底），
    看上去像卡片被横着切一刀。给它一个名字 `kitPlain`，QSS 只放过这一个。
    """
    w = QWidget(parent)
    w.setObjectName("kitPlain")
    lay = QVBoxLayout(w) if vertical else QHBoxLayout(w)
    lay.setContentsMargins(0, 0, 0, 0)
    lay.setSpacing(tokens.SPACE["xs"] if spacing is None else spacing)
    w.box = lay                 # 挂个名字，调用方直接 w.box.addWidget(...)
    return w


def icon_button(text: str, tip: str = "", parent=None) -> QToolButton:
    """一个只有字的小方按钮（卡片标题行右边那种）。"""
    b = QToolButton(parent)
    b.setObjectName("kitIconBtn")
    b.setText(text)
    if tip:
        b.setToolTip(tip)
    b.setCursor(Qt.PointingHandCursor)
    b.setFixedSize(22, 22)
    return b


__all__ = ["Card", "Divider", "Band", "FormRow", "Switch", "NumberField",
           "EmptyState", "Chip", "StatCard", "button", "icon_button", "plain",
           "LABEL_W", "ROW_H", "VARIANTS"]


def settle(dlg, size=None):
    """弹窗显示前先把布局算完（#49）。

    **为什么需要它。** `exec()` / `show()` 之前，Qt 会先按创建那一刻的 sizeHint 把窗摆出来
    一次，字体、QSS、换行、滚动条都要到显示后才补齐——于是那些「内容不少、却没写死尺寸」
    的框会先闪一个又小又空的壳，再跳成正常大小。用户的话就是「弹窗前会有瞬闪小窗口」。

    做法：把它**在离屏状态下**量一遍（`WA_DontShowOnScreen` 期间不真显示窗口，Windows 上
    不会出那半个帧），拿到最终尺寸再清掉属性、正常显示。给了 `size` 就按它摆——内容多、
    注定要滚的窗（设置、引擎中心那种）用这个，`adjustSize()` 会把它算成一个窄条。
    """
    from PySide6.QtCore import Qt

    if dlg is None:
        return dlg
    was = dlg.testAttribute(Qt.WA_DontShowOnScreen)
    dlg.setAttribute(Qt.WA_DontShowOnScreen, True)
    try:
        if size:
            dlg.resize(int(size[0]), int(size[1]))
        else:
            dlg.adjustSize()
            # 最小尺寸写着的窗（600 高那种）adjustSize 会算出比它还小的值，按最小兜住
            ms = dlg.minimumSize()
            cur = dlg.size()
            dlg.resize(max(cur.width(), ms.width()), max(cur.height(), ms.height()))
    finally:
        dlg.setAttribute(Qt.WA_DontShowOnScreen, was)
    return dlg


def exec_modal(dlg, size=None):
    """弹窗统一入口：先 settle 再 exec。新写的窗请走这个，别再裸 exec。"""
    settle(dlg, size=size)
    return dlg.exec()

class Clock(QLabel):
    """走动计时（#39）：`已用时 02:31`，每秒自己 +1。

    **为什么要这个。** 有两处长任务全程静默——ComfyUI 那 4 条 pip、浏览器首次拉起要
    「等文件出现」。阶段文字不变，人分不清是活着还是死了。用户的口径是「只要能感知它
    在活着就行，假的也无所谓」，所以刻意**不追求字节百分比**：百分比要服务器给
    Content-Length、拿不到就得编，编出来的数字既是假的又会卡住不动。
    时间在走就是真话：进程还在，一秒一秒往下数，不撒谎，也不依赖对面配合。

    用法：`c = kit.Clock(); lay.addWidget(c); c.start()`，收工 `c.stop()`——
    停住时把最后那格留住（「装完了，用时 02:31」这种话要说得出来）。
    """

    def __init__(self, prefix: str = "已用时 ", parent=None):
        super().__init__(prefix + "00:00", parent)
        self.setObjectName("muted")
        self._prefix = prefix
        self._t0 = 0.0
        self._last = 0
        self._timer = QTimer(self)
        self._timer.setInterval(1000)
        self._timer.timeout.connect(self._tick)

    # ---------- 走 / 停 ----------

    def start(self) -> None:
        self._t0 = time.monotonic()
        self._last = 0
        self._paint(0)
        self._timer.start()

    def stop(self) -> None:
        self._timer.stop()

    def running(self) -> bool:
        return self._timer.isActive()

    # ---------- 数 ----------

    def elapsed(self) -> int:
        return self._last

    def stamp(self) -> str:
        """mm:ss；跨过一小时就退成 h:mm:ss，别让分钟数一直涨。"""
        s = int(self._last)
        if s >= 3600:
            return f"{s // 3600}:{(s % 3600) // 60:02d}:{s % 60:02d}"
        return f"{s // 60:02d}:{s % 60:02d}"

    def _paint(self, sec: int) -> None:
        self._last = int(sec)
        self.setText(self._prefix + self.stamp())

    def _tick(self) -> None:
        self._paint(int(time.monotonic() - self._t0))