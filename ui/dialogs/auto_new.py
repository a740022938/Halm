"""新建自治任务：只要一个目标，剩下的它自己来。

这一刀之前是 `QInputDialog.getMultiLineText`——一个裸输入框，标题「你想让它独立
完成什么目标？」，没有示例、没有说明、没有护栏提示。用户第一次点「自治」，看到
的就是一个不知道填什么的空框。

说清楚三件事，人才敢按下去：

1. **填什么**：placeholder 给一个真实可用的例子，不是「请输入目标」；
2. **它自己会做什么**：拆步骤 → 动手 → 自己跑验收 → 没过回炉，直到通过或撞护栏；
3. **边界在哪**：产物只落在「工作目录/<任务号>/」，碰不到别的目录；随时能停；
   客户端关掉再打开能恢复。

没有「最多几轮」「超时多久」这类复选框：`Runtime.start()` 现在只吃 `goal` 和
`session_id`，护栏值在 core 里是常量。界面先摆一排假开关，等于骗人。
"""
from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtGui import QKeyEvent
from PySide6.QtWidgets import (
    QDialog, QHBoxLayout, QLabel, QPlainTextEdit, QVBoxLayout, QWidget,
)

from core import tokens
from ui.widgets import kit

PLACEHOLDER = (
    "比如：把 E:\\AI\\工具箱Pro 的 README 全部翻成英文，再跑一遍冒烟测试，全绿为止。\n"
    "目标写得越像「做到什么算完成」，它越少跑偏。"
)

STEPS = (
    ("1", "拆步骤、写计划", "计划会同步到右侧「计划」面板，改不了但看得到。"),
    ("2", "按计划动手", "每一步用了什么工具、读写了哪个文件，中栏实时可见。"),
    ("3", "自己跑验收", "没过就回炉重来（带上一轮的失败原因），直到通过或撞护栏停下。"),
)


class GoalEdit(QPlainTextEdit):
    """目标输入框：Enter 换行，Ctrl+Enter 直接开工。

    多行目标里换行是常事，所以不能像单行输入那样「Enter 就提交」；
    但让人非得去够鼠标点按钮也不合适，Ctrl+Enter 补上这一手。
    """

    def __init__(self, parent=None):
        super().__init__(parent)
        self.on_submit = None

    def keyPressEvent(self, e: QKeyEvent) -> None:      # noqa: N802 (Qt 命名)
        if (e.key() in (Qt.Key_Return, Qt.Key_Enter)
                and e.modifiers() & Qt.ControlModifier):
            if self.on_submit:
                self.on_submit()
            return
        super().keyPressEvent(e)


class NewAutonomousDialog(QDialog):
    """「新建自治任务」对话框。取目标用 `goal()`，取消返回空串。"""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("新建自治任务")
        self.setMinimumWidth(620)
        self.setModal(True)

        v = QVBoxLayout(self)
        v.setContentsMargins(tokens.SPACE["xl"], tokens.SPACE["lg"],
                             tokens.SPACE["xl"], tokens.SPACE["lg"])
        v.setSpacing(tokens.SPACE["md"])

        title = QLabel("新建自治任务")
        title.setObjectName("dlgTitle")
        v.addWidget(title)

        sub = QLabel("给它一个目标，它自己拆步骤、动手、跑验收；没过就回炉，"
                     "直到通过或撞护栏停下。")
        sub.setObjectName("muted")
        sub.setWordWrap(True)
        v.addWidget(sub)

        self.edit = GoalEdit()
        self.edit.setPlaceholderText(PLACEHOLDER)
        self.edit.setFixedHeight(120)         # 三行示例 + 两行自己写，够了；再高就空旷
        self.edit.textChanged.connect(self._sync_ok)
        self.edit.on_submit = self._ok
        v.addWidget(self.edit)

        steps = kit.Card("它会做什么")
        for num, head, why in STEPS:
            row = QWidget()
            row.setObjectName("kitPlain")
            h = QHBoxLayout(row)
            h.setContentsMargins(0, 0, 0, 0)
            h.setSpacing(tokens.SPACE["sm"])
            chip = kit.Chip(num, tone="muted")
            chip.setFixedWidth(22)
            h.addWidget(chip, 0, Qt.AlignTop)
            text = QLabel(f"{head} —— {why}")
            text.setObjectName("cardDesc")
            text.setWordWrap(True)
            h.addWidget(text, 1)
            steps.add(row)
        v.addWidget(steps)

        tip = QLabel("产物只落在「工作目录/任务号/」，碰不到别的目录；"
                     "随时可以「停止并删除」；客户端关掉再打开，能从原会话恢复。")
        tip.setObjectName("muted")
        tip.setWordWrap(True)
        v.addWidget(tip)

        foot = QHBoxLayout()
        foot.setSpacing(tokens.SPACE["sm"])
        hint = QLabel("Ctrl+Enter 开工")
        hint.setObjectName("muted")
        foot.addWidget(hint)
        foot.addStretch(1)
        self.cancel_btn = kit.button("取消", "ghost")
        self.cancel_btn.clicked.connect(self.reject)
        foot.addWidget(self.cancel_btn)
        self.ok_btn = kit.button("开始", "primary")
        self.ok_btn.clicked.connect(self._ok)
        foot.addWidget(self.ok_btn)
        v.addLayout(foot)

        self._sync_ok()
        self.edit.setFocus()

    def _sync_ok(self) -> None:
        """目标空着就不让人按「开始」——按下去只会白起一个空任务。"""
        self.ok_btn.setEnabled(bool(self.edit.toPlainText().strip()))

    def _ok(self) -> None:
        if self.edit.toPlainText().strip():
            self.accept()

    def goal(self) -> str:
        return self.edit.toPlainText().strip()


def ask_goal(parent=None) -> str:
    """弹窗取目标。取消或空目标返回空串，调用方按「什么都没发生」处理。"""
    dlg = NewAutonomousDialog(parent)
    if kit.exec_modal(dlg) != QDialog.Accepted:
        return ""
    return dlg.goal()
