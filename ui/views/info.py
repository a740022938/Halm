"""运行信息面板：一眼看到「现在连的是谁、在哪干活、跑了多少」。

S7o-20 换皮：原先标签是正常前景色、值那列反倒全染成 muted —— 视觉上「模型 / 服务端」
这几个字是重点、真正要读的值是脚注，跟设置页 `kit.FormRow` 的口径正好反着。现在
标签走 `kitRowLabel`（12/灰），值走默认正文色（13/主色），值还能拖选复制
（贴服务端地址、工作目录的时候不用再翻设置）。
"""
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QFormLayout, QLabel, QVBoxLayout, QWidget

FIELDS = ("模型", "服务端", "工作目录", "认字", "消息", "Token", "上下文", "工具", "任务", "配色")


class InfoPanel(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        v = QVBoxLayout(self)
        v.setContentsMargins(2, 2, 2, 2)

        form = QFormLayout()
        form.setContentsMargins(0, 0, 0, 0)
        form.setHorizontalSpacing(10)
        form.setVerticalSpacing(6)

        self._vals = {}
        for key in FIELDS:
            name = QLabel(key)
            name.setObjectName("kitRowLabel")      # 标签是脚注
            lb = QLabel("-")
            lb.setWordWrap(True)
            lb.setTextInteractionFlags(Qt.TextSelectableByMouse)
            form.addRow(name, lb)                  # 值是正文
            self._vals[key] = lb

        v.addLayout(form)
        v.addStretch(1)

    def update_info(self, data: dict) -> None:
        for k, val in data.items():
            lb = self._vals.get(k)
            if lb is not None:
                lb.setText(str(val))
