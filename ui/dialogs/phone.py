"""手机连接对话框：二维码 + 地址（S7n-3 从 main_window 搬出）。

搬出来的理由和 n-1 那批一样：主窗只该管「装起来 + 收事件」。这一屏是「同一局域网
扫码进手机页」的一次性交代——二维码怎么画、库没装时说什么、地址怎么复制，都跟
窗口生命周期没关系，混在主窗里只会让人改别的功能时先翻过它。
"""
from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QApplication, QDialog, QLabel, QPushButton, QVBoxLayout,
)

from core.phone import netutil
from ui.widgets import kit


def show_phone(host) -> None:
    """手机连接对话框：二维码 + 地址，同一局域网扫码进入。"""
    dlg = QDialog(host)
    dlg.setWindowTitle("手机连接")
    lay = QVBoxLayout(dlg)
    url = host.phone_url
    png = netutil.qr_png_bytes(url)
    if png:
        from PySide6.QtGui import QPixmap
        pix = QPixmap()
        pix.loadFromData(png)
        img = QLabel()
        img.setPixmap(pix.scaled(220, 220))
        lay.addWidget(img, alignment=Qt.AlignCenter)
    else:
        lay.addWidget(QLabel("未装 qrcode 库，扫不了码，在手机浏览器手动打开下面地址"))
    link = QLabel(url)
    link.setWordWrap(True)
    lay.addWidget(link)
    note = QLabel("手机和电脑需连同一个 WiFi；地址带令牌，别发给别人")
    note.setWordWrap(True)
    lay.addWidget(note)
    copy = QPushButton("复制地址")
    copy.clicked.connect(lambda: QApplication.clipboard().setText(url))
    lay.addWidget(copy)
    kit.settle(dlg)          # 手机服务地址框也走同一套：先量完再显示，别闪（#49）
    dlg.exec()
