"""通用确认框：替掉 `QMessageBox`。

`QMessageBox` 在这套界面里是块补丁——Windows 原生灰框，白底黑字，跟深色卡墙
并排像两个程序。更要紧的是它没法表达「这是危险操作」的视觉区别：删除和继续
在系统框里都是同一个「是/否」。

三种长相：

- 普通确认：取消（ghost）+ 确认（primary）；
- 危险确认：`danger=True`，主按钮换成红字，且中文案自己写（「删除」而不是「确定」）；
- 传 `note`：底下补一行灰字，写清楚后果（「只清任务账，文件还在盘上」）。
"""
from __future__ import annotations

from PySide6.QtWidgets import QDialog, QHBoxLayout, QLabel, QVBoxLayout

from core import tokens
from ui.widgets import kit


class ConfirmDialog(QDialog):
    def __init__(self, title: str, text: str, ok_text: str = "确定",
                 cancel_text: str = "取消", danger: bool = False,
                 note: str = "", parent=None):
        super().__init__(parent)
        self.setWindowTitle(title)
        self.setModal(True)
        self.setMinimumWidth(420)

        v = QVBoxLayout(self)
        v.setContentsMargins(tokens.SPACE["xl"], tokens.SPACE["lg"],
                             tokens.SPACE["xl"], tokens.SPACE["lg"])
        v.setSpacing(tokens.SPACE["md"])

        head = QLabel(title)
        head.setObjectName("dlgTitle")
        v.addWidget(head)

        body = QLabel(text)
        body.setObjectName("kitRowLabel")
        body.setWordWrap(True)
        v.addWidget(body)

        if note:
            sub = QLabel(note)
            sub.setObjectName("muted")
            sub.setWordWrap(True)
            v.addWidget(sub)

        foot = QHBoxLayout()
        foot.setSpacing(tokens.SPACE["sm"])
        foot.addStretch(1)
        self.cancel_btn = kit.button(cancel_text, "ghost")
        self.cancel_btn.clicked.connect(self.reject)
        foot.addWidget(self.cancel_btn)
        self.ok_btn = kit.button(ok_text, "danger" if danger else "primary")
        self.ok_btn.clicked.connect(self.accept)
        foot.addWidget(self.ok_btn)
        v.addLayout(foot)

        # 焦点给「取消」：确认框默认不该让人一路回车就把东西删了。
        self.cancel_btn.setFocus()


def ask_confirm(title: str, text: str, ok_text: str = "确定",
                cancel_text: str = "取消", danger: bool = False,
                note: str = "", parent=None) -> bool:
    """弹确认框，返回是否确认。"""
    dlg = ConfirmDialog(title, text, ok_text, cancel_text, danger, note, parent)
    # 显示前把布局量完，别让确认框先闪一个窄条（#49）
    kit.settle(dlg)
    return dlg.exec() == QDialog.Accepted
