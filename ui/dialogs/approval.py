"""危险操作确认框：单独成文件，界面和截图脚本共用同一套构造。

不用 QMessageBox 而自建 QDialog，是为了把命令原文用等宽字体完整摆在正文里，
宽度和留白可控。默认焦点落在「拒绝」，手滑按回车的后果是不放行。

S7o-20 换皮：原先这里是"半新半旧"——正文、说明、按钮都在 kit 口径里，标题却是
一行内联的 14px/600（14 不在锁定的字阶上），页边也是 18/16/18/14 这种手填的四个数。
现在统一成小确认框那一族：页边取 `SPACE["xl"] / SPACE["lg"]`（24/16，跟
ConfirmDialog、新建自治、选任务、验收框一组），标题走 `QLabel#dlgTitle`（15/600），
两颗按钮由 `kit.button` 出（ghost / primary），跟别的框一样高、一样圆角。
"""
import json

from PySide6.QtGui import QFont
from PySide6.QtWidgets import (
    QDialog, QHBoxLayout, QLabel, QPlainTextEdit, QVBoxLayout,
)

from core import tokens
from ui.widgets import kit


class ApprovalDialog(QDialog):
    def __init__(self, parent, name: str, args: dict):
        super().__init__(parent)
        self.allowed = False
        self.setWindowTitle("需要你确认")
        self.setModal(True)
        self.setMinimumWidth(560)

        args = args or {}
        cmd = args.get("command") or args.get("cmd") or ""
        # 目录授权弹窗：正文只摆目录路径，按钮文案跟着动作走
        grant_path = args.get("path") if args.get("action") in ("grant", "revoke") else ""
        is_grant = bool(grant_path)

        v = QVBoxLayout(self)
        v.setContentsMargins(tokens.SPACE["xl"], tokens.SPACE["lg"],
                             tokens.SPACE["xl"], tokens.SPACE["lg"])
        v.setSpacing(tokens.SPACE["md"])

        # 标题走 dlgTitle（15/600）。句子结尾不再带冒号——冒号属于表单标签，
        # 标题这一行要说清「这是个什么框」，同一族的其它框都是名词短语。
        if is_grant:
            if args.get("action") == "grant":
                title = "是否临时放行这个目录"
            else:
                title = "是否移除这个目录的临时放行"
        elif cmd:
            title = "要在本机执行命令"
        else:
            title = f"要执行危险工具 · {name}"
        # 说明那句话原样留着：它写的是「按下去会发生什么」，属于行为契约，不顺手改。
        tip_text = "默认选「拒绝」，直接回车不会放行。选拒绝后它会收到理由并另想办法。"

        head = QLabel(title)
        head.setObjectName("dlgTitle")
        head.setWordWrap(True)
        v.addWidget(head)

        body = grant_path or cmd or json.dumps(args, ensure_ascii=False, indent=2)
        self.text = QPlainTextEdit(body)
        self.text.setReadOnly(True)
        self.text.setFont(QFont("Consolas", 10))
        self.text.setFixedHeight(min(170, 22 * (body.count("\n") + 2) + 16))
        v.addWidget(self.text)

        tip = QLabel(tip_text)
        tip.setObjectName("muted")
        tip.setWordWrap(True)
        v.addWidget(tip)

        row = QHBoxLayout()
        row.setSpacing(tokens.SPACE["sm"])
        row.addStretch(1)
        deny = kit.button("拒绝", "ghost")
        deny.clicked.connect(self.reject)
        row.addWidget(deny)
        allow = kit.button("允许执行" if not is_grant else
                           ("放行" if args.get("action") == "grant" else "移除"),
                           "primary")
        # 全局按钮已经统一成幽灵灰了；这一颗是「放行」——不能和「拒绝」长得一样
        allow.clicked.connect(self._allow)
        row.addWidget(allow)
        v.addLayout(row)

        deny.setDefault(True)       # 回车 = 拒绝
        deny.setFocus()

    def _allow(self) -> None:
        self.allowed = True
        self.accept()


def build(parent, name: str, args: dict) -> ApprovalDialog:
    return ApprovalDialog(parent, name, args)
