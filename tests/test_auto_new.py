"""新建自治任务对话框护栏：空目标按不下去、说明齐、取消是空串。

为什么钉这个：这个框以前是 `QInputDialog.getMultiLineText`——一个没有任何提示的
空框。改版之后最容易悄悄退回去的两件事：① placeholder 被换成「请输入目标」；
② 空目标也能按「开始」（白起一个空任务，账上多一条废记录）。

跑法：venv\\Scripts\\python.exe tests\\test_auto_new.py
"""
from __future__ import annotations

import os
import sys
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from PySide6.QtCore import Qt                                       # noqa: E402
from PySide6.QtTest import QTest                                    # noqa: E402
from PySide6.QtWidgets import QApplication, QLabel                  # noqa: E402

from ui.dialogs import auto_new                                     # noqa: E402

PASS = FAIL = 0


def ok(cond, what, extra=""):
    global PASS, FAIL
    if cond:
        PASS += 1
        print(f"  ok   {what}")
    else:
        FAIL += 1
        print(f"  !!   {what}   {extra}")


print("— 对话框本身 —")
app = QApplication.instance() or QApplication([])
dlg = auto_new.NewAutonomousDialog()
ok(dlg.windowTitle() == "新建自治任务", "标题是「新建自治任务」")
ok(dlg.isModal(), "是模态窗（不让人在背后接着点）")

print("— 说清楚填什么 —")
ph = dlg.edit.placeholderText()
ok("比如" in ph, "placeholder 给的是例子，不是「请输入目标」", ph[:20])
ok("算完成" in ph, "placeholder 点明「写到什么算完成」", ph[-16:])
ok(dlg.edit.minimumHeight() >= 100, "目标框够高（≥100），能写两三行",
   str(dlg.edit.minimumHeight()))

print("— 说清楚它会做什么 —")
desc = [w.text() for w in dlg.findChildren(QLabel) if w.objectName() == "cardDesc"]
ok(len(desc) == 3, "三段「它会做什么」都在", str(len(desc)))
joined = " ".join(desc)
for kw in ("拆步骤", "动手", "验收", "回炉"):
    ok(kw in joined, f"步骤说明里写了「{kw}」")

print("— 说清楚边界在哪 —")
tips = " ".join(w.text() for w in dlg.findChildren(QLabel))
ok("工作目录" in tips, "写了产物落在哪（工作目录/任务号）")
ok("停止并删除" in tips, "写了随时能停")
ok("恢复" in tips, "写了关掉再开能恢复")

print("— 空目标按不下去 —")
ok(not dlg.ok_btn.isEnabled(), "一开始「开始」是灰的")
ok(dlg.ok_btn.property("kitVariant") == "primary", "「开始」是主按钮（强调色）")
dlg.edit.setPlainText("   \n  ")
ok(not dlg.ok_btn.isEnabled(), "只敲了空格回车，仍然是灰的")
dlg.edit.setPlainText("把 README 翻成英文，跑到冒烟全绿")
ok(dlg.ok_btn.isEnabled(), "写了目标就亮了")
ok(dlg.goal() == "把 README 翻成英文，跑到冒烟全绿", "取出来的目标去过首尾空白")

print("— Ctrl+Enter 开工 / Enter 只是换行 —")
dlg.edit.setFocus()
QTest.keyClick(dlg.edit, Qt.Key_Return, Qt.ControlModifier)
ok(dlg.result() == 1, "Ctrl+Enter 直接接受", str(dlg.result()))

dlg2 = auto_new.NewAutonomousDialog()
dlg2.edit.setPlainText("一")
dlg2.edit.setFocus()
before = dlg2.edit.toPlainText()
QTest.keyClick(dlg2.edit, Qt.Key_Return)
ok(dlg2.result() == 0 and len(dlg2.edit.toPlainText()) > len(before),
   "光按 Enter 只换行，不提交", repr(dlg2.edit.toPlainText()))

print("— 取消是空串，不是 None —")
cancelled = auto_new.NewAutonomousDialog()
cancelled.edit.setPlainText("写了但点了取消")
cancelled.cancel_btn.click()
ok(cancelled.result() == 0 and cancelled.goal() == "写了但点了取消",
   "取消后对话框没接受（调用方用 result 判，不靠 goal 是否为空）")

print()
print(f"新建自治任务测试：{PASS} 通过 / {FAIL} 失败")
sys.exit(1 if FAIL else 0)
