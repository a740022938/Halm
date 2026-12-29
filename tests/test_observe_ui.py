"""观测页的护栏：数字算得对、新的在上、错的那轮看得出、空账不自称「0 轮正常」。

钉四件事：

1. **数卡不是四块装饰**：轮次 / 平均耗时 / 失败率 / token 各自从 summary 算，
   失败率的分母是「调用次数」不是「轮次」——写成轮次就会显示成 100%。
2. **新的在上**。账是追加写的，页面要倒着铺；顺铺的话人永远在翻最后一屏。
3. **出错的那一轮必须一眼看出来**：胶囊「出错」+ 下面一行错因。只染个色不够，
   错因才是下一句要问的东西。
4. **空账要有话说**：一轮都没跑过时说「跑完一轮这里就多一行」，
   不是三块空白让人以为坏了。

跑法：venv\\Scripts\\python.exe tests\\test_observe_ui.py
"""
from __future__ import annotations

import os
import sys
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from PySide6.QtWidgets import (                       # noqa: E402
    QApplication, QLabel, QPlainTextEdit, QToolButton,
)

from ui.views import observe                                 # noqa: E402
from ui.widgets import kit                                   # noqa: E402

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

T0 = 1798560000.0
METRICS = [
    {"ts": T0, "sid": "s1", "turn_id": "t1", "steps": 3, "tool_calls": 4,
     "tool_fails": 0, "prompt": 1000, "completion": 200, "elapsed": 8.4,
     "model": "qwen4", "error": ""},
    {"ts": T0 + 60, "sid": "s1", "turn_id": "t2", "steps": 5, "tool_calls": 4,
     "tool_fails": 2, "prompt": 2000, "completion": 400, "elapsed": 10.6,
     "model": "qwen4", "error": "RuntimeError: 炸了"},
]
SUMMARY = {"turns": 2, "tool_calls": 8, "tool_fails": 2, "avg_elapsed": 9.5,
           "prompt": 3000, "completion": 600, "errors": 3, "written": 2}
ERRORS = [{"ts": T0 + 60, "code": "HALM-E-4f2a91c3", "where": "tool.run_shell",
           "detail": "kind=timeout", "sid": "s1", "turn_id": "t2"}]
SLOW = [{"name": "run_shell", "elapsed": 12.3, "ok": False},
        {"name": "read_file", "elapsed": 0.4, "ok": True}]


def feed(page):
    page.reload()


def names(layout):
    out = []
    for i in range(layout.count()):
        w = layout.itemAt(i).widget()
        if w is not None:
            out.append(w)
    return out


print("— 小格式化 —")
ok(observe._num(1234) == "1,234", "_num 带千分位", observe._num(1234))
ok(observe._secs(0.42) == "0.4s", "一秒以下留一位", observe._secs(0.42))
ok(observe._secs(123.4) == "123s", "一分钟以上取整", observe._secs(123.4))
ok(observe._fit("a" * 40, 10) == "aaaaaaaaa…", "长文本截断加省略号")
ok(observe._when("坏的") == "—", "坏时间戳给短横")

print("— 数卡从 summary 算 —")
state = {"summary": dict(SUMMARY), "metrics": list(METRICS), "errors": list(ERRORS)}
page = observe.ObservePage(load=lambda: state, slow=lambda: SLOW)
feed(page)
ok(page._stats["turns"].num.text() == "2", "轮次", page._stats["turns"].num.text())
ok(page._stats["avg"].num.text() == "9.5s", "平均耗时", page._stats["avg"].num.text())
ok(page._stats["fail"].num.text() == "25%", "失败率分母是调用次数（2/8）",
   page._stats["fail"].num.text())
ok(page._stats["token"].num.text() == "3,600", "token 是提问加回答",
   page._stats["token"].num.text())
ok("2 次失败" in page._stats["fail"].cap.text(), "失败数写进说明",
   page._stats["fail"].cap.text())
ok(len(page._stats["avg"]._spark) == 2, "耗时折线按轮数给点",
   str(page._stats["avg"]._spark))

print("— 最近几轮：新的在上 —")
rows = names(page._turns)
ok(len(rows) == 2, "两轮两行", f"{len(rows)} 行")
ok(rows[0].data["turn_id"] == "t2", "最新那轮排第一", rows[0].data["turn_id"])
ok(rows[1].data["turn_id"] == "t1", "旧的在下")
bad = rows[0]
labels = [w.text() for w in bad.findChildren(QLabel)]
ok(any("炸了" in t for t in labels), "出错那一轮把错因写出来", str(labels))
chips = [w.text() for w in bad.findChildren(kit.Chip)]
ok("出错" in chips, "出错那一轮挂「出错」胶囊", str(chips))
good_chips = [w.text() for w in rows[1].findChildren(kit.Chip)]
ok("跑完" in good_chips, "跑完那一轮挂「跑完」", str(good_chips))
ok(not any("炸了" in w.text() for w in rows[1].findChildren(QLabel)),
   "跑完那轮不带错因")

print("— 出错的地方 —")
errs = names(page._errs)
ok(len(errs) == 1, "一条错误一行", f"{len(errs)} 行")
eb = errs[0]
ok(isinstance(eb, observe.ErrRow), "是 ErrRow", eb.__class__.__name__)
ok(any("HALM-E-4f2a91c3" in w.text() for w in eb.findChildren(QLabel)),
   "码写在行首")
got = []
row2 = observe.ErrRow(ERRORS[0], on_find=got.append)
btn = [w for w in row2.findChildren(QToolButton) if w.text() == "翻"]
ok(bool(btn), "「翻」按钮在", str(btn))
if btn:
    btn[0].click()
ok(got == ["HALM-E-4f2a91c3"], "点「翻」把码交给上层", str(got))

print("— 慢在哪 —")
slows = names(page._slows)
ok(len(slows) == 2, "两步两行", f"{len(slows)} 行")
ok(slows[0].data["name"] == "run_shell", "最慢的排第一", slows[0].data["name"])
ok(slows[0].data["elapsed"] == 12.3, "耗时带过来")

print("— 空账不自称正常 —")
empty = observe.ObservePage(load=lambda: {"summary": {}, "metrics": [], "errors": []},
                            slow=lambda: [])
empty.reload()
for box, where in ((empty._turns, "轮次"), (empty._errs, "错误"), (empty._slows, "慢步")):
    ws = names(box)
    hit = [w for w in ws if isinstance(w, kit.EmptyState)]
    ok(bool(hit), f"{where}空着时给空态", str([w.__class__.__name__ for w in ws]))
ok("还没跑完一轮" in empty.scope.text(), "页头说清是「还没跑完一轮」",
   empty.scope.text())
ok(empty._stats["fail"].num.text() == "—", "没调过工具时失败率不是 0%",
   empty._stats["fail"].num.text())

print("— 账没变就不重画 —")
before = [id(w) for w in names(page._turns)]
page._auto()
after = [id(w) for w in names(page._turns)]
ok(before == after, "同一份账不重建行（滚动位置不会被顶掉）")
state["metrics"].append(dict(METRICS[1], ts=T0 + 120, turn_id="t3"))
feed(page)
ok(len(names(page._turns)) == 3, "真多一轮就重画", str(len(names(page._turns))))
ok(names(page._turns)[0].data["turn_id"] == "t3", "新的一轮照样排在最上面")

print("— 翻码框 —")
found = {"code": "HALM-E-4f2a91c3", "where": "tool.run_shell", "known": True,
         "hits": [ERRORS[0]], "lines": ["[error] tool.run_shell —— kind=timeout"]}
dlg = observe.FindDialog(found)
texts = [w.text() for w in dlg.findChildren(QLabel)]
ok(any("tool.run_shell" in t for t in texts), "写出这个码的出处", str(texts[:3]))
body = " ".join(w.toPlainText() for w in dlg.findChildren(QPlainTextEdit))
ok("tool.run_shell" in body, "日志原文进文本框", body[:60])
dlg2 = observe.FindDialog({"code": "HALM-E-00000000", "where": "", "known": False,
                           "hits": [], "lines": []})
ok(any("不认识" in w.text() for w in dlg2.findChildren(QLabel)),
   "不认识的码直说不是本程序发的")

print("— 自动刷新只在看得见时转 —")
ok(not page._timer.isActive(), "没显示时不转")
page.show()
QApplication.processEvents()
ok(page._timer.isActive(), "显示后转起来")
page.live.setChecked(False)
page._sync_timer()
ok(not page._timer.isActive(), "取消勾选就停（不白扫盘）")
page.hide()

print("— 出窗 —")
win = observe.open_observe(None, load=lambda: {"summary": SUMMARY, "metrics": METRICS,
                                               "errors": ERRORS}, slow=lambda: SLOW)
ok(win.windowTitle().startswith("Halm"), "窗口标题带壳名", win.windowTitle())
ok(win._page.__class__.__name__ == "ObservePage", "窗口里是观测页")

for w in (page, empty, dlg, dlg2, win):
    w.close()

print()
print(f"观测页测试：{PASS} 通过 / {FAIL} 失败")
sys.exit(1 if FAIL else 0)
