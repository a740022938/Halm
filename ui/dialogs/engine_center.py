"""引擎中心：把「外部服务怎么叫起来」从插件页独立出来。

第七十几刀把「起引擎」从程序里拆出去以后，挂上来的是一台台桌面启动器
（`ui/widgets/launch_bar.py`）。它一直摆在第三方插件页的最上面——那是个误会：
插件是「Agent 多一双手」，启动器是「把别人的服务叫起来」，两件事挤在一页，
上半截是进程开关、下半截是工具权限，谁都不完整。

这一页只管启动器：装了哪些、起没起、起完把端点切给谁。插件页留一颗按钮进来。
"""

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QDialog, QHBoxLayout, QLabel, QVBoxLayout

from core import tokens
from ui.widgets import kit
from ui.widgets.launch_bar import LauncherBar


class EngineCenter(QDialog):
    """引擎与启动器。`on_switch` 原样往下传：那颗「切过去」只改设置里的下拉。"""

    def __init__(self, cfg: dict, parent=None, on_switch=None):
        super().__init__(parent)
        self.setWindowTitle("引擎与启动器")
        self.setMinimumSize(760, 320)
        self.resize(860, 380)
        self.cfg = cfg
        self.bar = LauncherBar(cfg, self, on_switch=on_switch)

        root = QVBoxLayout(self)
        # S7o-20：页边跟设置、插件管理、任务日志这一族大窗一致（12），
        # 标题走 dlgTitle。原先是 16 页边 + `pageTitle`——那个 objectName 在
        # theme.py 里根本没有规则，标题一直悄悄掉回 13px 默认档。
        root.setContentsMargins(tokens.SPACE["md"], tokens.SPACE["md"],
                                tokens.SPACE["md"], tokens.SPACE["md"])
        root.setSpacing(tokens.SPACE["md"])

        title = QLabel("引擎与启动器")
        title.setObjectName("dlgTitle")
        root.addWidget(title)
        note = QLabel("这里管的是「这个程序之外」的进程：本机模型、外部服务。"
                      "点「启动」只是交给系统去跑，程序不等它的输出；"
                      "起没起来看那颗点——配了探活地址就每 2 秒问一次 /health。"
                      "起完要换端点，点「切过去」只改设置里那个下拉，点保存才真生效。")
        note.setObjectName("muted")
        note.setWordWrap(True)
        root.addWidget(note)

        # 不再套一层 kit.Card：启动器那块自己就是 QFrame#panel（自带标题行和说明），
        # 外面再包一张卡就是框里套框，两个圆角还差 4px。
        root.addWidget(self.bar)

        root.addStretch(1)
        foot = QHBoxLayout()
        foot.addStretch(1)
        close = kit.button("关闭", "ghost")
        close.clicked.connect(self.accept)
        foot.addWidget(close)
        root.addLayout(foot)

    def shutdown(self) -> None:
        """探活线程还在跑就被析构的话，Qt 会把整个进程带走。"""
        self.bar.shutdown()

    def closeEvent(self, e) -> None:          # noqa: N802
        self.shutdown()
        super().closeEvent(e)


def open_engine_center(cfg: dict, parent=None, on_switch=None) -> "EngineCenter":
    """开一页，别模态：起完引擎还得回来看顶栏那盏灯。"""
    dlg = EngineCenter(cfg, parent, on_switch=on_switch)
    dlg.setAttribute(Qt.WA_DeleteOnClose, True)
    dlg.show()
    return dlg


__all__ = ["EngineCenter", "open_engine_center"]
