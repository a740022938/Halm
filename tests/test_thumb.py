"""气泡附图的两处点击口径（第二轮待办 2.1 / 2.2）。

盯两件事：
1. 用户自己发的图（`_Thumb`）：双击只开**一个**系统看图窗口。
   坑在 QWidget 默认的 mouseDoubleClickEvent 会把双击再转成一次按下，
   而 `_Thumb` 的 mousePressEvent 本身就是「打开原图」——于是开两次。
2. 回传小图（`_BotThumb`）：文件被清掉时双击，失败原因要落到 tooltip 上，
   不能点了毫无反应。

跑法：venv\\Scripts\\python.exe tests\\test_thumb.py
"""
from __future__ import annotations

import os
import sys
import tempfile
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from PySide6.QtCore import QEvent, QPointF, Qt                       # noqa: E402
from PySide6.QtGui import QColor, QMouseEvent, QPainter, QPixmap    # noqa: E402
from PySide6.QtTest import QTest                                 # noqa: E402
from PySide6.QtWidgets import QApplication                       # noqa: E402

from core import artifacts                                        # noqa: E402
from ui.widgets import chat_view as CV                            # noqa: E402

app = QApplication.instance() or QApplication([])

PASS = FAIL = 0


def ok(cond, what: str) -> None:
    global PASS, FAIL
    if cond:
        PASS += 1
        print(f"  ok   {what}")
    else:
        FAIL += 1
        print(f"  FAIL {what}")


tmp = Path(tempfile.mkdtemp(prefix="thumb-test-"))

pm = QPixmap(320, 200)
pm.fill(QColor("#3366cc"))
p = QPainter(pm)
p.fillRect(0, 0, 160, 100, QColor("#cc3366"))
p.end()
img = tmp / "样图.png"
pm.save(str(img))

REAL = artifacts.open_file
opened: list[str] = []


def fake_open(path):
    opened.append(path)
    return True, ""


def fake_fail(path):
    opened.append(path)
    return False, "文件已不在：这张图被清掉了"


def dbl_click(w) -> None:
    """真机顺序：按下 → 双击事件 → 抬起。

    QTest.mouseDClick 偏偏先发双击再发按下（还漏一次按下），测不出真机行为，
    所以这里自己按事件顺序发——跟 tests\\test_preview.py 里产物卡那一段同一个口径。
    """
    QTest.mousePress(w, Qt.LeftButton)
    QApplication.sendEvent(w, QMouseEvent(
        QEvent.MouseButtonDblClick, QPointF(5, 5), QPointF(5, 5),
        Qt.LeftButton, Qt.LeftButton, Qt.NoModifier))
    QTest.mouseRelease(w, Qt.LeftButton)
    app.processEvents()


print("\n[1] 用户自己发的图：双击只开一个窗口")
artifacts.open_file = fake_open
opened.clear()
th = CV._Thumb(str(img))
th.resize(230, 150)
dbl_click(th)
ok(len(opened) == 1, f"双击只唤起一次系统看图，实际 {len(opened)} 次")
ok(opened[:1] == [str(img)], f"唤起的是这张原图：{opened[:1]}")

print("\n[2] 用户自己发的图：单击照旧能开（修双击别把单击弄丢）")
opened.clear()
QTest.mouseClick(th, Qt.LeftButton)
app.processEvents()
ok(len(opened) == 1, f"单击开一次，实际 {len(opened)} 次")

print("\n[3] 没有路径的占位图：点了什么都不发生，也不崩")
opened.clear()
dead = CV._Thumb("")
dbl_click(dead)
QTest.mouseClick(dead, Qt.LeftButton)
app.processEvents()
ok(not opened, "空路径不喊系统看图")
ok(dead.toolTip() == "（文件已不在）", f"占位图自己说明情况：{dead.toolTip()!r}")

print("\n[4] 回传小图：打开失败要把原因写进 tooltip")
artifacts.open_file = fake_fail
opened.clear()
bt = CV._BotThumb("")
bt.path = str(tmp / "已经被清掉.png")      # 模拟附件文件早被清空
bt.setToolTip("点开看原图")                # 干净起点：别拿构造时的占位文案冒充「写了原因」
bt.resize(230, 150)
dbl_click(bt)
ok(len(opened) == 1, f"双击试着开了一次，实际 {len(opened)} 次")
ok("文件已不在" in bt.toolTip(), f"失败原因落在 tooltip：{bt.toolTip()!r}")

print("\n[5] 回传小图：打开成功时别把 tooltip 改坏")
artifacts.open_file = fake_open
opened.clear()
bt2 = CV._BotThumb("")
bt2.path = str(img)
bt2.setToolTip("点开看原图")
before = bt2.toolTip()
dbl_click(bt2)
ok(len(opened) == 1, "双击开了一次")
ok(bt2.toolTip() == before, f"成功不动 tooltip：{bt2.toolTip()!r}")

print("\n[6] 回传小图：双击顺手掐掉单击预览的定时器")
bt3 = CV._BotThumb("")
bt3.path = str(img)
seen = []
bt3.preview_requested.connect(lambda *a: seen.append(a))
QTest.mousePress(bt3, Qt.LeftButton)          # 双击的第一下：定时器已经点着了
QApplication.sendEvent(bt3, QMouseEvent(
    QEvent.MouseButtonDblClick, QPointF(5, 5), QPointF(5, 5),
    Qt.LeftButton, Qt.LeftButton, Qt.NoModifier))
QTest.mouseRelease(bt3, Qt.LeftButton)
QTest.qWait(CV._BotThumb._click_wait() + 80)
ok(not seen, "双击之后不再补发预览（不会闪两次）")

artifacts.open_file = REAL

print(f"\n{'=' * 46}\n通过 {PASS} / 失败 {FAIL}\n{'=' * 46}")
sys.exit(1 if FAIL else 0)
