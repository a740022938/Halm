"""确认验收标准的护栏：空行按不下去、三类判据各出各的字段、取消就是停。

为什么钉这个：这一屏最容易「看着能用、其实在骗人」——填了空命令也放人按开始
（等于没有验收标准，跑起来必然回炉到触顶），或者三类判据全塞成一个 `cmd` 字段
（`file` 类的 path 就丢了）。core 的 critic 认三类，界面必须照它填。

跑法：venv\\Scripts\\python.exe tests\\test_auto_accept.py
"""
from __future__ import annotations

import os
import sys
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from PySide6.QtWidgets import QApplication, QLabel                  # noqa: E402

from ui.dialogs import auto_accept                                  # noqa: E402

PASS = FAIL = 0


def ok(cond, what, extra=""):
    global PASS, FAIL
    if cond:
        PASS += 1
        print(f"  ok   {what}")
    else:
        FAIL += 1
        print(f"  !!   {what}   {extra}")


app = QApplication.instance() or QApplication([])

TASK = {"title": "把 README 翻成英文",
        "plan": [{"text": "读一遍 README，列出要翻的段"},
                 {"text": "逐段翻译，写 README.en.md"},
                 {"text": "跑冒烟测试"}]}

print("— 先看计划，再定判据 —")
dlg = auto_accept.AcceptanceDialog(TASK)
texts = " ".join(w.text() for w in dlg.findChildren(QLabel))
ok("读一遍 README" in texts, "摊开了它的计划", texts[:40])
ok("不放宽" in texts, "点明回炉不放宽")
ok("默认一条测试判据", len(dlg.rows) == 1
   and dlg.rows[0].kind.currentData() == "tests")
ok("默认命令是 pytest", dlg.rows[0].value.text() == "python -m pytest -q",
   dlg.rows[0].value.text())

print("— 三类判据各出各的字段 —")
dlg.add_row(kind="file", value="docs\\README.en.md")
d = dlg.acceptance()
ok(len(d) == 2, "两条都在", str(len(d)))
ok(d[1].get("kind") == "file" and d[1].get("path") == "docs\\README.en.md",
   "file 判据写进 path，不是 cmd", str(d[1]))
ok("cmd" not in d[1], "file 判据不带空的 cmd")
ok(d[0].get("kind") == "tests" and d[0].get("cmd") == "python -m pytest -q",
   "tests 判据带 cmd")
ok(d[0].get("timeout") == 120, "默认超时 120 秒")
ok(d[0].get("note"), "每条都带 note（写清是谁定的）")

print("— expect 只对测试类出现 —")
row_file = dlg.rows[1]
ok(row_file.expect.isHidden(), "file 行的「必须含」藏起来")
row_file.kind.setCurrentIndex(0)      # 切回「测试跑通」
ok(not row_file.expect.isHidden(), "切回测试类，「必须含」露出来")
row_file.value.setText("python -m pytest -q")
row_file.expect.setText("passed")
d = dlg.acceptance()
ok(d[1].get("expect") == "passed", "填了就带上 expect", str(d[1]))

print("— 空着一条就不让人按 —")
row_file.value.setText("   ")
dlg._sync()
ok(not dlg.ok_btn.isEnabled(), "有空行 →「就这样跑」灰着")
ok("第 2 条" in dlg.warn.text(), "灰着时指出是哪一条", dlg.warn.text())
row_file.value.setText("python -m pytest -q")
dlg._sync()
ok(dlg.ok_btn.isEnabled(), "补上就亮")
ok(dlg.ok_btn.property("kitVariant") == "primary", "「就这样跑」是主按钮")

print("— 加减行 —")
before = len(dlg.rows)
dlg.add_btn.click()
ok(len(dlg.rows) == before + 1, "「再加一条」真加了一行")
dlg._sync()
ok(not dlg.ok_btn.isEnabled(), "新加的空行照样拦住")
dlg.rows[-1].del_btn.click()
ok(len(dlg.rows) == before, "× 去掉那一行")
last = dlg.rows[0]
dlg.rows[1].del_btn.click()
ok(len(dlg.rows) == 1, "至少留一条：最后一条删不掉")
last.value.clear()
dlg._sync()
ok(not dlg.ok_btn.isEnabled(), "唯一一条空着也按不下去")

print("— 取消 = 停掉任务（不是偷偷用默认值跑）—")
dlg2 = auto_accept.AcceptanceDialog(TASK)
dlg2.cancel_btn.click()
ok(dlg2.result() == 0, "取消是 rejected，调用方据此停任务", str(dlg2.result()))
ok("停下" in dlg2.cancel_btn.text(), "按钮文案写明会停下", dlg2.cancel_btn.text())

print("— 任务还没有计划时也不崩 —")
dlg3 = auto_accept.AcceptanceDialog({})
ok(len(dlg3.rows) == 1, "没有计划也能定标准", str(len(dlg3.rows)))

for w in (dlg, dlg2, dlg3):
    w.close()

print()
print(f"验收标准框测试：{PASS} 通过 / {FAIL} 失败")
sys.exit(1 if FAIL else 0)
