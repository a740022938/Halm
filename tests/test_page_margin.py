"""页边护栏：中栏正文左右留白必须相等，输入框必须和正文同一条页边。

为什么钉这个：滚动条是按需出现的，一出现就吃掉右边 10px。原来列宽取
「viewport - 8」，于是滚动条一露头，正文左 24 / 右 34，输入框还比正文宽 10px：
整块内容看着偏左，右下角多探出一截——单看谁都合理，并排看就是「页边发歪」。

修法只有一句：滚动条吃掉的那 10px，从右内距里扣回来。列宽吃满 viewport，
右内距 = PAD - 滚动条宽，于是正文左右恒等、滚动条进出一动不动，
输入框那一条列宽也改成吃满，两边自然对齐。

跑法：venv\\Scripts\\python.exe tests\\test_page_margin.py
"""
from __future__ import annotations

import os
import sys
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from PySide6.QtCore import QPoint, Qt                     # noqa: E402
from PySide6.QtTest import QTest                         # noqa: E402
from PySide6.QtWidgets import QApplication               # noqa: E402

from ui.shell.main_window import MainWindow              # noqa: E402
from ui.widgets.chat_view import ChatView                # noqa: E402

PASS = FAIL = 0


def ok(cond, what, extra=""):
    global PASS, FAIL
    if cond:
        PASS += 1
        print(f"  ok   {what}")
    else:
        FAIL += 1
        print(f"  !!   {what}   {extra}")


SHORT = "短回复，不出滚动条。"
LONG = "\n\n".join(
    f"第 {i} 段：凑长度的正文，用来把滚动条撑出来，顺便看看右边页边有没有被顶歪。"
    for i in range(1, 40))


def gaps(w):
    """(正文左, 正文右, 滚动条宽, 列宽, viewport 宽) —— 全部含滚动条。"""
    chat = w.chat
    sb = chat.verticalScrollBar()
    sbw = sb.width() if sb.maximum() > sb.minimum() else 0
    m = chat._v.contentsMargins()
    return m.left(), m.right() + sbw, sbw, chat._col.width(), chat.viewport().width()


def edges(w):
    """(中栏原点x, 正文左边界x, 输入列左半径x, 输入列右半径x, 面板宽)。"""
    chat = w.chat
    base = chat.mapTo(w, QPoint(0, 0)).x()
    panel = chat.width()
    b = w._bcol
    bx = b.mapTo(w, QPoint(0, 0)).x()
    bc = b.layout().contentsMargins()
    return base, base + chat._v.contentsMargins().left(), bx + bc.left(), bx + b.width() - bc.right(), panel


def main() -> int:
    app = QApplication.instance() or QApplication([])
    w = MainWindow()
    w.setAttribute(Qt.WA_DontShowOnScreen, True)   # 不弹到屏幕上，但要有真实几何
    w.show()
    w.resize(1360, 940)
    w.split.setSizes([220, 760, 380])
    QTest.qWait(150)

    print("— 短内容：没有滚动条 —")
    chat = w.chat
    chat.reset()
    chat.append_user("量页边")
    chat.append_delta(SHORT)
    chat.close_message()
    QTest.qWait(300)
    l, r, sbw, cw, vw = gaps(w)
    ok(sbw == 0, "短内容不占滚动条", sbw)
    ok(l == ChatView.PAD and r == ChatView.PAD, f"正文左右留白相等（{l} / {r}）")
    ok(cw == vw, f"列宽吃满 viewport（{cw} / {vw}）")

    print("— 长内容：滚动条露头 —")
    chat.reset()
    chat.append_user("量页边")
    chat.append_delta(LONG)
    chat.close_message()
    QTest.qWait(400)
    l2, r2, sbw2, cw2, vw2 = gaps(w)
    ok(sbw2 > 0, "长内容把滚动条撑出来", sbw2)
    ok(l2 == ChatView.PAD and r2 == ChatView.PAD,
       f"滚动条进来后左右仍相等（{l2} / {r2}，右含 {sbw2}px 滚动条）")
    ok(cw2 == vw2, f"列宽仍吃满 viewport（{cw2} / {vw2}）")
    print("— 列宽吃满 viewport，正文宽度靠内距补 —")
    content = lambda w_: w_.chat._col.width() - w_.chat._v.contentsMargins().left() \
        - w_.chat._v.contentsMargins().right()
    ok(content(w) == cw - ChatView.PAD * 2, "滚动条进出，正文实际宽度不变")

    print("— 输入框与正文同一条页边 —")
    base, tx, cl, cr, panel = edges(w)
    ok(cl - tx == 0, f"输入列左边界 = 正文左边界（差 {cl - tx}px）")
    ok(panel - (cr - base) == ChatView.PAD,
       f"输入列右边界 = 正文右边界（右边距 {panel - (cr - base)}px，含滚动条）")
    ok(w._bcol.width() == ChatView.MAX_COL or w._bcol.width() == panel,
       f"输入列宽与正文列同一口径（{w._bcol.width()}）")

    print("— 宽窗口照旧封顶 —")
    w.resize(1900, 900)
    QTest.qWait(250)
    ok(w.chat._col.width() <= ChatView.MAX_COL, f"正文列不超过 {ChatView.MAX_COL}")
    ok(w._bcol.width() <= ChatView.MAX_COL, f"输入列不超过 {ChatView.MAX_COL}")

    print(f"\n页边护栏：{PASS} 通过 / {FAIL} 失败")
    w.close()                 # 探针线程跟着窗口收，别在退出时撞「信号源没了」
    QTest.qWait(60)
    return 0 if FAIL == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
