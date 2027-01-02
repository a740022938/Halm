"""下载页（S10）：壳里的下载队列页 + 那份「跟下载器说话」的客户端。

**这一刀最容易错的地方，不是界面，是口径。** FreeDL 那边 `size` / `speed` 有时是数字、
有时是它自己排好版的 `"1.2 GB"` / `"3.4 MB/s"`；历史里字段叫 `bytes`、时间叫 `time`、
而且有一批 GBK 时代写坏的标题（一长串 `�`）。三样都照原样往界面上一摆，就成了
「1.2 GB」变空、「204.7 MB」变空、标题变乱码——用户看到的是这页不靠谱。

所以这里守住四件事（**全打桩，不碰真服务、不下真文件**；真机验证在施工日志里）：

    1. 客户端口径：大小/速度两种形态都吃得下，`/s` 只补一次，时间戳两种都认；
    2. 坏标题回退：`标题 > 文件名 > 链接`，坏的那一段往后排，别把乱码推到人眼前；
    3. 队列快照：排序（跑着→排队→暂停→失败→完成→取消）、计数、没起时不报错；
    4. 页面对齐：按 id 建行/更新/删行、各状态的按钮、失败那行红着、进度条到 1.0。

跑法：& .\\venv\\Scripts\\python.exe -X utf8 tests\\test_downloads_page.py
"""
import os
import sys
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from PySide6.QtWidgets import QApplication, QPushButton  # noqa: E402
from PySide6.QtCore import Qt                # noqa: E402
from PySide6.QtTest import QTest             # noqa: E402

app = QApplication([])

from core import freedl                      # noqa: E402
from ui.views import downloads as dl         # noqa: E402

checks = []


def chk(name, ok, detail=""):
    checks.append(bool(ok))
    print(("  OK  " if ok else "  FAIL") + f" {name}" + (f" — {detail}" if detail else ""))


# ---- 打桩：本测试一律不走网络 ----
REAL = {n: getattr(freedl, n) for n in
        ("snapshot", "history", "add", "action", "clear_done", "open_path", "ensure", "ping")}
CALLS = []


def fake_snapshot():
    return dict(STUB_SNAP)


STUB_SNAP = {"ok": True, "why": "", "jobs": [], "counts": {}, "running": 0,
             "waiting": 0, "dir": r"C:\Users\me\Desktop"}
freedl.snapshot = fake_snapshot
freedl.history = lambda q="": [
    {"at": "2026-12-28 07:56", "title": "Qwen3-0.6B-UD-IQ1_S.gguf",
     "file": r"E:\AI\m\Qwen3-0.6B-UD-IQ1_S.gguf", "size_text": "204.7 MB"},
    {"at": "2026-12-28 07:30", "title": "https://www.youtube.com/watch?v=x",
     "file": "", "size_text": "0 B"},
]
freedl.add = lambda urls, opts=None: (CALLS.append(("add", list(urls), dict(opts or {}))),
                                      {"ok": True, "ids": ["a1"], "skipped": [], "invalid": []})[1]
freedl.action = lambda jid, verb: (CALLS.append(("action", jid, verb)), {"ok": True})[1]
freedl.clear_done = lambda: (CALLS.append(("clear",)), {"ok": True, "removed": 2})[1]
freedl.open_path = lambda p="": (CALLS.append(("open", p)), {"ok": True})[1]
freedl.ensure = lambda timeout=40.0: (True, "")


def settle(ms: int = 4000) -> None:
    """等页面自己的后台活儿跑完（S10-9 后动作都在 `_Work` 线程里）。

    UI 线程只画、联网全在后台——所以断言前得把事件泵起来，等线程回来。
    """
    import time
    t0 = time.time()
    while time.time() - t0 < ms / 1000.0:
        app.processEvents()
        if not page._works:
            break
        QTest.qWait(10)
    app.processEvents()


# ---- 1. 客户端口径 ----
print("— 客户端口径：大小、速度、时间 —")
chk("0 字节念得出来", freedl.human_size(0) == "0 B", freedl.human_size(0))
chk("204.7 MB 算得对", freedl.human_size(214643392) == "204.7 MB", freedl.human_size(214643392))
chk("已经是字符串的原样用", freedl._size_text("1.2 GB") == "1.2 GB", freedl._size_text("1.2 GB"))
chk("数字才换算", freedl._size_text(1048576) == "1.0 MB", freedl._size_text(1048576))
chk("空值给空串", freedl._size_text(None) == "")

j = freedl._job({"id": "1", "status": "running", "speed": 1048576, "size": "12.3 MB",
                 "percent": 42.5, "title": "t", "url": "u"})
chk("数字速度变成「1.0 MB/s」", j["speed_text"] == "1.0 MB/s", j["speed_text"])
j = freedl._job({"id": "1", "status": "running", "speed": "3.4 MB/s", "size": "12.3 MB"})
chk("服务端排好版的速度不再补第二个 /s", j["speed_text"] == "3.4 MB/s", j["speed_text"])
chk("服务端排好版的大小原样", j["size_text"] == "12.3 MB", j["size_text"])

chk("2 分 05 秒", freedl.mmss(125) == "2:05", freedl.mmss(125))
chk("过一小时按 h:mm:ss", freedl.mmss(3661) == "1:01:01", freedl.mmss(3661))
chk("状态字都翻成中文",
    [freedl.st_label(s) for s in ("queued", "running", "paused", "done", "error", "canceled")]
    == ["排队", "跑着", "暂停", "完成", "失败", "取消"])
chk("不认识的状态不吞掉", freedl.st_label("weird") == "weird", freedl.st_label("weird"))

# ---- 2. 坏标题回退 ----
print("— 坏标题回退：别把乱码推到人眼前 —")
bad = "Muse Video 2 \ufffd\ufffd\ufffd 增强"
chk("坏标题让位给文件名", freedl._name(bad, "Muse Video 2.mp4", "http://u") == "Muse Video 2.mp4",
    freedl._name(bad, "Muse Video 2.mp4", "http://u"))
chk("文件名也坏就让位给链接",
    freedl._name(bad, "Muse \ufffd.mp4", "http://u") == "http://u")
chk("全坏时仍给一个（残缺胜于空行）", freedl._name(bad, "") == bad, freedl._name(bad, ""))
chk("干净的标题排第一", freedl._name("好标题", "f.mp4") == "好标题")
h = freedl._job({"id": "2", "status": "done", "title": bad,
                 "file": r"C:\Users\me\Desktop\ok.mp4"})
chk("队列标题也走回退", h["title"] == "ok.mp4", h["title"])
h = freedl._job({"id": "2", "status": "done", "title": "t",
                 "file": "C:\\Users\\\ufffd\ufffd\\a.mp4"})
chk("坏的路径宁可空着（不然点「打开」会打空", h["file"] == "", h["file"])

# ---- 3. 快照：排序 / 计数 / 没起 ----
print("— 快照：排序、计数、没起 —")
STUB_SNAP = {"ok": True, "why": "", "dir": r"C:\d", "counts": {}, "running": 0, "waiting": 0,
             "jobs": [freedl._job({"id": "d1", "status": "done", "title": "d"}),
                      freedl._job({"id": "q1", "status": "queued", "title": "q"}),
                      freedl._job({"id": "r1", "status": "running", "title": "r"}),
                      freedl._job({"id": "c1", "status": "canceled", "title": "c"}),
                      freedl._job({"id": "e1", "status": "error", "title": "e"}),
                      freedl._job({"id": "p1", "status": "paused", "title": "p"})]}
# 真 snapshot 排序（把打桩的 _req 换成假回执，别的逻辑都走真的）
REAL_REQ = freedl._req
freedl._req = lambda path, query=None, body=None, timeout=30: {"jobs": [
    {"id": "d1", "status": "done"}, {"id": "q1", "status": "queued"},
    {"id": "r1", "status": "running"}, {"id": "c1", "status": "canceled"},
    {"id": "e1", "status": "error"}, {"id": "p1", "status": "paused"}]}
REAL_AVAIL = freedl.available
freedl.available = lambda: True
snap = REAL["snapshot"]()
chk("跑着的排最前", snap["jobs"][0]["id"] == "r1", [j["id"] for j in snap["jobs"]])
chk("取消的排最后", snap["jobs"][-1]["id"] == "c1", [j["id"] for j in snap["jobs"]])
chk("计数用中文键", snap["counts"].get("跑着") == 1 and snap["counts"].get("失败") == 1,
    snap["counts"])
chk("在跑 / 排队+暂停 分得开", snap["running"] == 1 and snap["waiting"] == 2,
    (snap["running"], snap["waiting"]))

freedl.available = lambda: False
snap = REAL["snapshot"]()
chk("服务没起不报错，只说「没起」", snap["ok"] is False and "没起" in snap["why"], snap["why"])
chk("没起时队列空着、不炸", snap["jobs"] == [])

freedl._req = REAL_REQ
freedl.available = lambda: True
freedl._req = lambda path, query=None, body=None, timeout=30: {"history": [
    {"title": "a.gguf", "file": r"E:\a.gguf", "bytes": 214643392, "time": "2026-12-28 07:56"},
    {"title": "坏 \ufffd", "file": r"E:\b.mp4", "bytes": 0, "time": "2026-12-27 01:00"}]}
hist = REAL["history"]()
chk("历史时间字段叫 time", hist[0]["at"] == "2026-12-28 07:56", hist[0]["at"])
chk("历史大小字段叫 bytes", hist[0]["size_text"] == "204.7 MB", hist[0]["size_text"])
chk("历史标题也回退到文件名", hist[1]["title"] == "b.mp4", hist[1]["title"])
freedl._req = REAL_REQ
freedl.available = REAL_AVAIL

print("— 报错口径：空链接、怪动作 —")
for fn, args, word in ((REAL["add"], ([],), "链接"),
                       (REAL["action"], ("id", "fly"), "pause")):
    try:
        fn(*args)
        chk(f"{word} 拦住了", False)
    except ValueError as e:
        chk(f"{word} 拦住了", word in str(e), str(e))

# ---- 4. 页面：对齐 / 按钮 / 颜色 ----
print("— 页面：按 id 建行、按状态给按钮 —")
STUB_SNAP = {"ok": True, "why": "", "dir": r"C:\d", "jobs": [], "counts": {},
             "running": 0, "waiting": 0}
page = dl.DownloadsPage()
page.poll.set_visible(False)
page.poll.stop()
page.poll.wait(2000)

snap_empty = dict(STUB_SNAP)
page._paint(snap_empty)
chk("空队列不留行", len(page._rows) == 0)
chk("空队列把空态摆出来", page.empty.isVisibleTo(page))
chk("顶上一句话念得清", "在跑" in page.head.text(), page.head.text())
chk("服务在跑就不摆「起」按钮", page.boot_btn.isVisibleTo(page) is False)
chk("灯是「read」不是告警", page.dot.property("tone") == "read", page.dot.property("tone"))

snap_down = {"ok": False, "why": "下载器没起", "dir": "", "jobs": [], "counts": {},
             "running": 0, "waiting": 0}
page._paint(snap_down)
chk("没起时顶上照实说", "没起" in page.head.text(), page.head.text())
chk("没起时把「起」按钮拿出来", page.boot_btn.isVisibleTo(page) is True)
chk("没起时灯变告警", page.dot.property("tone") == "warn", page.dot.property("tone"))
chk("没起时一句话转红（state=bad）", page.head.property("state") == "bad",
    page.head.property("state"))

jobs = [freedl._job({"id": "r1", "status": "running", "percent": 50.0,
                     "title": "跑着的那条", "speed": 1048576, "eta": 125}),
        freedl._job({"id": "p1", "status": "paused", "percent": 30.0, "title": "暂停的"}),
        freedl._job({"id": "e1", "status": "error", "title": "失败的那条", "error": "yt-dlp: 认不出链接"}),
        freedl._job({"id": "d1", "status": "done", "title": "完成的", "file": r"C:\d\x.mp4"})]
page._paint({"ok": True, "why": "", "dir": r"C:\d", "jobs": jobs,
             "counts": {"跑着": 1, "暂停": 1, "失败": 1, "完成": 1},
             "running": 1, "waiting": 1})
chk("四条都在", sorted(page._rows) == ["d1", "e1", "p1", "r1"], sorted(page._rows))
chk("有任务就不摆空态", page.empty.isVisibleTo(page) is False)
r1 = page._rows["r1"]
chk("跑着的那条进度对半", abs(r1.bar.value() - 0.5) < 1e-6, r1.bar.value())
chk("跑着的给「暂停 + 取消」", r1.btns.count() == 2,
    [r1.btns.itemAt(i).widget().text() for i in range(r1.btns.count())])
chk("跑着的那条写着速度与剩余", "1.0 MB/s" in r1.meta.text() and "2:05" in r1.meta.text(),
    r1.meta.text())
p1 = page._rows["p1"]
chk("暂停的给「继续 + 取消」",
    [p1.btns.itemAt(i).widget().text() for i in range(p1.btns.count())] == ["继续", "取消"],
    [p1.btns.itemAt(i).widget().text() for i in range(p1.btns.count())])
e1 = page._rows["e1"]
chk("失败的给「重试」", [e1.btns.itemAt(i).widget().text() for i in range(e1.btns.count())] == ["重试"])
chk("失败那行状态字是红的（jobWhenBad）", e1.state.objectName() == "jobWhenBad",
    e1.state.objectName())
chk("别的行不红", r1.state.objectName() == "jobWhen", r1.state.objectName())
chk("失败原因不吞（进 tooltip 也进副行）", "yt-dlp" in e1.meta.text(), e1.meta.text())
d1 = page._rows["d1"]
chk("完成的进度条满格", d1.bar.value() == 1.0, d1.bar.value())
chk("完成的给「打开」", [d1.btns.itemAt(i).widget().text() for i in range(d1.btns.count())] == ["打开"])

# 少一条 → 行要跟着消失（不留幽灵行）
page._paint({"ok": True, "why": "", "dir": r"C:\d", "jobs": jobs[:2],
             "counts": {"跑着": 1, "暂停": 1}, "running": 1, "waiting": 1})
chk("队列里没了的行跟着删", sorted(page._rows) == ["p1", "r1"], sorted(page._rows))

# 动作能落到客户端上
page._row_act("r1", "pause")
settle()
chk("暂停真的发出去了", ("action", "r1", "pause") in CALLS, CALLS[-1:])
page._row_act("d1", "open")     # d1 已经不在快照里 → 打开目录（兜底）
settle()
chk("打开动作有兜底不炸", CALLS[-1][0] == "open", CALLS[-1])

# ---- 5. 入口：空链接/没起/正常 ----
print("— 统一入口：空链接、没起、正常 —")
page.links.setPlainText("   \n  ")
page._submit()
chk("空链接不下单，只提醒", "先把链接贴上" in page.tip.text(), page.tip.text())

page._paint(snap_down)
booted = {"n": 0}
page._boot_up = lambda: booted.__setitem__("n", booted["n"] + 1)
page.links.setPlainText("https://example.com/a.mp4")
before = len([c for c in CALLS if c[0] == "add"])
page._submit()
chk("没起时不硬下单（先提醒并去起）", len([c for c in CALLS if c[0] == "add"]) == before)
chk("没起时顺手去起一次", booted["n"] == 1, booted)
chk("并说清为什么", "还没起" in page.tip.text(), page.tip.text())

page._paint({"ok": True, "why": "", "dir": r"C:\d", "jobs": [], "counts": {},
             "running": 0, "waiting": 0})
page.mode.setCurrentIndex(1)          # 只要音频
page.quality.setCurrentIndex(2)       # 720p（音频模式下不该传）
page.links.setPlainText("https://a/1\nhttps://a/2")
adds_before = len([c for c in CALLS if c[0] == "add"])
page._submit()
settle()
adds = [c for c in CALLS if c[0] == "add"]
chk("两条链接一次交给下载器", len(adds) == adds_before + 1 and len(adds[-1][1]) == 2, adds[-1])
chk("音频模式不传清晰度", "quality" not in adds[-1][2], adds[-1][2])
chk("模式跟着下拉走", adds[-1][2].get("mode") == "audio", adds[-1][2])
chk("「已下过的跳过」默认勾上", adds[-1][2].get("skip_done") is True, adds[-1][2])
chk("下完把输入框清空", page.links.toPlainText() == "", page.links.toPlainText())
chk("回执说清进了几条", "进了 1 条" in page.tip.text(), page.tip.text())

page.mode.setCurrentIndex(0)          # 回到视频
page.links.setPlainText("https://a/3")
page._submit()
settle()
adds = [c for c in CALLS if c[0] == "add"]
chk("视频模式才传清晰度", adds[-1][2].get("quality") == "720", adds[-1][2])

page._clear_done()
settle()
chk("「清已结束」真的调了整清", ("clear",) in CALLS, CALLS[-1:])
chk("清完报清了几条", "清掉了 2 条" in page.tip.text(), page.tip.text())

# ---- 6. 历史 ----
print("— 历史：时间 + 名字，细节进 tooltip —")
settle()
chk("历史条目都上来了", page.hist.count() == 2, page.hist.count())
it0 = page.hist.item(0)
chk("条目摆着时间与名字", "2026-12-28 07:56" in it0.text() and "Qwen3" in it0.text(), it0.text())
chk("完整路径留在 tooltip", "E:\\AI" in it0.toolTip(), it0.toolTip())
chk("数得出来几条", page.hist_note.text() == "2 条", page.hist_note.text())

# ---- 6.5 点「组件 · 内核…」不许卡 UI ----
print("— 组件入口：起后端在后台，UI 线程一秒都不等 —")
import time as _t
import webbrowser as _wb

_real_ensure, _real_open = freedl.ensure, _wb.open
opened = []


def _slow_ensure(timeout=40.0):
    _t.sleep(1.2)                     # 冒充「起后端要十几秒」
    return True, ""


freedl.ensure = _slow_ensure
_wb.open = lambda u, **k: opened.append(u)
page.web_btn.setEnabled(True)
_t0 = _t.time()
QTest.mouseClick(page.web_btn, Qt.LeftButton)
_cost = _t.time() - _t0
chk("点它 0.5 秒内就返回（不假死）", _cost < 0.5, f"{_cost:.3f}s")
chk("当场变「开…」并禁用（人知道在办）",
    not page.web_btn.isEnabled() and page.web_btn.text() == "开…", page.web_btn.text())
chk("没跑完不许开浏览器", opened == [], opened)
settle()
chk("跑完才真开原生页", opened and opened[-1].startswith("http://127.0.0.1"),
    opened[-1:] or "空")
chk("开完按钮复原", page.web_btn.isEnabled() and page.web_btn.text().startswith("组件"),
    page.web_btn.text())

page.web_btn.setEnabled(True)
page._works.append(object())          # 冒充「上一件还在办」
page._open_web()
chk("上一件没完时不叠着起第二个", "还在办" in page.tip.text(), page.tip.text())
page._works.clear()
freedl.ensure, _wb.open = _real_ensure, _real_open

# ---- 6.6 停下载器：得有一只手动得着的手 ----
print("— 停下载器：没起时不摆按钮，跑着才给，点了真发 stop —")
page._paint(snap_down)
chk("没起的时候不摆「停下载器」", page.stop_btn.isVisibleTo(page) is False)
page._paint({"ok": True, "why": "", "dir": r"C:\d", "jobs": [], "counts": {},
             "running": 0, "waiting": 0})
chk("跑着的时候「停下载器」露出来", page.stop_btn.isVisibleTo(page) is True)
chk("这颗按钮说明白了停谁", "18787" in page.stop_btn.toolTip(), page.stop_btn.toolTip())

_stop_calls = []
real_stop = freedl.stop
freedl.stop = lambda timeout=8.0: (_stop_calls.append(1), (True, ""))[1]
page._stop_server()
settle()
chk("点了真去收后端（走后台，不卡 UI）", len(_stop_calls) == 1, _stop_calls)
chk("收完说一句", "下载器停了" in page.tip.text(), page.tip.text())

# 有任务在跑：先问一句，问住了就不停
from ui.widgets import kit as _kit
_asked = []
_orig_modal = _kit.exec_modal
_kit.exec_modal = lambda dlg, size=None: (_asked.append(1), 0)[1]   # 不点 = 先不停
try:
    page._paint({"ok": True, "why": "", "dir": r"C:\d",
                 "jobs": [freedl._job({"id": "r9", "status": "running", "percent": 10.0})],
                 "counts": {"跑着": 1}, "running": 1, "waiting": 0})
    page._stop_server()
    settle()
    chk("还有在跑的，先问一句", len(_asked) == 1, _asked)
    chk("问了没答就不停", len(_stop_calls) == 1, _stop_calls)
finally:
    _kit.exec_modal = _orig_modal
freedl.stop = real_stop

# ---- 7. 接线 ----
print("— 接线：左栏、主窗、布局 —")
src_side = (ROOT / "ui" / "shell" / "sidebar.py").read_text(encoding="utf-8")
src_lay = (ROOT / "ui" / "shell" / "layout.py").read_text(encoding="utf-8")
src_main = (ROOT / "ui" / "shell" / "main_window.py").read_text(encoding="utf-8")
src_view = (ROOT / "ui" / "views" / "downloads.py").read_text(encoding="utf-8")
chk("左栏有「下载」这颗", 'kit.button("下载"' in src_side and "self.downloads.emit()" in src_side)
chk("信号声明在类顶", "downloads = Signal()" in src_side)
chk("布局把信号接到主窗", "sidebar.downloads.connect(w._downloads)" in src_lay)
chk("主窗有转调", "def _downloads" in src_main and "show_downloads" in src_main)
chk("页里不自己实现下载（只调客户端）",
    "yt-dlp" not in src_view and "subprocess" not in src_view)
chk("客户端里写明「跟插头同口径、改规矩两边同步」",
    "同一" in (ROOT / "core" / "freedl.py").read_text(encoding="utf-8"))

from ui.shell.sidebar import Sidebar              # noqa: E402
sb = Sidebar()
fired = []
sb.downloads.connect(lambda: fired.append("dl"))
QTest.mouseClick(sb.dl_btn, Qt.LeftButton)
chk("点「下载」发得出信号", fired == ["dl"], fired)
chk("「下载」有说明（不自解释的按钮没人点）", "队列" in sb.dl_btn.toolTip(), sb.dl_btn.toolTip())

# 升级内核 / YouTube 组件只在 FreeDL 原生页上，而壳拉起后端带了 --no-browser（S10-6），
# 页面里必须留一颗能把那页打开的入口，不然「组件在哪装」永远找不到（S10-7 现场）。
_web = [b for b in page.findChildren(QPushButton) if "组件" in b.text()]
chk("下载页留了「组件·内核」入口", len(_web) == 1, [b.text() for b in _web])
chk("这个入口说明白了点它去哪儿", _web and "原生页" in _web[0].toolTip(), _web and _web[0].toolTip())

page.close()

# ---- 收尾 ----
for n, f in REAL.items():
    setattr(freedl, n, f)
fails = checks.count(False)
print(f"\n{len(checks) - fails}/{len(checks)} 通过")
sys.exit(1 if fails else 0)
