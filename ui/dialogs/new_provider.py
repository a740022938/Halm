"""新建服务商：选一个预设当模板，填个名字就完事。

预设只是"起点"，建完还能在设置里逐项改——地址、模型、Key 都是普通字段。

S7o-20 换皮：这一框原来是全程序最后一块"原生态 Qt"——`QFormLayout` 撑页边、
`QDialogButtonBox` 摆按钮（那颗「创建」跟「取消」长得一模一样，主次不分，还是
Windows 自己的按钮高度）。现在换成：标题 `dlgTitle`、两行 `kit.FormRow`（标签定宽
132，跟设置页逐项对齐）、按钮两颗由 `kit.button` 出（创建 primary / 取消 ghost）、
页边取 `SPACE["xl"] / SPACE["lg"]`，跟小确认框那一族一致。
"""
import copy

from PySide6.QtWidgets import QComboBox, QDialog, QHBoxLayout, QLabel, QLineEdit, QVBoxLayout

from core import tokens
from core.infra import config
from ui.widgets import kit


class NewProviderDialog(QDialog):
    def __init__(self, existing: set, parent=None):
        super().__init__(parent)
        self.setWindowTitle("新建服务商")
        self.setMinimumWidth(460)
        self.existing = set(existing or ())

        v = QVBoxLayout(self)
        v.setContentsMargins(tokens.SPACE["xl"], tokens.SPACE["lg"],
                             tokens.SPACE["xl"], tokens.SPACE["lg"])
        v.setSpacing(tokens.SPACE["md"])

        title = QLabel("加一个服务商")
        title.setObjectName("dlgTitle")
        v.addWidget(title)

        self.preset = QComboBox()
        for key in ("deepseek", "openai", "ollama", "local", "custom"):
            p = config.PRESETS[key]
            self.preset.addItem(f"{p['label']}（{p['base_url'] or '自己填地址'}）", key)
        self.preset.currentIndexChanged.connect(self._sync_name)
        v.addWidget(kit.FormRow("模板", self.preset))

        self.name = QLineEdit()
        self.name.setPlaceholderText("英文小写，用作配置里的键名，如 kimi")
        v.addWidget(kit.FormRow("名字", self.name))

        tip = QLabel(
            "模板只帮你把地址和常用模型填好，建完可以在设置里逐项改。"
            "名字不能和已有的重复。"
        )
        tip.setObjectName("muted")
        tip.setWordWrap(True)
        v.addWidget(tip)

        row = QHBoxLayout()
        row.setSpacing(tokens.SPACE["sm"])
        row.addStretch(1)
        cancel = kit.button("取消", "ghost")
        cancel.clicked.connect(self.reject)
        row.addWidget(cancel)
        ok = kit.button("创建", "primary")      # 这一框唯一的主操作
        ok.clicked.connect(self._ok)
        row.addWidget(ok)
        v.addLayout(row)

        self._sync_name()

    def _sync_name(self) -> None:
        """名字跟模板走；这个名字已被占了就留空让人自己起，别自动加个 2 误导。"""
        key = self.preset.currentData()
        if key in self.existing:
            self.name.clear()
            self.name.setToolTip(f"「{key}」已经有了，换个名字")
        else:
            self.name.setText(key)
            self.name.setToolTip("")

    def _ok(self) -> None:
        name = self.name.text().strip()
        if not name:
            self.name.setFocus()
            return
        if name in self.existing:
            self.name.selectAll()
            self.name.setFocus()
            self.name.setToolTip("这个名字已经有了，换一个")
            return
        self.accept()

    def provider_name(self) -> str:
        return self.name.text().strip()

    def provider_data(self) -> dict:
        key = self.preset.currentData()
        data = copy.deepcopy(config.PRESETS[key])
        if key == "custom":
            data["label"] = self.provider_name()
        return data
