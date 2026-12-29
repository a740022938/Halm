"""复制成功的那一下：字要变色，而且要自己变回来。

用户的原话：「复制的时候，直接让字，变颜色」。所以验四件事：

1. QSS 里真有 `[flash="true"]` 这条规则，用的是成功色；
2. `QTextBrowser` 上打属性 → 生效 → 到点自己撤；
3. `QLabel`（对话里「你说的话」）走调色板这条路也生效、也自己撤；
4. 右键那颗「复制」绕过了我们的槽，从剪贴板这头也接得住（选中的就是它才闪）。

跑法：venv\\Scripts\\python.exe tests\\test_flash.py
"""
from __future__ import annotations

import os
import sys
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from PySide6.QtGui import QPalette, QTextCursor                  # noqa: E402
from PySide6.QtTest import QTest                                # noqa: E402
from PySide6.QtWidgets import (                                 # noqa: E402
    QApplication, QLabel, QTextBrowser)

from ui.theme import theme                                      # noqa: E402
from ui.widgets.chat_view import BotMessage                     # noqa: E402
from ui.widgets.flash import FLASH_MS, flash_copied             # noqa: E402

PASS = FAIL = 0


def ok(cond, what: str) -> None:
    global PASS, FAIL
    if cond:
        PASS += 1
        print(f"  ok   {what}")
    else:
        FAIL += 1
        print(f"  FAIL {what}")


def main() -> int:
    app = QApplication.instance() or QApplication([])          # noqa: F841
    theme.force("dark")
    theme.apply(app)
    good = theme.colors()["ok"]

    print("— QSS 里有这条规则 —")
    q = theme.qss()
    ok('QTextBrowser[flash="true"]' in q, "QTextBrowser 带 flash 属性的选择器在")
    ok(f"selection-color:{good}" in q, f"闪的是成功色 {good}")
    ok("selection-background-color" in q, "选中底色那条也还在（闪的时候底不动）")

    print("— QTextBrowser：打上就到点自己撤 —")
    tb = QTextBrowser()
    tb.resize(500, 200)
    tb.setPlainText("第一行要复制的文字\n第二行要复制的文字")
    tb.show()
    QTest.qWait(30)
    flash_copied(tb)
    ok(bool(tb.property("flash")), "打完属性立刻是 true")
    QTest.qWait(FLASH_MS + 200)
    ok(not tb.property("flash"), f"{FLASH_MS}ms 后自己回到 false")

    print("— QLabel：调色板这条路也生效 —")
    lab = QLabel("这是 QLabel 里可拖选的一段话")
    before = lab.palette().color(QPalette.ColorRole.HighlightedText).name()
    flash_copied(lab)
    now = lab.palette().color(QPalette.ColorRole.HighlightedText).name()
    ok(now == good, f"选中字变成 {good}")
    ok(now != before, "和原来的颜色不一样（否则等于没闪）")
    QTest.qWait(FLASH_MS + 200)
    back = lab.palette().color(QPalette.ColorRole.HighlightedText).name()
    ok(back == before, f"到点还原成 {before}")

    print("— 右键复制：从剪贴板这头接住 —")
    bm = BotMessage()
    bm.resize(520, 260)
    bm.show()
    bm.set_md("第一段要复制的文字\n第二段要复制的文字", theme.colors())
    QTest.qWait(30)
    cur = bm.textCursor()
    cur.setPosition(0)
    cur.setPosition(6, QTextCursor.KeepAnchor)
    bm.setTextCursor(cur)
    picked = bm.textCursor().selectedText()
    app.clipboard().setText(picked.replace("\u2029", "\n"))
    QTest.qWait(60)
    ok(bool(bm.property("flash")), "选中的正是被复制的那段 → 闪了")

    bm.setProperty("flash", False)
    app.clipboard().setText("完全不相干的一段字")
    QTest.qWait(60)
    ok(not bm.property("flash"), "剪贴板变了但不是这段 → 不闪（不能瞎给成功信号）")

    print("— 连着复制两次：只有最后一班收尾 —")
    lab2 = QLabel("再复制一次")
    flash_copied(lab2, ms=200)
    gen1 = lab2._flash_gen
    flash_copied(lab2, ms=200)
    ok(lab2._flash_gen == gen1 + 1, "代数往上走，旧的收尾会被认出来是过期的")
    QTest.qWait(400)
    ok(lab2.palette().color(QPalette.ColorRole.HighlightedText).name()
       != theme.colors()["ok"], "最后仍然还原了，没有卡在成功色上")

    print(f"\n复制反馈测试 {PASS + FAIL}/{PASS + FAIL}，通过 {PASS}，失败 {FAIL}")
    return 1 if FAIL else 0


if __name__ == "__main__":
    sys.exit(main())
