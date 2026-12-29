"""工具调用时间线：跟着回答往下走的一串步骤。

以前这些在右侧面板，是「全局流水」——可工具调用是**这一轮的过程**，不是全局状态。
搬进对话之后，看回答时顺手就能看见它调了什么、哪一步失败了，不用去右边对账。

默认收成一行（「用过 3 个工具 · 4.2s」），正在执行时自动摊开，跑完自动收起。
**每一步自己还能再点开**：完整入参 + 返回（搜索结果条目、写盘回执、报错原文）。
第七十四刀把右侧「工具流水」整块撤掉之后，原来那张卡的本事全落在这一层，
不再有两处各说一遍。

颜色只表示状态：黄=正在跑、绿=成了、红=失败。和顶部状态灯同一套语义。
没有图标、没有 emoji——一个圆点足够，眼睛扫一下就知道，不用先认图案。
"""
import html
import time

from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import (QBrush, QColor, QLinearGradient, QPainter,
                           QPainterPath, QPen)
from PySide6.QtWidgets import (QHBoxLayout, QLabel, QPushButton,
                               QVBoxLayout, QWidget)

from core import toolnames
from ui.theme import theme
from ui.widgets.tool_detail import ToolDetail, brief


def _esc(s) -> str:
    return html.escape(str(s or ""))


DOT_X = 9.0          # 折叠头那颗状态点的左边缘：跟导轨那一列的节奏对齐
DOT_TEXT_DX = 22     # 文字从点右边起笔


class ShimmerHead(QPushButton):
    """折叠头：跑着的时候，文字上有一道亮光从左往右扫。

    QSS 画不了动画，而 QSS 的 `text-align` 是 QStyleSheetStyle 内部的事，
    外面既读不到也复制不准——**让样式表画一遍、我再叠一遍，必然两个字错位**。
    所以这里把文字从样式表手里拿回来：`opt.text=""` 只让样式表画背景，
    文字由我们自己按「同一个 rect + 同一个 font + 同一个对齐」画两遍——
    第一遍是本色，第二遍是渐变笔刷（只有光带那一段不透明）。
    两遍坐标完全一致，一个字都不会挪，只有那一截被点亮。

    为什么不用 QPropertyAnimation 动 opacity：那只能整块明暗呼吸，
    是从左往右扫不过去的。
    """

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._phase = -0.15              # 起点在文字左边外面一点，不空等
        self._running = False
        self._open = False               # 开合箭头朝哪边，由 Timeline 告诉它
        self._anim = QTimer(self)
        self._anim.setInterval(33)       # 30fps：再高看不出差别，还白烧 CPU
        self._anim.timeout.connect(self._advance)

    def set_open_state(self, on: bool) -> None:
        if on != self._open:
            self._open = bool(on)
            self.update()

    def set_running(self, on: bool) -> None:
        on = bool(on)
        if on == self._running:
            return
        self._running = on
        if on:
            self._anim.start()
        else:
            self._anim.stop()
            self._phase = -0.15
        self.update()

    def _advance(self) -> None:
        # 一步 0.028、30fps，扫完一趟约 1.5 秒。
        # 慢于 2 秒会显得拖沓、像卡住；快于 1 秒又像在闪，看不清是"扫"过去的。
        self._phase += 0.028
        if self._phase > 1.15:           # 扫出文字右边界就从左边重来
            self._phase = -0.15
        self.update()

    def paintEvent(self, event) -> None:
        # 底是胶囊（自绘，不调 drawControl：它内部设的裁剪不会还原，
        # 后面 fillPath 画出来会被裁掉——踩过一次，症状是"代码全对但屏幕没反应"）。
        p = QPainter(self)
        self._draw_bg(p)
        self._draw_text(p)
        p.end()

    def _draw_bg(self, p: QPainter) -> None:
        """胶囊底：卡面 + 细描边 + 悬停亮一档。QSS 画的背景在这儿用不上，
        因为 paintEvent 整个接管了，所以底色得自己来。"""
        c = theme.colors()
        p.setRenderHint(QPainter.Antialiasing, True)
        r = self.rect().adjusted(0, 0, -1, -1)
        p.setPen(QPen(QColor(c.get("card_border" if self.underMouse() else "border")), 1))
        p.setBrush(QColor(c.get("ghost_bg") if self.underMouse() else c.get("card_bg")))
        p.drawRoundedRect(r, 8, 8)

    def _base_color(self) -> QColor:
        """本色字：必须和 QSS 的规则完全一样，否则自绘这一遍颜色不对。

        不能用 palette(ButtonText) —— QSS 的 `color:` 不进调色板，
        那儿拿到的是系统默认的黑色，深色界面下等于什么都没画（踩过）。
        """
        c = theme.colors()
        if self.underMouse():
            return QColor(c["accent"])
        st = self.property("state") or "run"
        key = {"run": "warn", "done": "ok", "fail": "err"}.get(st, "muted")
        return QColor(c.get(key) or c["muted"])

    def _draw_text(self, p: QPainter) -> None:
        text = self.text()
        if not text:
            return
        p.setFont(self.font())
        rect = self.contentsRect()
        flags = int(Qt.AlignLeft | Qt.AlignVCenter)

        # 状态点画在折叠头自己身上：QSS 画不了圆点，而这颗点是「这轮跑成什么样」
        # 的第一眼信息，不能只靠字色说。文字整体右移，给点让位。
        c = theme.colors()
        st = self.property("state") or "run"
        dot = {"run": c.get("warn"), "done": c.get("ok"),
               "fail": c.get("err")}.get(st) or c.get("muted")
        p.setRenderHint(QPainter.Antialiasing, True)
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(dot))
        cy = self.height() / 2.0
        p.drawEllipse(int(DOT_X), int(cy - 3), 6, 6)

        rect = rect.translated(DOT_TEXT_DX, 0)
        p.setRenderHint(QPainter.Antialiasing, False)

        p.setPen(QPen(self._base_color()))
        p.drawText(rect, flags, text)
        # 开合箭头钉在行尾：跟着文字跑的话，字数一变它就跟着乱窜，
        # 而它表达的是「这整行能点开」，属于行尾的固定装饰。
        p.setPen(QPen(QColor(c.get("muted"))))
        p.drawText(self.contentsRect(), int(Qt.AlignRight | Qt.AlignVCenter),
                   "　▾" if self._open else "　▸")
        if not self._running:
            return

        w = max(1, self.width())
        # 扫描范围按**文字宽度**算，不是按钮宽度：
        # 按钮是整行宽（七百多像素），文字只有一百多，
        # 按按钮宽扫的话，光带五分之四的时间在右边空白里跑，人只看见闪一下就没了。
        tw = max(1, self.fontMetrics().horizontalAdvance(text))
        band = max(26.0, tw * 0.32)
        cx = self._phase * (tw + 2 * band) - band
        if theme.scheme() == "dark":
            hot = QColor(255, 255, 255, 255)      # 深底上就是要一眼看见"这儿亮了"
        else:
            hot = QColor(theme.colors()["accent"])
        clear = QColor(hot)
        clear.setAlpha(0)
        grad = QLinearGradient(cx - band, 0.0, cx + band, 0.0)
        grad.setColorAt(0.0, clear)
        grad.setColorAt(0.5, hot)
        grad.setColorAt(1.0, clear)
        # 渐变不能塞进 QPen 让 drawText 用——实测一个像素都不变。
        # 走字形路径 + fillPath，这是渐变真正能作用到字上的那条路。
        fm = self.fontMetrics()
        y = (self.height() + fm.ascent() - fm.descent()) // 2.0
        path = QPainterPath()
        path.addText(float(rect.left()), float(y), self.font(), text)
        p.fillPath(path, QBrush(grad))

    def restyle(self) -> None:
        self.update()


class Rail(QWidget):
    """步骤左侧那一列：一根竖线 + 一颗状态点。

    **为什么不把点写在文字里。** 点写在富文本里就是「一个字符」，宽度、行高、
    与下一行的连接线全都不受控——而时间线要的恰恰是「这些点串在一条线上」。
    所以这一列自己画：竖线取 `border` 色，点在正中，颜色只表示状态
    （琥珀=在跑、绿=成了、红=失败）。首末两行只画半截线，免得线头悬在半空。
    """

    W = 18          # 这一列的宽：线 1px + 点左右各留 7px
    R = 3.4         # 点半径

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setFixedWidth(self.W)
        self._state = "run"
        self._first = True
        self._last = True
        self._dot_y = None          # 由行告诉它点头在哪（摊开详情后不能落进详情中间）

    def set_state(self, state: str) -> None:
        self._state = state
        self.update()

    def set_dot_y(self, y: float) -> None:
        if y and y != self._dot_y:
            self._dot_y = float(y)
            self.update()

    def set_ends(self, first: bool, last: bool) -> None:
        self._first, self._last = bool(first), bool(last)
        self.update()

    def paintEvent(self, event) -> None:
        c = theme.colors()
        col = {"run": c.get("warn"), "ok": c.get("ok"),
               "err": c.get("err")}.get(self._state) or c.get("muted")
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing, True)
        x = self.W / 2.0
        y = self._dot_y if self._dot_y is not None else self.height() / 2.0
        # 竖线：默认整根，首行砍上半截、末行砍下半截（都从点那儿砍）
        p.setPen(QPen(QColor(c.get("card_border") or c.get("border")), 1))
        top = y if self._first else 0.0
        bot = y if self._last else float(self.height())
        if bot - top >= 1:
            p.drawLine(int(x), int(top), int(x), int(bot))
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(col))
        p.drawEllipse(int(x - self.R), int(y - self.R),
                      int(self.R * 2), int(self.R * 2))
        p.end()


class StepLine(QWidget):
    """一步：一行摘要（圆点 + 中文名 + 英文 id + 参数 + 耗时），点开是完整入参与返回。

    英文 id 不删——模型和日志里认的是它，排错得对得上。
    但人第一眼该看见的是「读取网页」，所以中文粗体打头，英文退成灰字。

    为什么要能点开：右侧「工具流水」撤掉之后，这里得接得住原来那张卡的全部本事
    （完整入参、搜索结果条目、写盘回执、失败原因）。行本身保持一行——
    台账可以展开，但正文不该被一串默认摊开的小字顶下去。
    """

    def __init__(self, name: str, args: dict = None, parent=None):
        super().__init__(parent)
        self.setObjectName("stepRow")
        self.setCursor(Qt.PointingHandCursor)
        self._name = name
        self._cn = toolnames.zh(name) or name
        self._brief = brief(args or {})
        self._full = brief(args or {}, trunc=False)
        self._state = "run"                  # run / ok / err
        self._t0 = time.monotonic()
        self._cost = 0.0
        self._open = False

        h = QHBoxLayout(self)
        h.setContentsMargins(0, 0, 0, 0)
        h.setSpacing(6)

        # 左边那一列是导轨（竖线 + 状态点），右边才是字。
        self.rail = Rail(self)
        h.addWidget(self.rail)

        col = QVBoxLayout()
        col.setContentsMargins(0, 0, 0, 0)
        col.setSpacing(1)
        h.addLayout(col, 1)

        self.head = QLabel("")
        self.head.setObjectName("stepLine")
        self.head.setTextFormat(Qt.RichText)
        self.head.setWordWrap(False)
        self.head.setTextInteractionFlags(Qt.TextSelectableByMouse)
        if self._full:
            self.head.setToolTip(f"{name}\n{self._full}")
        col.addWidget(self.head)

        self.detail = ToolDetail(name, args or {})
        self.detail.setVisible(False)
        col.addWidget(self.detail)

        self._paint()

    def _paint(self) -> None:
        c = theme.colors()
        col = {"run": c.get("warn"), "ok": c.get("ok"),
               "err": c.get("err")}.get(self._state) or c.get("muted")
        cost = "…" if self._state == "run" else f"{self._cost:.1f}s"
        # 点在导轨上（见 Rail），文字里不再放「●」：点要跟下一行串在同一条线上。
        # 失败那一步把耗时染红——红=出事了，这一行得让人一眼挑出来。
        out = (f'<b>{_esc(self._cn)}</b>&nbsp;&nbsp;'
               f'<span style="color:{c.get("muted")};font-size:11px">'
               f'{_esc(self._name)}</span>')
        if self._brief:
            out += (f'&nbsp;&nbsp;<span style="color:{c.get("args")};'
                    f'font-size:11px">{_esc(self._brief)}</span>')
        ccol = col if self._state == "err" else c.get("muted")
        out += (f'<span style="color:{ccol};font-size:11px">'
                f'&nbsp;&nbsp;{cost}</span>')
        # 收起的箭头放行尾：扫一眼就知道这一行还能点
        # （字号 10 是第七阶段留下的越档值，锁定的字阶只有 11/12/13/15/20，S7o-20 收回 11）
        out += (f'<span style="color:{c.get("muted")};font-size:11px">'
                f'&nbsp;&nbsp;{"▾" if self._open else "▸"}</span>')
        self.head.setText(out)
        self.rail.set_state(self._state)

    def mousePressEvent(self, event) -> None:
        self.set_open(not self._open)
        super().mousePressEvent(event)

    def resizeEvent(self, e) -> None:
        super().resizeEvent(e)
        # 点头跟着第一行文字走：详情一摊开，整行变高，点要是还居中就会跑到详情中间去
        self.rail.set_dot_y(self.head.geometry().center().y())

    def set_open(self, on: bool) -> None:
        self._open = bool(on)
        self.detail.setVisible(self._open)
        self._paint()
        QTimer.singleShot(0, self._recenter)

    def _recenter(self) -> None:
        self.rail.set_dot_y(self.head.geometry().center().y())

    def finish(self, ok: bool, elapsed: float = 0.0, output: str = "") -> None:
        """收工。`output=None` 是一个特殊取值 = 这条返回没存（历史回放），详情会直说。"""
        self._state = "ok" if ok else "err"
        self._cost = float(elapsed or (time.monotonic() - self._t0))
        self.detail.set_result(ok, output, self._cost)
        # 失败的那一步自动摊开：出事了，原因不该等人去点一下才看见
        if not ok:
            self._open = True
            self.detail.setVisible(True)
        self._paint()

    def restyle(self) -> None:
        self.detail.restyle()
        self._paint()


class Timeline(QWidget):
    """一串步骤 + 一个折叠头。每轮回答各一份，不跨轮。"""

    def __init__(self, parent=None):
        super().__init__(parent)
        self._lines = {}                 # call_id → StepLine
        self._order = []                 # 保持调用顺序（dict 不保证）
        self._open = True
        self._done = False
        self._t0 = 0.0
        self._span = 0.0                 # 收工那一刻的耗时，定稿后不再变

        v = QVBoxLayout(self)
        v.setContentsMargins(0, 0, 0, 2)
        v.setSpacing(1)

        self.head = ShimmerHead("")
        self.head.setObjectName("stepHead")
        self.head.setCursor(Qt.PointingHandCursor)
        self.head.setProperty("state", "run")
        self.head.clicked.connect(self.toggle)
        v.addWidget(self.head)

        # 秒表：跑着的时候每 0.2s 刷一次耗时。
        # 之前只在调工具的瞬间更新，两次调用之间那串秒数是不动的，
        # 看着像卡死了——而它其实一直在跑。
        self._clock = QTimer(self)
        self._clock.setInterval(200)
        self._clock.timeout.connect(self._head_text)

        self.body = QWidget()
        self._v = QVBoxLayout(self.body)
        self._v.setContentsMargins(0, 0, 0, 0)
        self._v.setSpacing(1)
        v.addWidget(self.body)
        self.hide()

    # ---------- 写入 ----------

    def add_call(self, name: str, args: dict, call_id: str) -> None:
        if not self._t0:
            self._t0 = time.monotonic()
        if not self.isVisible():
            self.show()
        line = StepLine(name, args)
        self._v.addWidget(line)
        self._lines[call_id] = line
        self._order.append(call_id)
        self._done = False
        self._relink()                  # 新的末尾会把上一行的下半截线收起来
        self.set_open(True)              # 跑的时候摊开，让人看见它在动

    def _relink(self) -> None:
        """导轨首末：第一行不画上半截线、最后一行不画下半截线。"""
        for i, k in enumerate(self._order):
            self._lines[k].rail.set_ends(i == 0, i == len(self._order) - 1)

    def finish(self, call_id: str, ok: bool, elapsed: float = 0.0, output: str = "") -> None:
        line = self._lines.get(call_id)
        if line is not None:
            line.finish(ok, elapsed, output)
        self._head_text()

    def close_run(self) -> None:
        """这一轮收工：头文字定稿；超过两条就自动收起，别把正文挤下去。"""
        if not self._order:
            return
        self._done = True
        # 耗时在这里钉住。不钉的话每重绘（换主题、窗口缩放）都重算，
        # 五分钟后再看会写「跑了两百秒」，人还以为它卡住了。
        self._span = time.monotonic() - self._t0 if self._t0 else 0.0
        self._clock.stop()               # 秒表停：定稿的数字不再跳
        self.head.set_running(False)     # 扫光也停：跑完了还闪就是在骗人
        self.set_open(len(self._order) <= 2)

    def toggle(self) -> None:
        self.set_open(not self._open)

    def restore(self, steps: list, span: float = 0.0) -> None:
        """从存档回填一串已收工的步骤（render_history 用）。

        走的是"已经跑完"这条路：不启动秒表、不开扫光、不逐条 animate。
        历史是过去时，屏幕上不该有一条假装还在跑的时间线——那和
        「跑完还闪」是同一种骗人。
        """
        for i, s in enumerate(steps or []):
            cid = f"h{i}"
            self.add_call(s.get("name") or "?", s.get("args") or {}, cid)
            # output 传 None：会话里只存了「调了什么」，返回没存。
            # 详情会老实说这一句，不画一个「（无输出）」假装它真的什么都没返回。
            self.finish(cid, bool(s.get("ok", True)), float(s.get("secs") or 0.0), None)
            self._lines[cid].set_open(False)   # 历史一律收起：旧账不该自己摊开占正文
        if not self._order:
            return
        self._done = True
        self._span = float(span or 0.0)
        self._clock.stop()
        self.head.set_running(False)
        self.set_open(False)             # 历史默认收起，把正文让出来
        self._head_text()

    def set_open(self, on: bool) -> None:
        self._open = bool(on)
        self.body.setVisible(self._open)
        self.head.set_open_state(self._open)
        self._head_text()

    # ---------- 外观 ----------

    def _head_text(self) -> None:
        n = len(self._order)
        if not n:
            return
        bad = sum(1 for k in self._order if self._lines[k]._state == "err")
        span = (self._span if self._done
                else ((time.monotonic() - self._t0) if self._t0 else 0.0))
        # 颜色交给 QSS 的属性选择器（palette 里取），这里只报状态。
        # 内联写死颜色的话，换主题得挨个重设，迟早漏一处。
        # 有一步失败就整行转红，哪怕还在跑：红=出事了，不该等收工才报警。
        state = "fail" if bad else ("done" if self._done else "run")
        if self.head.property("state") != state:
            self.head.setProperty("state", state)
            self.head.style().unpolish(self.head)
            self.head.style().polish(self.head)
        word = "用过" if self._done else "正在跑"
        tail = f" · {bad} 步失败" if bad else ""
        self.head.setText(f"{word} {n} 个工具 · {span:.1f}s{tail}")
        if self._done:
            self._clock.stop()
        elif not self._clock.isActive():
            self._clock.start()
        # 扫光只在"真的在跑"时开：收工了、或者整块被折叠看不见，都不该烧帧。
        self.head.set_running(not self._done and self.isVisible() and self._open)

    def restyle(self) -> None:
        for k in self._order:
            self._lines[k].restyle()
        # 换主题时属性选择器的颜色得重新求一遍，光 setProperty 不够
        self.head.style().unpolish(self.head)
        self.head.style().polish(self.head)
        self._head_text()