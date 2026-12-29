"""任务面板：后台任务和流程都在这里管，点鼠标就行。

两节：
  后台任务——勾上就跑、取消就停；右边写着「下次几点」「上次成没成」
  流程     ——原来每行一个「跑一次」+「N 步」，第七十五刀整节折成一行：
              `流程 8 条 · AI 自己会用 ▸`，点开才列名字，只留「删」（点两下）。

为什么这么砍：那截「N 步 / 跑一次」是给写代码的人调试用的，用户一个都不点
（真机问过：「我从没手动去点过那个跑一次」）。流程的用法是说话——「再跑一遍
整理下载夹」，模型自己去挑。界面只当个「存根目录」，能删掉跑坏的就够了。

数据只认文件（`data/jobs.json`、`data/flows/*.json`），面板只管显示和改。
所以模型在对话里建的任务，这里会自动冒出来；在这儿删掉的，模型也看得见。
"""
import time

from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtWidgets import (
    QCheckBox, QHBoxLayout, QLabel, QPushButton, QSizePolicy,
    QStyle, QVBoxLayout, QWidget,
)

from core import flows, jobs
from ui.widgets import kit


class _ElideCheck(QCheckBox):
    """勾选框 + 会省略的长标题。

    任务标题一行是 `QSizePolicy.Ignored`——右栏一窄，布局能把这一格压到比字还窄，
    QCheckBox 自己只会硬截（字直接缺半截），不会加省略号。这里跟着宽度重算：
    放不下就在尾巴补 `…`，全文仍留给 tooltip。跟 launch_bar 里那只 `_Elide` 一个思路，
    只是对象从「路径 QLabel」换成「勾选框」。
    """

    def __init__(self, text: str, parent=None):
        super().__init__(parent)
        self._full = text
        super().setText(text)

    def resizeEvent(self, e) -> None:               # noqa: N802
        super().resizeEvent(e)
        self._relide()

    def _relide(self) -> None:
        # 勾选框那格 + 文字间距：读系统的真实宽度，别写死 18px（不同 DPI 会偏）
        indent = (self.style().pixelMetric(QStyle.PM_IndicatorWidth) +
                  self.style().pixelMetric(QStyle.PM_CheckBoxLabelSpacing))
        avail = max(20, self.width() - indent - 2)
        elided = self.fontMetrics().elidedText(self._full, Qt.ElideRight, avail)
        if elided != self.text():
            self.setText(elided)


class JobsPanel(QWidget):
    changed = Signal()          # 有增删改，外面刷新一下运行信息
    ask_model = Signal(str)     # 失败的任务「让它查这个错」→ 把整理好的话发给模型

    def __init__(self, parent=None):
        super().__init__(parent)
        self._flows_open = False        # 流程明细默认收着，只有一行总账
        self._flow_head = None          # 那行「流程 N 条 ▸」，没有流程时是 None
        self._flow_rows: list = []
        v = QVBoxLayout(self)
        v.setContentsMargins(2, 2, 2, 2)
        v.setSpacing(8)

        # 总账一句话：前面一颗灯，颜色就说清了这栏现在什么气氛
        # （灰=没事、蓝=在跑、琥珀=有任务败了），后面的字念结论。
        head = QHBoxLayout()
        head.setContentsMargins(0, 0, 0, 0)
        head.setSpacing(6)
        self._dot = QLabel("●")
        self._dot.setObjectName("jobDot")
        self._dot.hide()
        head.addWidget(self._dot)
        self.summary = QLabel("")
        self.summary.setObjectName("jobsSummary")
        head.addWidget(self.summary, 1)
        v.addLayout(head)

        self._box = QVBoxLayout()
        self._box.setSpacing(2)
        v.addLayout(self._box)
        v.addStretch(1)

        self._tails: dict = {}          # 任务 id → 打开的日志窗（同一条只开一个）

        self.reload()

    # ---------- 拼界面 ----------

    def _clear(self) -> None:
        while self._box.count():
            item = self._box.takeAt(0)
            w = item.widget()
            if w is not None:
                w.setParent(None)
                w.deleteLater()

    def reload(self) -> None:
        self._clear()
        self._flow_rows = []
        self._flow_head = None
        try:
            items = jobs.load()
            flows_ = flows.list_flows()
        except Exception:                      # noqa: BLE001  面板不该为读文件报错
            items, flows_ = [], []
        self.summary.setText(self._summary_text(items))
        self.summary.setVisible(bool(items))   # 空着就别留一条 17px 的空行
        self._sync_dot(items)

        self._title("定时任务")
        if not items:
            # 空的时候不加状态行：一句「没有定时任务」挨着一句「还没有任务」，
            # 说的是同一件事，看着像两处都在提醒你（截图里就是这么重复的）。
            self.summary.setText("")
            self.summary.hide()
            self._hint("还没有定时任务。跟它说「每天九点跑整理下载夹」，这儿就有了。")
        for j in items:
            self._job_row(j)

        # 流程整节折成一行总账。名字 + 「11 步」摊在明面上，用户看不懂、
        # 也用不上（他从没点过「跑一次」）；要跑直接说话，模型自己去挑。
        self._box.addWidget(kit.Divider())
        if not flows_:
            self._title("流程")
            self._hint("还没有流程。干完一遍说「存成流程」就有一条。")
        else:
            head = QPushButton(self._flow_head_text(len(flows_)))
            head.setObjectName("flowHead")
            head.setCursor(Qt.PointingHandCursor)
            head.setToolTip("点开看有哪些；删也在这儿。平时用嘴说「再跑一遍 <名字>」就行")
            head.clicked.connect(self._toggle_flows)
            self._box.addWidget(head)
            self._flow_head = head
            for f in flows_:
                self._flow_rows.append(self._flow_row(f))

    def _sync_dot(self, items) -> None:
        """灯的颜色：在跑=蓝、有事=琥珀、只是开着=灰。跟全篇「灰/蓝/琥珀/红」一个口径。"""
        items = items or []
        running = any(j.get("kind") == "run" and j.get("state") == "running"
                      for j in items)
        # 出过事的三种：后台命令跑挂了、定时任务上趟没成、以及停用也算「不做声」之外的情形
        bad = any(self._is_bad(j) for j in items)
        tone = "read" if running else ("warn" if bad else "muted")
        self._dot.setProperty("tone", tone)
        self._dot.style().unpolish(self._dot)
        self._dot.style().polish(self._dot)
        self._dot.setVisible(bool(items))

    @staticmethod
    def _summary_text(items) -> str:
        """一句人话：有没有活、有没有出事。不要「0 个开着 · 任务 0 · 流程 8」那种账本。"""
        items = items or []
        if not items:
            return "没有定时任务"
        running = [j for j in items
                   if j.get("kind") == "run" and j.get("state") == "running"]
        on = [j for j in items if j.get("enabled")]
        bad = [j for j in on if (j.get("last") or {}).get("ok") is False]
        if running:
            return f"{len(running)} 个任务正在跑"
        if bad:
            return f"{len(bad)} 个任务上次失败了"
        if on:
            return f"{len(on)} 个任务开着"
        return f"{len(items)} 个任务都停着"

    def _flow_head_text(self, n: int) -> str:
        return f"流程 {n} 条 · AI 自己会用  {'▾' if self._flows_open else '▸'}"

    def _toggle_flows(self) -> None:
        self._flows_open = not self._flows_open
        try:
            if self._flow_head is not None:
                self._flow_head.setText(self._flow_head_text(len(self._flow_rows)))
        except RuntimeError:                  # 行已经跟着上一次次载销毁
            pass
        for row in self._flow_rows:
            row.setVisible(self._flows_open)

    def _title(self, text: str) -> None:
        lb = QLabel(text)
        lb.setObjectName("groupTitle")
        # 分节标题站出来：右栏里它下面是同色的 11px 说明句，不分开看着像一段话
        # （S7o-20，QSS 里 `QLabel#groupTitle[strong="true"]` 是 12px/主色）
        lb.setProperty("strong", "true")
        self._box.addWidget(lb)

    def _hint(self, text: str) -> None:
        lb = QLabel(text)
        lb.setObjectName("muted")
        lb.setWordWrap(True)
        self._box.addWidget(lb)

    def _tiny(self, text: str, tip: str = "", act: str = "",
              row_id: str = "") -> QPushButton:
        b = QPushButton(text)
        b.setObjectName("jobAct")
        b.setCursor(Qt.PointingHandCursor)
        b.setFixedHeight(22)
        # 给个最小宽度：QSS 的 padding 不计进 minimumSizeHint，右栏一窄，
        # 这两颗就会先被压成 14px 宽、「看 / 删」两个字各裁掉一半（S7o-20 真机复检撞到）。
        b.setMinimumWidth(26)
        if tip:
            b.setToolTip(tip)
        # 给按钮贴上「这行是谁、按了干嘛」——测试和自动化靠它精确取，
        # 不靠控件先后顺序（顺序会随文件名排序变，靠它取错过）
        if act:
            b.setProperty("act", act)
        if row_id:
            b.setProperty("row_id", str(row_id))
        return b

    @staticmethod
    def _repolish(w) -> None:
        w.style().unpolish(w)
        w.style().polish(w)

    def _job_row(self, j: dict) -> None:
        row = QWidget()
        row.setObjectName("jobRow")
        h = QHBoxLayout(row)
        h.setContentsMargins(6, 3, 4, 3)
        h.setSpacing(6)

        cb = _ElideCheck(j.get("title") or jobs.describe(j))
        cb.setObjectName("jobBox")
        cb.setToolTip(jobs.describe(j))
        cb.setChecked(bool(j.get("enabled")))
        cb.toggled.connect(lambda on, jid=j.get("id"): self._toggle(jid, on))
        # 右栏能被拖到很窄。QCheckBox 的"最小宽度"就是它那行字的宽度，
        # 不给它 Ignored 的话，一路挤下去会把「看」「删」压出面板外面
        # （真机上撞过：按钮整片跑到边框外，点不着）。这里主动放弃宽度诉求，
        # 标题压不下就出省略号（_ElideCheck），完整文字留给 tooltip。
        cb.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)
        h.addWidget(cb, 1)

        when = QLabel(self._when_text(j))
        when.setObjectName("jobWhenBad" if self._is_bad(j) else "jobWhen")
        when.setToolTip(self._last_text(j))
        # 让路的是标题，不是状态字：「成 / 败 / 12-19」这一小截才是扫一眼要看的，
        # 给它 Ignored 会被压成 0 宽、整行看不出成败。
        h.addWidget(when)

        # 「看」：日志尾巴（run 类）或上次结论（flow/watch 类）。
        # 全程不经过模型、不进对话，所以不烧 token——瞄一眼「到哪了」就该这么便宜
        look = self._tiny("看", "看它跑到哪了（不经过模型，不烧 token）",
                          act="tail", row_id=j.get("id") or "")
        look.clicked.connect(lambda _=False, jid=j.get("id"): self.open_tail(jid))
        h.addWidget(look)

        b = self._tiny("删", "删掉这个任务", act="del", row_id=j.get("id") or "")
        b = self._two_step(b, lambda jid=j.get("id"): self._remove_job(jid))
        h.addWidget(b)
        self._box.addWidget(row)

    def _two_step(self, btn: QPushButton, run) -> QPushButton:
        """删，要点两下：第一下先变成「确定删?」，三秒不管自己复原。

        这块的用户原话是「我看不懂，具体也不会用」——一键真删迟早出事；
        弹个确认对话框又太重（这行才 22px 高），所以让按钮自己问一句。
        """
        btn.setProperty("armed", False)
        btn.setProperty("plain", btn.text())

        def click() -> None:
            if btn.property("armed"):
                btn.setProperty("armed", False)
                btn.setMinimumWidth(26)
                self._repolish(btn)
                run()
                return
            btn.setProperty("armed", True)
            btn.setText("确定删?")
            # 「确定删?」比「删」宽一倍多：不放宽就会把问句裁成「确定删」，
            # 第二下点的是哪个字都看不清。
            btn.setMinimumWidth(56)
            btn.setToolTip("再点一下就真删了；三秒不管自己复原")
            self._repolish(btn)

            def back() -> None:
                try:
                    if btn.property("armed"):
                        btn.setProperty("armed", False)
                        btn.setText(btn.property("plain"))
                        btn.setMinimumWidth(26)
                        btn.setToolTip("删掉它")
                        JobsPanel._repolish(btn)
                except RuntimeError:          # 按钮已经跟着那一行一起销毁
                    pass

            QTimer.singleShot(3000, back)

        btn.clicked.connect(click)
        return btn

    def _flow_row(self, f: dict) -> QWidget:
        """一行一份流程：只有名字和「删」。

        步数去掉（用户看不懂也不需要），「跑一次」去掉（他从不点，说话就能跑）；
        那句说明留在 tooltip 里——要细看的场合才看得到。
        """
        row = QWidget()
        row.setObjectName("jobRow")
        h = QHBoxLayout(row)
        h.setContentsMargins(6, 3, 4, 3)
        h.setSpacing(6)

        name = QLabel(f["name"])
        name.setObjectName("flowName")
        name.setToolTip(f.get("note") or f.get("saved") or "没有说明")
        h.addWidget(name, 1)

        dele = self._two_step(
            self._tiny("删", "删掉这份流程文件", act="del", row_id=f["name"]),
            lambda n=f["name"]: self._remove_flow(n))
        h.addWidget(dele)
        self._box.addWidget(row)
        row.setVisible(self._flows_open)     # 默认收着，点那行总账才露
        return row

    @staticmethod
    def _is_bad(j: dict) -> bool:
        """这一行是不是「刚出过事」：跑挂了，或者上趟没成。红了才说红。"""
        if j.get("kind") == "run":
            return str(j.get("state") or "") == "failed"
        return (j.get("last") or {}).get("ok") is False

    @staticmethod
    def _when_text(j: dict) -> str:
        # 后台命令（run）没有「下次什么时候」，只有「这一趟怎么样了」。
        # 以前它落到下面那个「已停」，于是跑失败了面板上还是「已停」——和日志窗说的两回事。
        if j.get("kind") == "run":
            st = str(j.get("state") or "")
            when = float(j.get("ended") or j.get("started") or 0)
            tail = (" " + time.strftime("%m-%d %H:%M", time.localtime(when))) if when else ""
            if st == "running":
                return "在跑"
            if st == "done":
                return "成" + tail
            if st == "failed":
                return "败" + tail
            return "已停"
        if j.get("enabled") and j.get("next_ts"):
            return "下次 " + time.strftime("%H:%M", time.localtime(float(j["next_ts"])))
        last = j.get("last") or {}
        # 停用的行得先说「停了」，不然光看上次结果以为它还在跑
        head = "" if j.get("enabled") else "停 · "
        if last:
            mark = "成" if last.get("ok") else "败"
            return head + mark + " " + time.strftime(
                "%m-%d %H:%M", time.localtime(float(last.get("ts") or 0)))
        return "已停" if not j.get("enabled") else "未跑过"

    @staticmethod
    def _last_text(j: dict) -> str:
        last = j.get("last") or {}
        body = (last.get("text") or "").strip()
        return body[:300] if body else jobs.describe(j)

    # ---------- 动手 ----------

    def _toggle(self, jid: str, on: bool) -> None:
        jobs.set_enabled(jid, on)
        self.reload()
        self.changed.emit()

    def _remove_job(self, jid: str) -> None:
        jobs.remove(jid)
        self.reload()
        self.changed.emit()

    def open_tail(self, jid: str) -> None:
        """开「看跑到哪了」窗口。同一条任务只开一个，再点就把旧的提到前面。"""
        from ui.dialogs.job_log import JobLogDialog

        jid = str(jid or "")
        dlg = self._tails.get(jid)
        if dlg is not None:
            try:
                dlg.refresh()
                dlg.raise_()
                dlg.activateWindow()
                return
            except RuntimeError:               # 窗口已被销毁
                self._tails.pop(jid, None)
        dlg = JobLogDialog(jid, self, on_ask=self.ask_model.emit)
        dlg.setAttribute(Qt.WA_DeleteOnClose, True)
        dlg.destroyed.connect(lambda *_, k=jid: self._tails.pop(k, None))
        self._tails[jid] = dlg
        dlg.show()

    def _remove_flow(self, name: str) -> None:
        flows.delete(name)
        self.reload()
        self.changed.emit()
