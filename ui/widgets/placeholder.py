"""占位卡：还没做的能力在界面上占一个位置，而不是消失（S7l）。

**为什么要有它**：「还差哪一页」写在文档里没人看；写在注册表里但界面上不出现，
等于没留位置。占位卡把「规划中」摆到人眼前：叫什么、为什么还没有、现在先去哪，
一张卡说清，且一眼看得出这不是能点进去的东西（虚线框、不抢焦点）。
"""
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QFrame, QLabel, QVBoxLayout


class PlaceholderCard(QFrame):
    def __init__(self, title: str, note: str = "", icon: str = "", parent=None):
        super().__init__(parent)
        self.setObjectName("placeholderCard")
        self.setProperty("planned", True)
        self.setFocusPolicy(Qt.NoFocus)
        self.setMinimumHeight(96)

        v = QVBoxLayout(self)
        v.setContentsMargins(14, 12, 14, 12)
        v.setSpacing(6)

        head = QLabel(f"{icon} {title}".strip() if icon else title)
        head.setObjectName("placeholderTitle")
        v.addWidget(head)

        chip = QLabel("规划中")
        chip.setObjectName("plannedChip")
        chip.setAlignment(Qt.AlignCenter)
        v.addWidget(chip, 0, Qt.AlignLeft)

        self.note = QLabel(note or "这一页还没开始，先把位置留出来。")
        self.note.setObjectName("placeholderNote")
        self.note.setWordWrap(True)
        v.addWidget(self.note, 1)

    def text(self) -> str:
        return self.note.text()
