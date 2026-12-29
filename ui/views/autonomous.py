"""自治任务面板：长任务走到哪了、验收结论、产物清单。

数据来自 runtime 账（task dict），这里只显示：顶部状态 + 轮次/回炉，
下面是最近一轮验收的失败项，最后是产物路径。规划步骤仍走计划面板。
"""
from PySide6.QtCore import Signal
from PySide6.QtWidgets import QHBoxLayout, QLabel, QVBoxLayout, QWidget

from core.autonomous import task as taskmod
from ui.widgets import kit

_STATE_TEXT = {
    taskmod.IDLE: "待启动",
    taskmod.PLANNING: "规划中",
    taskmod.AWAITING: "等你确认验收标准",
    taskmod.RUNNING: "执行中",
    taskmod.CHECKING: "验收中",
    taskmod.REWORK: "回炉修复",
    taskmod.DONE: "验收通过",
    taskmod.BLOCKED: "已拦截",
    taskmod.STOPPED: "已停止",
    taskmod.FAILED: "异常终止",
}

# 状态 → 胶囊色。口径跟全篇一致：灰=没动、蓝=在跑、琥珀=要人看一眼、红=出事了。
# 「验收通过」用 read（蓝）而不是绿——绿在这个壳里专门留给「工具成功了」，
# 验收通过是结论，不是某一步的成功。
_TONE = {
    taskmod.IDLE: "muted",
    taskmod.PLANNING: "read",
    taskmod.AWAITING: "exec",
    taskmod.RUNNING: "read",
    taskmod.CHECKING: "read",
    taskmod.REWORK: "exec",
    taskmod.DONE: "read",
    taskmod.BLOCKED: "muted",
    taskmod.STOPPED: "muted",
    taskmod.FAILED: "danger",
}


class AutonomousPanel(QWidget):
    delete_requested = Signal()
    open_observer = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self._v = QVBoxLayout(self)
        self._v.setContentsMargins(2, 2, 2, 2)
        self._v.setSpacing(6)

        # 第一行：状态胶囊 + 轮次。以前是「🤖 执行中」一行、下面再一行「第 3 轮 · 回炉 1 次」，
        # 两行说的都是「走到哪了」，合成一行才叫一眼看完。
        top = kit.Band(spacing=8)
        self._state = kit.Chip("待启动", "muted")
        top.add(self._state)
        self._stats = QLabel("")
        self._stats.setObjectName("muted")
        top.add(self._stats)
        top.stretch()
        self._v.addWidget(top)

        self._report = QLabel("")
        self._report.setWordWrap(True)
        self._v.addWidget(self._report)

        self._bad = QLabel("")
        self._bad.setWordWrap(True)
        self._bad.setObjectName("planBad")
        self._v.addWidget(self._bad)

        self._arts = QLabel("")
        self._arts.setObjectName("muted")
        self._arts.setWordWrap(True)
        self._v.addWidget(self._arts)
        for _lb in (self._report, self._bad, self._arts):
            _lb.hide()          # 还没话说的时候不占位（空 QLabel 也有行高）

        self._watch_btn = kit.button("观察窗", "ghost")
        self._watch_btn.setToolTip("打开独立观察窗，看执行过程流水")
        self._watch_btn.clicked.connect(self.open_observer.emit)
        # 「停止并删除」是这一屏唯一会让你丢掉东西的按钮，红只给它一颗
        self._del_btn = kit.button("停止并删除", "danger")
        self._del_btn.setToolTip("停止当前自治任务并删掉这条账")
        self._del_btn.clicked.connect(self.delete_requested.emit)
        self._del_btn.setEnabled(False)
        bar = kit.Band(spacing=6)
        bar.add(self._watch_btn)
        bar.stretch()
        bar.add(self._del_btn)
        self._v.addWidget(bar)

        self._v.addStretch(1)

    def update_task(self, task: dict) -> None:
        if not task:
            self._state.set_text("待启动")
            self._state.set_tone("muted")
            self._stats.setText("")
            for lb in (self._report, self._bad, self._arts):
                self._say(lb, "")
            self._del_btn.setEnabled(False)
            return
        self._del_btn.setEnabled(True)

        state = task.get("state", taskmod.IDLE)
        self._state.set_text(_STATE_TEXT.get(state, state))
        self._state.set_tone(_TONE.get(state, "muted"))
        self._stats.setText(f"第 {task.get('round', 0)} 轮 · 回炉 {task.get('rework', 0)} 次")

        result = task.get("result", {})
        if not isinstance(result, dict):
            result = {}

        # 终态交付摘要：产物数 + 判据通过 / 未过；只取一行短摘，不堆长清单。
        report = result.get("report") or ""
        self._say(self._report, report if state in taskmod.TERMINAL else "")

        bad = result.get("bad") or []
        if bad:
            bad_lines = [f"· {b if isinstance(b, str) else str(b)}"
                         for b in bad[:5]]
            self._say(self._bad, "验收未过：\n" + "\n".join(bad_lines))
        else:
            self._say(self._bad, "")

        issues = task.get("acceptance_issues") or []
        issue_msgs = []
        for i in issues[:5]:
            if not isinstance(i, dict):
                continue
            issue_msgs.append(f"· {i.get('msg', '')}")
        if issue_msgs:
            self._say(self._arts, "验收标准问题：\n" + "\n".join(issue_msgs))
            return

        arts = task.get("artifacts") or []
        art_lines = []
        for a in arts[:5]:
            if not isinstance(a, dict):
                continue
            art_lines.append(f"· {a.get('path', '')}")
        self._say(self._arts, "产物：\n" + "\n".join(art_lines) if art_lines else "")

    @staticmethod
    def _say(label: QLabel, text: str) -> None:
        """空话就别留位置——一个空 QLabel 照样占一行高，攒三个就是一大段空气。"""
        label.setText(text)
        label.setVisible(bool(text))
