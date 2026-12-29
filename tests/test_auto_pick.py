"""未完成任务选择框 / 恢复核对框 / 通用确认框：行为与文案护栏。

为什么钉这个：这三个框替掉了两级系统框（`QInputDialog.getItem` 选一条 →
`QMessageBox.question` 问恢复还是删），以前最容易退回去的两件事：①「删除」一点
就删（没第二下确认）；②删完列表不刷新，人以为没删掉，再点一次删的还是同一条。

跑法：venv\\Scripts\\python.exe tests\\test_auto_pick.py
"""
from __future__ import annotations

import os
import sys
from pathlib import Path
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from PySide6.QtWidgets import QApplication, QLabel                # noqa: E402

from ui.dialogs import auto_pick, confirm                          # noqa: E402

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

TASKS = [
    {"id": "a20260101-120000-abcd", "title": "把 README 翻成英文", "goal": "把 README 翻成英文",
     "state": "running", "round": 3, "rework": 1, "updated": 1767225600},
    {"id": "a20260102-090000-efgh", "title": "整理下载夹", "goal": "整理下载夹并建索引",
     "state": "awaiting", "round": 1, "rework": 0, "updated": 1767225600},
]

print("— 选择框：一行一条，带元信息 —")
store = {"list": list(TASKS)}
dlg = auto_pick.TaskPickDialog(lambda: store["list"])
ok(len(dlg.rows) == 2, "两条任务都铺出来了", str(len(dlg.rows)))
texts = [w.text() for w in dlg.findChildren(QLabel)]
joined = " ".join(texts)
for kw in ("执行中", "第 3 轮", "回炉 1 次", "等你确认验收标准", "最后动于"):
    ok(kw in joined, f"元信息里有「{kw}」")
ok("＋ 新建自治任务" in dlg.new_btn.text(), "底部有「新建」", dlg.new_btn.text())
ok(dlg.new_btn.property("kitVariant") == "primary", "「新建」是主按钮")

print("— 继续 / 新建 / 取消 三种出口 —")
row = dlg.scroll.widget().findChildren(auto_pick.TaskRow)[0]
row.resume_btn.click()
ok(dlg.action == "resume" and dlg.tid == TASKS[0]["id"], "点「继续」带着 tid 接受",
   f"{dlg.action}/{dlg.tid}")
dg2 = auto_pick.TaskPickDialog(lambda: TASKS)
dg2.new_btn.click()
ok(dg2.action == "new" and dg2.tid == "", "点「新建」走新建分支")
dg_empty = auto_pick.TaskPickDialog(lambda: [])
ok(dg_empty.rows == [], "空列表也造得出来（不炸、不留空壳）")
empty_text = " ".join(w.text() for w in dg_empty.findChildren(QLabel))
ok("没有未完成的任务" in empty_text, "空列表给空状态文案", empty_text[:40])

print("— 删除要按两下 —")
deleted = []
dlg3 = auto_pick.TaskPickDialog(lambda: store["list"], on_delete=deleted.append)
row3 = dlg3.scroll.widget().findChildren(auto_pick.TaskRow)[0]
row3.del_btn.click()
ok(not deleted and row3.del_btn.text() == "确认删除",
   "第一下只变成「确认删除」，不真删", row3.del_btn.text())
with mock.patch("ui.dialogs.auto_pick.ask_confirm", return_value=False):
    row3.del_btn.click()
ok(not deleted, "第二下但确认框点了取消 → 也不删")
with mock.patch("ui.dialogs.auto_pick.ask_confirm", return_value=True):
    row3.del_btn.click()
ok(deleted == [TASKS[0]["id"]], "确认后交给调用方删", str(deleted))

print("— 删完就地刷新列表 —")
store["list"] = TASKS[1:]
dlg4 = auto_pick.TaskPickDialog(lambda: store["list"], on_delete=lambda tid: None)
ok(len(dlg4.rows) == 1, "重载后只剩一条", str(len(dlg4.rows)))
rows = dlg4.scroll.widget().findChildren(auto_pick.TaskRow)
ok(len(rows) == 1 and rows[0].tid == TASKS[1]["id"], "剩的是没删的那条")

print("— 恢复核对：产物在/缺、轮次、回炉 —")
task = {"id": "a1", "title": "整理下载夹", "state": "rework", "round": 4, "rework": 2}
check = {"present": [{"path": "a.md"}, {"path": "b.md"}],
         "missing": [{"path": "c.md", "reason": "文件不存在"}]}
rc = auto_pick.ResumeCheckDialog(task, check)
rc_text = " ".join(w.text() for w in rc.findChildren(QLabel))
for kw in ("回炉修复", "第 4 轮", "回炉 2 次", "2 个在", "1 个缺", "c.md", "文件不存在"):
    ok(kw in rc_text, f"核对框写了「{kw}」")
ok("不会重发初始目标" in rc_text, "写明不会重发初始目标")
ok(rc.go_btn.property("kitVariant") == "primary", "「接着推进」是主按钮")
ok(rc.later_btn.property("kitVariant") == "ghost", "「先挂起」是次按钮")

print("— 通用确认框 —")
cd = confirm.ConfirmDialog("删除这条账？", "整理下载夹\na20260102-090000-efgh",
                          ok_text="删除", danger=True,
                          note="只删任务账（不能撤销）；已产出的文件不动。")
ok(cd.ok_btn.property("kitVariant") == "danger", "危险确认的主按钮是 danger")
ok(cd.ok_btn.text() == "删除", "按钮文案自己写，不叫「确定」", cd.ok_btn.text())
ok("不能撤销" in " ".join(w.text() for w in cd.findChildren(QLabel)),
   "note 写清后果")
ok(cd.focusWidget() is cd.cancel_btn, "焦点在「取消」上（回车不该把东西删了）")
plain = confirm.ConfirmDialog("普通确认", "就这样？")
ok(plain.ok_btn.property("kitVariant") == "primary", "普通确认的主按钮是 primary")

cd.close(); plain.close(); dlg.close(); dg2.close(); dlg3.close(); dlg4.close()
rc.close()

print()
print(f"自治弹窗测试：{PASS} 通过 / {FAIL} 失败")
sys.exit(1 if FAIL else 0)
