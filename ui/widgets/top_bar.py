"""顶上那一条：谁在跑、跑到哪、要不要停。

三块各管一件事，互不冒充：

- 左边 **灯 + 模型名**。灯只管「通道能不能用」：绿=能干活、黄=在准备、红=出事了、
  灰=没起或没配。它回答的是「现在发消息有没有人接」。
- 中间 **一句进度**。只管「这一轮跑到哪」：「第 3 步 / 共 12 步 · 正在读网页」。
  空闲时留空——写「就绪」等于什么也没说，还占着最显眼的位置。
- 右边 **停止**。只在真跑着的时候出现：不跑的时候摆个灰按钮，会让人以为随时能停。

灯不撒谎：本地是隔几秒探一次真端口；云端探活要钱、而且没有「启动中」这个过程，
所以只报**上一次调用**的结果，tooltip 里写明是上次的，不装作实时。

S7o-10 换皮：从「页顶一行注脚」改成**状态带**——铺一层面板色、底下一道 1px 分界线，
把它和下面的正文隔开（大厂客户端的标题带都是这么收的）。灯从 12px 的「●」字改成
8px 自绘圆点：能干活时带一圈很淡的光晕、在准备时是空心环（一眼区分「稳」和「等」），
颜色仍只从 tokens 取，换主题跟着变。模型名做成胶囊，右边跟一颗小小的 ▾ 说「能点」。
"""
from PySide6.QtCore import QRectF, Qt, Signal
from PySide6.QtGui import QColor, QPainter, QPen
from PySide6.QtWidgets import (QFrame, QHBoxLayout, QLabel, QPushButton,
                               QWidget)

from ui.theme import theme

_STATES = ("ok", "loading", "error", "down")


class _Lamp(QWidget):
    """8px 的小圆点。状态还是走 property("state")，颜色现取 tokens。"""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("lamp")
        self.setProperty("state", "down")
        self.setFixedSize(8, 8)
        self.setAttribute(Qt.WA_TransparentForMouseEvents, True)

    def paintEvent(self, _e) -> None:
        state = self.property("state")
        c = theme.colors()
        col = {"ok": c.get("ok"), "loading": c.get("warn"),
               "error": c.get("err")}.get(state) or c.get("dot_idle")
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        if state == "loading":
            # 空心环＝「在等」，不是「坏了」也不是「稳了」
            pen = QPen(QColor(col))
            pen.setWidthF(1.4)
            p.setPen(pen)
            p.setBrush(Qt.NoBrush)
            p.drawEllipse(QRectF(1.2, 1.2, 5.6, 5.6))
        else:
            p.setPen(Qt.NoPen)
            if state == "ok":
                # 一圈很淡的光晕，让「能干活」在深色底上也能一眼找到
                halo = QColor(col)
                halo.setAlpha(48)
                p.setBrush(halo)
                p.drawEllipse(QRectF(0, 0, 8, 8))
            p.setBrush(QColor(col))
            p.drawEllipse(QRectF(1.2, 1.2, 5.6, 5.6))


class _Caret(QLabel):
    """模型名右边那颗 ▾：自己也能点，点了跟点模型名一样弹菜单。"""

    clicked = Signal()

    def __init__(self, parent=None):
        super().__init__("▾", parent)
        self.setObjectName("topCaret")
        self.setCursor(Qt.PointingHandCursor)
        self.setAttribute(Qt.WA_TransparentForMouseEvents, False)

    def mousePressEvent(self, _e) -> None:
        self.clicked.emit()


class _Sep(QFrame):
    """性能左边那道竖线：把「看资源」和「停」分成两组。"""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("topSep")
        self.setFixedSize(1, 14)
        self.setAttribute(Qt.WA_TransparentForMouseEvents, True)


class TopBar(QWidget):
    stopped = Signal()
    picked = Signal()          # 点了模型名：该弹「换模型」的菜单了
    perf_clicked = Signal()    # 点了「性能」：该把资源监视窗叫出来了

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("topBar")
        # 自定义 QWidget 不吃 QSS 背景，必须显式开
        self.setAttribute(Qt.WA_StyledBackground, True)
        # S7o-10：30 → 34。30px 时分界线贴着上一行字，读起来像"挤出来的"；
        # 34px 才容得下 8px 灯 + 胶囊内距，仍是细带，不是第二个标题栏。
        self.setFixedHeight(34)

        h = QHBoxLayout(self)
        h.setContentsMargins(12, 0, 10, 0)
        h.setSpacing(4)

        self.lamp = _Lamp()
        h.addWidget(self.lamp, 0, Qt.AlignVCenter)

        # 模型名就是换模型的入口。放顶上是因为它是「现在谁在干活」这个定语的一部分，
        # 和灯挨着才读得通；摆在输入框旁边时，它看着像输入框的一个附件。
        self.model = QPushButton("")
        self.model.setObjectName("topModel")
        self.model.setCursor(Qt.PointingHandCursor)
        self.model.setFlat(True)
        self.model.clicked.connect(self.picked)
        h.addWidget(self.model)

        self.caret = _Caret()
        self.caret.clicked.connect(self.picked)
        h.addWidget(self.caret, 0, Qt.AlignVCenter)

        h.addSpacing(4)
        h.addStretch(1)

        self.step = QLabel("")
        self.step.setObjectName("topStep")
        h.addWidget(self.step)

        h.addStretch(1)

        # 性能：CPU / 内存 / 显卡 瞄一眼的入口。常驻（不像「停止」那样按需出现），
        # 因为它不是状态，是「我想看看」的一个动作；也就一行 11px 的字，不占版面。
        self.perf = QPushButton("性能")
        self.perf.setObjectName("topPerf")
        self.perf.setCursor(Qt.PointingHandCursor)
        self.perf.setToolTip("本机负载：CPU / 内存 / 显卡（显存、占用、功耗），1.5 秒一采")
        self.perf.clicked.connect(self.perf_clicked)

        self.sep = _Sep()
        self.sep.hide()             # 跟「停止」同生同死：闲着时不悬一根孤线
        self.stop = QPushButton("停止")
        self.stop.setObjectName("topStop")
        self.stop.setCursor(Qt.PointingHandCursor)
        self.stop.clicked.connect(self.stopped)
        self.stop.hide()

        # 环境预警（S8-6 / 待修 #2）：显卡没起来这类「不是代码错、但你现在什么都跑不动」
        # 的事，得在**看得见的地方**说一句，别等人在控制台里读 CUDA 的 no CUDA-capable
        # device 再猜半天。默认藏起来——健康时这根带子不该占一个像素。
        # 点它等于点「性能」：让监控面板把「为什么读不到卡」讲清楚。
        self.warn = QPushButton("")
        self.warn.setObjectName("topWarn")
        self.warn.setCursor(Qt.PointingHandCursor)
        self.warn.clicked.connect(self.perf_clicked)
        self.warn.hide()

        h.addWidget(self.warn)
        h.addWidget(self.perf)
        h.addWidget(self.sep)
        h.addWidget(self.stop)

    # ---------- 写入 ----------

    def set_model(self, text: str, tip: str = "") -> None:
        self.model.setText(text)
        self.model.setToolTip(tip or text)
        self.caret.setToolTip(tip or text)

    def set_lamp(self, state: str, tip: str = "") -> None:
        """state: ok / loading / error / down。颜色全走 tokens，这里只报状态。"""
        state = state if state in _STATES else "down"
        if self.lamp.property("state") != state:
            self.lamp.setProperty("state", state)
            self.lamp.update()
        self.lamp.setToolTip(tip or "")

    def set_step(self, text: str) -> None:
        self.step.setText(text)

    def set_warn(self, text: str, tip: str = "") -> None:
        """环境预警：空文本就收起来（健康 = 不占版面），非空就亮一行橙字。

        只放「环境不对、你现在什么都跑不动」这类话（显卡 code 10、卡掉了），
        不放 agent 的进度或报错——那些归灯和步骤行，混在一起就没人分得清
        「是我写错了」还是「机器没起来」。
        """
        text = (text or "").strip()
        self.warn.setText(text)
        self.warn.setToolTip(tip or text)
        self.warn.setVisible(bool(text))

    def set_busy(self, on: bool) -> None:
        # 那道竖线是「停止」这组的边：停止收起来时它也得跟着收，
        # 不然右边悬着一根孤零零的线，像没画完。
        self.stop.setVisible(bool(on))
        self.sep.setVisible(bool(on))

    def restyle(self) -> None:
        for w in (self.model, self.step, self.caret, self.perf, self.warn,
                  self.sep, self.stop):
            w.style().unpolish(w)
            w.style().polish(w)
        self.lamp.update()          # 自绘的灯不重刷 QSS，直接重画
