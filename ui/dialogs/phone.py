"""手机连接对话框：二维码 + 地址 + 有效期（S7n-3 从 main_window 搬出）。

搬出来的理由和 n-1 那批一样：主窗只该管「装起来 + 收事件」。这一屏是「同一局域网
扫码进手机页」的一次性交代——二维码怎么画、库没装时说什么、地址怎么复制，都跟
窗口生命周期没关系，混在主窗里只会让人改别的功能时先翻过它。

**有效期（#58）**：以前 cookie 写死 12 小时，把链接存成书签的人第二天必撞
「链接未授权或已失效」，还得回电脑重扫一次。现在时长摆在弹窗里让人选，并且
**当场就生效**（改配置 → 同时改内存里的 TTL 与后面发出去的 Max-Age），
不必重启壳。改的是「新发的票活多久」；手上那张旧票照票上的账算，想立刻换就重扫。
"""
from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QApplication, QComboBox, QDialog, QLabel, QPushButton, QSpinBox, QVBoxLayout,
)

from core.infra import config
from core.phone import netutil
from core.phone.server import COOKIE_HOURS_DEFAULT, cookie_hours
from ui.widgets import kit

# 下拉里的几档：常见需求点到就走，特殊时长走「自定义」。
# 0 = 不过期（不是「0 小时」——这个 0 是哨兵值，文案必须写清）。
HOUR_CHOICES = [
    ("12 小时", 12),
    ("24 小时", 24),
    ("7 天", 24 * 7),
    ("30 天", 24 * 30),
    ("不过期", 0),
    ("自定义…", -1),
]


def _hours_text(hours: int) -> str:
    """有效期的人话：这一句要直接告诉人「什么时候得重扫」。"""
    if hours == 0:
        return "这张链接长期有效，不过期（什么时候想换就重扫一次）"
    if hours % 24 == 0:
        return f"这张链接 {hours // 24} 天后要重扫"
    return f"这张链接 {hours} 小时后要重扫"


def _apply_hours(host, hours: int) -> int:
    """写进配置并让在跑的服务当场改口径；返回实际生效的小时数。"""
    srv = getattr(host, "phone_server", None)
    if srv is not None and hasattr(srv, "set_cookie_hours"):
        real = srv.set_cookie_hours(hours)
    else:
        real = cookie_hours({"cookie_hours": hours})
    cfg = config.load()
    phone = dict(cfg.get("phone") or {})
    phone["cookie_hours"] = real
    cfg["phone"] = phone
    config.save(cfg)
    return real


def show_phone(host) -> None:
    """手机连接对话框：二维码 + 地址 + 有效期，同一局域网扫码进入。"""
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

    # ── 有效期：这张链接能用到什么时候（#58）──
    srv = getattr(host, "phone_server", None)
    cur = int(getattr(srv, "cookie_hours", 0) or 0)
    if not cur:
        cur = cookie_hours(config.load().get("phone") or {})
    life = QLabel(_hours_text(cur))
    life.setWordWrap(True)
    lay.addWidget(life)

    box = QComboBox()
    for label, hours in HOUR_CHOICES:
        box.addItem(label, hours)
    hit = next((i for i, (_l, h) in enumerate(HOUR_CHOICES) if h == cur), -1)
    if hit >= 0:
        box.setCurrentIndex(hit)
    else:
        box.setCurrentIndex(len(HOUR_CHOICES) - 1)      # 不在几档里 → 停在「自定义…」
    spin = QSpinBox(dlg)     # 先给爹：setVisible 时还没爹会闪无名小窗（S9-6 护栏）
    spin.setRange(1, 24 * 365 * 10)
    spin.setSuffix(" 小时")
    spin.setValue(cur or COOKIE_HOURS_DEFAULT)
    spin.setVisible(hit < 0)
    lay.addWidget(box)
    lay.addWidget(spin)

    def _picked(_idx=None):
        hours = box.currentData()
        spin.setVisible(hours == -1)
        if hours == -1:
            return                    # 等人在微调框里定下来
        real = _apply_hours(host, hours)
        life.setText(_hours_text(real))

    def _spun(_v=None):
        if box.currentData() != -1:
            return
        real = _apply_hours(host, int(spin.value()))
        life.setText(_hours_text(real))

    box.currentIndexChanged.connect(_picked)
    spin.valueChanged.connect(_spun)

    copy = QPushButton("复制地址")
    copy.clicked.connect(lambda: QApplication.clipboard().setText(url))
    lay.addWidget(copy)
    kit.exec_modal(dlg)      # 手机服务地址框也走同一套：先量完再显示，别闪（#49）
