"""计划面板：本轮任务的步骤与进度。

数据来自模型调 update_plan —— 内核把它的返回值拆成 events.PLAN 发过来，
这里只负责显示：顶部一行进度，下面一步一行，正在做的那步高亮。

第七十五刀把话改成人话：原来写「1/3 完成 · 正在做：xxx」，读的人得先把两个数
对一遍；现在直接说「第 2 步 / 共 3 步 · 打包成 归档.zip」。符号也配了图例行，
○◐● 这排东西没人天生认得。
"""
from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import QLabel, QVBoxLayout, QWidget

from ui.theme import theme
from ui.widgets import kit

MARK = {"todo": "○", "doing": "◐", "done": "●", "skip": "–"}


class PlanPanel(QWidget):
    # 步骤变了：外面拿这个把这块的高度收到刚好放下，别留一屏空白
    changed = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self._v = QVBoxLayout(self)
        self._v.setContentsMargins(2, 2, 2, 2)
        self._v.setSpacing(4)

        # 空状态只说一句：窄栏里五行废话会把真正要看的任务列表挤下去。
        # 也刻意不做成虚线卡——第七十六刀定过：空计划只占一行，绝不压一屏空白。
        self._empty_box = QLabel("▤  三步以上的任务，步骤会列在这儿。")
        self._empty_box.setObjectName("planEmpty")
        self._empty_box.setWordWrap(True)
        self._empty = self._empty_box      # 老名字留着：外面有地方读它
        self._v.addWidget(self._empty_box)

        self._head = QLabel("")
        self._head.setObjectName("planHead")
        self._head.setWordWrap(True)
        self._head.hide()
        self._v.addWidget(self._head)

        # 细进度条：数字由上面那行话说，条子只管「还剩多少」的一眼感。
        self.bar = kit.Progress(0.0)
        self.bar.hide()
        self._v.addWidget(self.bar)

        # 图例：○◐● 这排符号本身没人看得懂，摆一行小字说明白。
        # 只在真有步骤时出现——空的时候多一行解释等于多一行噪音。
        # 顶上留 8px：它跟在「↳ 说明」后面时，靠 4px 的行距分不开，看着像说明的续行。
        self._legend = QLabel("○ 待  ·  ◐ 在做  ·  ● 完  ·  – 跳过")
        self._legend.setObjectName("muted")
        self._legend.setWordWrap(True)
        self._legend.setContentsMargins(0, 8, 0, 0)
        self._legend.hide()
        self._v.addWidget(self._legend)

        self._v.addStretch(1)

        self._rows = []          # 步骤与说明的标签，清空时一起删
        self._progress = ""      # 给面板徽标用的 "1/3"
        self._steps = []         # 最近一次 set_steps 收到的原始步骤
        self._p_raw = ""         # 上面那行的原文（切主题要按它重画）
        self._note = ""

    def restyle(self) -> None:
        """主题一换，状态点的颜色得按新配色重画一遍。

        行里的色是写死在富文本 HTML 里的（QSS 够不着），不重画就会留着旧主题的
        浅色点——浅底上几颗白点，等于看不见。
        """
        self.set_steps(self._steps, self._p_raw, self._note)

    def has_steps(self) -> bool:
        """现在有没有步骤。

        右栏收着的时候要靠这个判断「计划已经出来了，要不要自己让出地方」——
        光看徽标不行：徽标是"1/3"，空计划也长得出来。
        """
        return bool(self._steps)

    def set_steps(self, steps: list, progress: str = "", note: str = "") -> None:
        """steps: [{"text": str, "state": "todo"|"doing"|"done"|"skip"}]"""
        steps = steps or []
        self._steps = steps
        self._p_raw = progress
        self._note = note
        for lb in self._rows:
            lb.setParent(None)
            lb.deleteLater()
        self._rows = []

        self._empty_box.setVisible(not steps)
        self._head.setVisible(bool(steps))
        self._legend.setVisible(bool(steps))
        self.bar.setVisible(bool(steps))

        if not steps:
            self._progress = ""
            self.bar.set_value(0.0)
            self.changed.emit()
            return

        total = len(steps)
        done = sum(1 for s in steps if s.get("state") in ("done", "skip"))
        doing = next((s for s in steps if s.get("state") == "doing"), None)
        self.bar.set_value(done / total)

        self._progress = (progress or f"{done}/{total}").split(" ")[0]
        # 「1/3 完成 · 正在做：xxx」是账本写法，读的人得先把两个数对一遍。
        # 换成人话：说清「现在在做第几步、这一步要干什么」。
        if doing:
            idx = steps.index(doing) + 1
            line = f"第 {idx} 步 / 共 {total} 步 · {doing.get('text', '')}"
        elif done >= total:
            line = f"{total} 步全做完了"
        else:
            line = f"已做 {done} 步 / 共 {total} 步"
        self._head.setText(line)

        # 步骤插在图例**之前**：图例是这摞行的小尾巴，跑到最后一行下面才对
        c = theme.colors()
        dot = {"done": c.get("ok"), "skip": c.get("muted"),
               "doing": c.get("accent"), "todo": c.get("dot_idle")}
        for st in steps:
            state = st.get("state", "todo")
            mark = MARK.get(state, "○")
            # 状态点跟正文放进同一个表格的两格，而不是一串 `●&nbsp;&nbsp;文字`：
            # 窄栏里步骤描述几乎都要折行，串成一行的话第二行会顶到最左边、
            # 跑到圆点底下去（真机上看着像另一条步骤）。两格之后折行落在文字这一列，
            # 跟第一行对齐，扫下来是一条竖线。
            lb = QLabel(f'<table cellspacing="0" cellpadding="0"><tr>'
                        f'<td valign="top" style="color:{dot.get(state, c.get("muted"))}">'
                        f'{mark}&nbsp;</td>'
                        f'<td valign="top">{st.get("text", "")}</td></tr></table>')
            lb.setTextFormat(Qt.RichText)
            lb.setWordWrap(True)
            lb.setObjectName({
                "done": "planDone",
                "skip": "planDone",
                "doing": "planDoing",
            }.get(state, "planItem"))
            self._v.insertWidget(self._v.indexOf(self._legend), lb)
            self._rows.append(lb)

        if note:
            n = QLabel(f"↳ {note}")
            n.setObjectName("planNote")
            n.setWordWrap(True)
            self._v.insertWidget(self._v.indexOf(self._legend), n)
            self._rows.append(n)

        self.changed.emit()

    def progress_text(self) -> str:
        return self._progress

    def clear(self) -> None:
        self.set_steps([])
