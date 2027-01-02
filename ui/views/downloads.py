"""下载页：壳里唯一一处「看得到下载队列」的地方（`/` 桌上那颗「下载」）。

**这一页不是下载器。** 真正干活的是壳内自带的 FreeDL（`mcp/freedl/app/`，
照旧当外挂引擎：自己的进程、自己的库、自己的端口），这页只是照
`core/freedl.py` 那一层客户端把队列、历史、入口摊平给人看：

  顶上一行   —— 下载器在不在跑、在跑几条、排队几条；没起就一颗「起」（懒拉起）
  左边       —— 统一入口（一行一条链接，模式/清晰度/搁哪儿） + 下载历史
  右边       —— 队列：每条一张两行卡（标题 / 进度条 / 状态·速度·剩余 / 暂停·继续·取消）

**为什么队列要自己画两行卡，而不是一个 QListWidget。** 每条任务要同时说三件事
（到哪了、多快、还剩多久）并挂两颗按钮；QListWidget 一行文字塞不下，塞进
tooltip 就等于没给人看。两行卡也确实更好点：按钮 22px 高，跟进度条上下分开，
不会点进度条误触「取消」。

**为什么轮询在后台线程。** `snapshot()` 里含一次探活（HTTP，1.2 秒超时）；
放 UI 线程上，下载器没起的时候每轮就卡 1.2 秒、整页跟着顿。所以一个常驻
`_Poll` 线程按 0.8 秒采样，UI 只读它递回来的快照。
"""
import math
import os
import threading

from PySide6.QtCore import Qt, QThread, QTimer, Signal
from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QDialog, QFileDialog, QHBoxLayout, QLabel,
    QLineEdit, QListWidget, QListWidgetItem, QPlainTextEdit, QPushButton,
    QScrollArea, QSizePolicy, QVBoxLayout, QWidget,
)

from core import freedl
from ui.widgets import kit

POLL_MS = 800          # 采样间隔：本地 HTTP 是毫秒级，0.8 秒够跟手，又不至于把核打热


# ------------------------------------------------------------------ 小零件

class _Elide(QLabel):
    """会省略的标题：右栏一窄就把尾巴换成「…」，全文留在 tooltip。

    跟 `ui/views/jobs.py::_ElideCheck` 一个思路，只是这里不需要勾选框。
    """

    def __init__(self, text: str = "", parent=None):
        super().__init__(parent)
        self._full = text or ""
        super().setText(self._full)

    def set_full(self, text: str) -> None:
        self._full = text or ""
        self._relide()

    def resizeEvent(self, e) -> None:               # noqa: N802
        super().resizeEvent(e)
        self._relide()

    def _relide(self) -> None:
        avail = max(20, self.width() - 2)
        elided = self.fontMetrics().elidedText(self._full, Qt.ElideRight, avail)
        if elided != self.text():
            super().setText(elided)


class _Poll(QThread):
    """常驻采样线程：只在页面可见时真去问，看不见就空转等待。"""

    got = Signal(dict)

    def __init__(self, parent=None):
        super().__init__(parent)
        self._stop = threading.Event()
        self._visible = True
        self._wake = threading.Event()

    def set_visible(self, on: bool) -> None:
        self._visible = bool(on)
        self._wake.set()

    def poke(self) -> None:
        """立刻采一次（刚下完单、刚点完按钮时用，别等下一拍）。"""
        self._wake.set()

    def stop(self) -> None:
        self._stop.set()
        self._wake.set()

    def run(self) -> None:
        while not self._stop.is_set():
            if self._visible:
                try:
                    snap = freedl.snapshot()
                except Exception as e:              # noqa: BLE001
                    snap = {"ok": False, "why": f"{type(e).__name__}: {e}",
                            "jobs": [], "counts": {}, "running": 0, "waiting": 0,
                            "dir": freedl.download_dir()}
                self.got.emit(snap)
            self._wake.wait(POLL_MS / 1000.0)
            self._wake.clear()


class _Boot(QThread):
    """拉起下载器（最长 40 秒，**必须离开 UI 线程**）。"""

    done = Signal(bool, str)

    def run(self) -> None:
        try:
            ok, why = freedl.ensure()
        except Exception as e:                      # noqa: BLE001
            ok, why = False, f"{type(e).__name__}: {e}"
        self.done.emit(bool(ok), why or "")


class _Work(QThread):
    """一次会等网络/扫盘的活儿，扔到别的线程去跑。

    S10-9 现场：点一下「组件 · 内核…」之后窗口标题就变成「Halm · 下载 (未响应)」——
    `ensure()` 起后端最长 40 秒、`/api/config` 4 秒、`/api/open` 20 秒，这些要是压在
    UI 线程上，整页跟着假死。规矩：**UI 线程只画，一秒都不等 HTTP**。

    `work` 自己返回 `(ok, payload)`；任何异常一律折成 `(False, "类型: 消息")`。
    """

    done = Signal(bool, object)

    def __init__(self, work, parent=None):
        super().__init__(parent)
        self._work = work

    def run(self) -> None:
        try:
            ok, payload = self._work()
        except Exception as e:                  # noqa: BLE001
            ok, payload = False, f"{type(e).__name__}: {e}"
        self.done.emit(bool(ok), payload)


def _tiny(text: str, tip: str = "") -> QPushButton:
    """行内小按钮：借 `jobAct` 那套 QSS，高度/最小宽跟任务面板对齐。"""
    b = QPushButton(text)
    b.setObjectName("jobAct")
    b.setCursor(Qt.PointingHandCursor)
    b.setFixedHeight(22)
    b.setMinimumWidth(26)          # padding 不算进 hint，右边一窄就会被压成一条缝
    if tip:
        b.setToolTip(tip)
    return b


# ------------------------------------------------------------------ 一条任务

class _Row(QWidget):
    """队列里的一条：两行（标题/状态 + 进度条/动作）。"""

    act = Signal(str, str)          # (任务 id, 动作)

    def __init__(self, j: dict, parent=None):
        super().__init__(parent)
        self.setObjectName("jobRow")
        self.jid = j["id"]
        v = QVBoxLayout(self)
        v.setContentsMargins(8, 6, 8, 6)
        v.setSpacing(4)

        top = QHBoxLayout()
        top.setContentsMargins(0, 0, 0, 0)
        top.setSpacing(8)
        self.title = _Elide(j["title"] or j["url"])
        self.title.setObjectName("flowName")
        self.title.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        top.addWidget(self.title, 1)
        self.state = QLabel("")
        self.state.setObjectName("jobWhen")
        top.addWidget(self.state)
        self.size = QLabel("")
        self.size.setObjectName("browseTip")
        top.addWidget(self.size)
        v.addLayout(top)

        mid = QHBoxLayout()
        mid.setContentsMargins(0, 0, 0, 0)
        mid.setSpacing(8)
        self.bar = kit.Progress(0.0)
        mid.addWidget(self.bar, 1)
        self.meta = QLabel("")
        self.meta.setObjectName("browseTip")
        self.meta.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Preferred)
        mid.addWidget(self.meta)
        self.btns = QHBoxLayout()
        self.btns.setContentsMargins(0, 0, 0, 0)
        self.btns.setSpacing(4)
        mid.addLayout(self.btns)
        v.addLayout(mid)

        self._st = ""
        self.update_from(j)

    # ---------- 更新 ----------

    def update_from(self, j: dict) -> None:
        self.jid = j["id"]
        self.title.set_full(j["title"] or j["url"])
        self.title.setToolTip(j["url"] or j["title"])
        st = j["status"]
        self.state.setText(j["status_text"])
        # 「失败」那一行必须红着——灰字跟「完成」长得一样，扫一眼分不出来
        want = "jobWhenBad" if st == "error" else "jobWhen"
        if self.state.objectName() != want:
            self.state.setObjectName(want)
            self._repolish(self.state)
        self.size.setText(j["size_text"])
        try:
            pct = float(j.get("percent") or 0.0)
        except (TypeError, ValueError):
            pct = 0.0
        if not math.isfinite(pct):
            pct = 0.0
        if st == "done" or st == "canceled":
            pct = 100.0
        self.bar.set_value(min(100.0, max(0.0, pct)) / 100.0)

        bits = []
        if st == "running":
            bits.append(f"{pct:.1f}%")
            if j["speed_text"]:
                bits.append(j["speed_text"])
            if j["eta_text"]:
                bits.append(j["eta_text"])
        elif st == "error":
            bits.append(j["error"] or "看日志尾巴")
        elif st == "paused":
            bits.append("停了，位置留着")
        elif st == "queued":
            bits.append(j["phase"] or "等着前面的")
        self.meta.setText(" · ".join(bits))
        self.meta.setToolTip(j["error"] or j["file"])
        if st != self._st:
            self._st = st
            self._rebuild(st)

    def _rebuild(self, st: str) -> None:
        while self.btns.count():
            it = self.btns.takeAt(0)
            w = it.widget()
            if w is not None:
                w.setParent(None)
                w.deleteLater()
        for text, tip, verb in _actions(st):
            b = _tiny(text, tip)
            b.clicked.connect(lambda _=False, v=verb: self.act.emit(self.jid, v))
            self.btns.addWidget(b)

    @staticmethod
    def _repolish(w) -> None:
        w.style().unpolish(w)
        w.style().polish(w)


def _actions(st: str) -> list:
    """这条状态该给哪几颗按钮（顺序即从左到右）。"""
    if st in ("queued", "running"):
        rows = []
        if st == "running":
            rows.append(("暂停", "停下但保住已下的一段，随时能接着下", "pause"))
        rows.append(("取消", "整条取消，残件一起清掉", "cancel"))
        return rows
    if st == "paused":
        return [("继续", "接着刚才那一段往下走", "resume"),
                ("取消", "整条取消，残件一起清掉", "cancel")]
    if st in ("error", "canceled"):
        return [("重试", "拿同一个链接重新进队", "retry")]
    if st == "done":
        return [("打开", "在资源管理器里定位到文件", "open")]
    return []


# ------------------------------------------------------------------ 页面

class DownloadsPage(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        self._snap: dict = {"ok": False, "why": "还没问过", "jobs": [],
                            "counts": {}, "running": 0, "waiting": 0, "dir": ""}
        self._rows: dict = {}
        self._dir = ""              # 人手动换过才非空（不动就用 FreeDL 自己的配置）
        self._boot: _Boot | None = None
        self._works: list = []      # 在跑的 _Work，留引用免得被回收

        root = QVBoxLayout(self)
        root.setContentsMargins(16, 12, 16, 10)
        root.setSpacing(10)

        # ---------------- 顶：一句话 + 动作
        head = QHBoxLayout()
        head.setSpacing(8)
        self.dot = QLabel("●")
        self.dot.setObjectName("jobDot")
        head.addWidget(self.dot)
        self.head = QLabel("")
        self.head.setObjectName("browseHead")
        self.head.setWordWrap(True)
        head.addWidget(self.head, 1)
        self.boot_btn = kit.button("起下载器", "ghost")
        self.boot_btn.setToolTip("服务本来就是懒拉起的；也可以先起好，省下第一次下单的十几秒")
        self.boot_btn.clicked.connect(self._boot_up)
        head.addWidget(self.boot_btn)
        self.open_btn = kit.button("打开下载夹", "ghost")
        self.open_btn.setToolTip("在资源管理器里打开下载落到的地方")
        self.open_btn.clicked.connect(self._open_dir)
        head.addWidget(self.open_btn)
        # 「升级内核 / YouTube 组件」这些只在 FreeDL 原生页上，而壳拉起后端时带了
        # --no-browser（S10-6，不再自动弹一张 Edge）。不给入口，用户就找不到它了
        # ——S10-7 现场：「没找到在哪里安装组件」。这颗按钮把那页打开。
        self.web_btn = kit.button("组件 · 内核…", "ghost")
        self.web_btn.setToolTip(
            "打开 FreeDL 原生页：那里有「⬆ 升级内核」和「🧩 YouTube 组件」\n"
            "（补齐 YouTube 需要能连 GitHub，见「高级」里的代理）")
        self.web_btn.clicked.connect(self._open_web)
        head.addWidget(self.web_btn)
        # 「Halm 关了下载器还在跑」的另一半是「我想关它却只能关整个 Halm」（S10-11）。
        # 这颗按钮就是那只手：后端是自己拉起的独立进程，得有处点名让它退。
        self.stop_btn = kit.button("停下载器", "ghost")
        self.stop_btn.setToolTip("把后台的下载器关掉（18787 那只独立进程）；再点「起下载器」就能叫回来")
        self.stop_btn.setVisible(False)
        self.stop_btn.clicked.connect(self._stop_server)
        head.addWidget(self.stop_btn)
        self.ref_btn = kit.button("刷新", "ghost")
        self.ref_btn.clicked.connect(self.refresh)
        head.addWidget(self.ref_btn)
        root.addLayout(head)

        self.tip = QLabel("")
        self.tip.setObjectName("browseTip")
        self.tip.setWordWrap(True)
        root.addWidget(self.tip)

        # ---------------- 主体：左入口 / 右队列
        body = QHBoxLayout()
        body.setSpacing(14)
        root.addLayout(body, 1)

        left = QWidget()
        left.setFixedWidth(370)
        lv = QVBoxLayout(left)
        lv.setContentsMargins(0, 0, 0, 0)
        lv.setSpacing(6)

        t1 = QLabel("统一入口")
        t1.setObjectName("browseHead")
        lv.addWidget(t1)
        self.links = QPlainTextEdit()
        self.links.setPlaceholderText(
            "一行一条链接，一次可以给多条。\n"
            "视频/音频：YouTube、B站、抖音…\n"
            "直链文件：http(s) 结尾是 .zip / .gguf / .mp4 的直接存")
        self.links.setFixedHeight(104)
        lv.addWidget(self.links)

        opt = QHBoxLayout()
        opt.setSpacing(6)
        self.mode = QComboBox()
        self.mode.addItem("视频", "video")
        self.mode.addItem("只要音频", "audio")
        self.mode.currentIndexChanged.connect(self._sync_quality)
        opt.addWidget(self.mode, 1)
        self.quality = QComboBox()
        for label, val in (("最高画质", "best"), ("1080p 以内", "1080"),
                           ("720p 以内", "720"), ("480p 以内", "480")):
            self.quality.addItem(label, val)
        opt.addWidget(self.quality, 1)
        lv.addLayout(opt)

        where = QHBoxLayout()
        where.setSpacing(6)
        self.where = QLineEdit("")
        self.where.setReadOnly(True)
        self.where.setToolTip("改它只是这次任务的落点；要改默认目录去 FreeDL 自己的配置里改")
        where.addWidget(self.where, 1)
        pick = kit.button("换…", "ghost")
        pick.clicked.connect(self._pick_dir)
        where.addWidget(pick)
        lv.addLayout(where)

        self.skip = QCheckBox("已经下过的不再下一遍")
        self.skip.setChecked(True)
        self.skip.setToolTip("同一条链接以前下完过就跳过（贴一批合集时省事）")
        lv.addWidget(self.skip)

        self.go = kit.button("开始下", "primary")
        self.go.clicked.connect(self._submit)
        lv.addWidget(self.go)

        lv.addWidget(kit.Divider())
        h2 = QHBoxLayout()
        h2.setSpacing(6)
        t2 = QLabel("下载历史")
        t2.setObjectName("browseHead")
        h2.addWidget(t2, 1)
        self.hist_note = QLabel("")
        self.hist_note.setObjectName("browseTip")
        h2.addWidget(self.hist_note)
        lv.addLayout(h2)
        self.hist = QListWidget()
        self.hist.setObjectName("dlHist")
        self.hist.setAlternatingRowColors(False)
        self.hist.setTextElideMode(Qt.ElideRight)
        self.hist.setWordWrap(False)
        self.hist.itemDoubleClicked.connect(self._open_hist)
        lv.addWidget(self.hist, 1)
        body.addWidget(left)

        right = QWidget()
        rv = QVBoxLayout(right)
        rv.setContentsMargins(0, 0, 0, 0)
        rv.setSpacing(6)
        h3 = QHBoxLayout()
        h3.setSpacing(6)
        t3 = QLabel("队列")
        t3.setObjectName("browseHead")
        h3.addWidget(t3, 1)
        self.qnote = QLabel("")
        self.qnote.setObjectName("browseTip")
        h3.addWidget(self.qnote)
        # 服务端只有「整清已结束」，没有单条删；所以这颗只能用整清，挂行上会误伤别人
        self.clear_btn = kit.button("清已结束", "ghost")
        self.clear_btn.setToolTip("把完成 / 失败 / 取消的都收走（正在跑、排队的不动）")
        self.clear_btn.clicked.connect(self._clear_done)
        h3.addWidget(self.clear_btn)
        rv.addLayout(h3)

        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll.setObjectName("dlScroll")
        inner = QWidget()
        self.rows_box = QVBoxLayout(inner)
        self.rows_box.setContentsMargins(0, 0, 6, 0)
        self.rows_box.setSpacing(4)
        self.empty = kit.EmptyState(
            "队列是空的",
            "左边贴一条链接、点「开始下」就进来了；\n"
            "这页只管看和按，真正在下的还是壳里的下载器。")
        self.rows_box.addWidget(self.empty)
        self.rows_box.addStretch(1)
        self.scroll.setWidget(inner)
        rv.addWidget(self.scroll, 1)
        body.addWidget(right, 1)

        # ---------------- 采样线程
        self.poll = _Poll(self)
        self.poll.got.connect(self._paint)
        self.poll.start()

        self.refresh()
        self.load_history()

    # ---------- 跟服务说话 ----------

    def refresh(self) -> None:
        self.poll.poke()

    def _bg(self, work, on_done) -> _Work:
        """扔后台跑 `work`，跑完回 UI 线程调 `on_done(ok, payload)`。"""
        t = _Work(work, self)
        t.done.connect(on_done)
        self._works.append(t)

        def _bye() -> None:                 # 跑完就松引用；父窗口关了也一样
            if t in self._works:
                self._works.remove(t)
        t.finished.connect(_bye)
        t.start()
        return t

    def _boot_up(self) -> None:
        if self._boot is not None and self._boot.isRunning():
            return
        self.boot_btn.setEnabled(False)
        self.boot_btn.setText("起…")
        self._say("正在起下载器（第一次要十几秒，它在扫内核）…")
        self._boot = _Boot(self)
        self._boot.done.connect(self._on_boot)
        self._boot.start()

    def _on_boot(self, ok: bool, why: str) -> None:
        self.boot_btn.setEnabled(True)
        self.boot_btn.setText("起下载器")
        self._say(("下载器起来了。" if ok else "没起来：") + ("" if ok else why))
        self.refresh()

    def _submit(self) -> None:
        urls = [u.strip() for u in self.links.toPlainText().splitlines() if u.strip()]
        if not urls:
            self._say("先把链接贴上（一行一条）。")
            self.links.setFocus()
            return
        if not self._snap.get("ok"):
            self._say("下载器还没起：点右上角「起下载器」，起好了再点「开始下」。")
            self._boot_up()
            return
        opts = {"mode": self.mode.currentData() or "video",
                "skip_done": bool(self.skip.isChecked())}
        if opts["mode"] == "video":
            opts["quality"] = self.quality.currentData() or "best"
        if self._dir:
            opts["dir"] = self._dir
        self.go.setEnabled(False)
        self.go.setText("排…")
        self._bg(lambda: (True, freedl.add(urls, opts)), self._on_added)

    def _on_added(self, ok: bool, r) -> None:
        self.go.setEnabled(True)
        self.go.setText("开始下")
        if not ok:
            self._say(f"没排上：{r}")
            return
        if not r.get("ok"):
            self._say("没排上：" + str(r.get("error") or "下载器没给回执"))
            return
        ids = r.get("ids") or []
        skipped = r.get("skipped") or []
        bad = r.get("invalid") or []
        bits = [f"进了 {len(ids)} 条"]
        if skipped:
            bits.append(f"{len(skipped)} 条以前下过、跳了")
        if bad:
            bits.append(f"{len(bad)} 条不是它认识的链接")
        self._say("，".join(bits) + "。")
        self.links.setPlainText("")
        self.refresh()
        self.load_history()

    def _row_act(self, jid: str, verb: str) -> None:
        j = next((x for x in self._snap.get("jobs") or [] if x["id"] == jid), None)
        if verb == "retry":
            if not j:
                self._say("这条已经不在队列里了。")
                return
            url = (j.get("url") or "").strip()
            if not url:
                self._say("这条没留下链接，重试不了。")
                return
            self._bg(lambda: (True, freedl.add([url], {"skip_done": False})),
                     lambda ok, r: self._say("重新进队了。" if ok else f"没成：{r}"))
        elif verb == "open":
            target = os.path.dirname(j["file"]) if (j and j.get("file")) else ""
            self._do_path(target)
        else:
            self._bg(lambda: (True, freedl.action(jid, verb)), self._after_act)
        self.refresh()

    def _after_act(self, ok: bool, r) -> None:
        if not ok:
            self._say(f"没成：{r}")
        elif not r.get("ok"):
            self._say("没成：" + str(r.get("error") or "下载器没给回执"))
        self.refresh()

    def _clear_done(self) -> None:
        self._bg(lambda: (True, freedl.clear_done()), self._after_clear)

    def _after_clear(self, ok: bool, r) -> None:
        if not ok:
            self._say(f"没清成：{r}")
            return
        if not r.get("ok"):
            self._say("没清成：" + str(r.get("error") or "下载器没给回执"))
            return
        self._say(f"清掉了 {r.get('removed', 0)} 条已结束的。")
        self.refresh()

    def _do_path(self, path: str = "") -> None:
        """在资源管理器里打开某个下载目录（`/api/open` 最长 20 秒，必须后台）。"""
        want = (path or "").strip() or self._dir or self._snap.get("dir") or ""

        def work():
            target = want or freedl.download_dir()      # 空就到后台去问，别在 UI 线程问
            if not target:
                return False, "不知道下载落到哪儿：FreeDL 的配置里没写 download_dir。"
            return True, freedl.open_path(target)

        self._bg(work, lambda ok, r: None if ok else self._say(f"打不开：{r}"))

    def _open_dir(self) -> None:
        self._do_path("")

    def _open_web(self) -> None:
        """打开 FreeDL 原生页（升级内核 / YouTube 组件都在那一页）。

        壳自己不给这两个动作另做一套界面：它们一个要拉几十上百 MB、一个只管内核版本，
        都属于「偶尔动一次」的运维口；原页面已经写好了确认框、进度与失败原因，
        再抄一遍只会两边不同步。

        **`ensure()` 和 `webbrowser.open()` 都在后台线程**——S10-9 现场就是在这卡出
        「(未响应)」的：起后端最长 40 秒，压在 UI 线程上整页假死。
        """
        if self._works:
            self._say("上一件还在办，等它完了再点。")
            return
        self.web_btn.setEnabled(False)
        self.web_btn.setText("开…")
        self._say("正在确认下载器…起来了就给你开原生页。")

        def work():
            ok, why = freedl.ensure(timeout=60)
            if not ok:
                return False, f"下载器没起来：{why}"
            import webbrowser
            try:
                webbrowser.open(freedl.BASE + "/")
            except Exception as e:                  # noqa: BLE001
                return False, f"浏览器没打开：{type(e).__name__}: {e}"
            return True, "已经在浏览器里打开 FreeDL 原生页：右上角有「升级内核」与「YouTube 组件」。"

        self._bg(work, self._after_web)

    def _after_web(self, ok: bool, r) -> None:
        self.web_btn.setEnabled(True)
        self.web_btn.setText("组件 · 内核…")
        self._say(str(r))

    def _stop_server(self) -> None:
        """把后台那只下载器关掉（先问一句，尤其还有任务在跑的时候）。"""
        running = int(self._snap.get("running") or 0)
        waiting = int(self._snap.get("waiting") or 0)
        if running or waiting:
            from PySide6.QtWidgets import QMessageBox
            box = QMessageBox(self)
            box.setIcon(QMessageBox.Warning)
            box.setWindowTitle("停掉下载器？")
            box.setText(f"现在还有 {running} 条在跑、{waiting} 条排队。"
                        "停了它们会停在半截，下次点「开始下」会接着来。要停吗？")
            yes = box.addButton("停掉", QMessageBox.ButtonRole.AcceptRole)
            box.addButton("先不停", QMessageBox.ButtonRole.RejectRole)
            kit.exec_modal(box)
            if box.clickedButton() is not yes:
                return
        self.stop_btn.setEnabled(False)
        self.stop_btn.setText("停…")
        # stop() 里要等 8 秒上限的优雅退出，UI 线程不许等（S10-9）
        self._bg(lambda: freedl.stop(), self._after_stop)

    def _after_stop(self, ok: bool, r) -> None:
        self.stop_btn.setEnabled(True)
        self.stop_btn.setText("停下载器")
        self._say("下载器停了。" if ok else f"没停掉：{r or '端口还被占着'}")
        self.poll.poke()

    def _pick_dir(self) -> None:
        start = self._dir or self._snap.get("dir") or ""
        got = QFileDialog.getExistingDirectory(self, "下到哪个文件夹", start)
        if got:
            self._dir = got
            self.where.setText(got)
            self.where.setToolTip("这次任务落到这儿（不改默认目录）")

    def _sync_quality(self) -> None:
        self.quality.setVisible((self.mode.currentData() or "video") == "video")

    # ---------- 历史 ----------

    def load_history(self) -> None:
        """拉历史。`/api/history` 也要联网——后台拉，回来再摆。"""
        self._bg(lambda: (True, freedl.history()), self._paint_hist)

    def _paint_hist(self, ok: bool, rows) -> None:
        if not ok:
            rows = []
        rows = rows or []
        self.hist.clear()
        for h in rows[:200]:
            # 只摆「时间 + 名字」：370px 宽的栏里塞三截一定被裁成半句话，
            # 大小和完整路径都进 tooltip（真要细看时才有用）
            text = "  ".join(x for x in (h["at"], h["title"]) if x)
            it = QListWidgetItem(text or "(一条没名字的记录)")
            it.setData(Qt.UserRole, h["file"])
            tip = "\n".join(x for x in (h["title"], h["size_text"], h["file"]) if x)
            it.setToolTip(tip or text)
            self.hist.addItem(it)
        self.hist_note.setText(f"{len(rows)} 条" if rows else "还没下过东西")

    def _open_hist(self, it: QListWidgetItem) -> None:
        path = it.data(Qt.UserRole) or ""
        if not path:
            self._say("这条记录没留下文件路径。")
            return
        self._do_path(os.path.dirname(path))

    # ---------- 画 ----------

    def _paint(self, snap: dict) -> None:
        self._snap = snap
        ok = bool(snap.get("ok"))
        # 灯走 tone（QSS 只认这个），一句话走 state：两处都得跟着翻，不然「没起」和
        # 「在跑」看着一样
        self.dot.setProperty("tone", "read" if ok else "warn")
        _repolish(self.dot)
        if ok:
            n = len(snap.get("jobs") or [])
            port = freedl.PORT
            self.head.setText(
                f"下载器在跑（{port}）· 在跑 {snap.get('running', 0)} · "
                f"排队/暂停 {snap.get('waiting', 0)} · 队列共 {n} 条"
                + (f" · 落到 {snap['dir']}" if snap.get("dir") else ""))
        else:
            self.head.setText("下载器没起 · " + (snap.get("why") or "点「起下载器」"))
        if self.head.property("state") != ("ok" if ok else "bad"):
            self.head.setProperty("state", "ok" if ok else "bad")
            _repolish(self.head)
        self.boot_btn.setVisible(not ok)
        self.stop_btn.setVisible(bool(ok))      # 没起的时候没什么可停的，别摆一颗死按钮
        if not self._dir:
            self.where.setText(snap.get("dir") or "")
        self._sync_rows(snap.get("jobs") or [])
        c = snap.get("counts") or {}
        self.qnote.setText(" · ".join(f"{k} {v}" for k, v in c.items()))

    def _sync_rows(self, jobs: list) -> None:
        """按 id 对齐：新来的建行、消失的删、剩下的就地更新（不整页重建，滚动位置才稳）。"""
        seen = set()
        for j in jobs:
            seen.add(j["id"])
            row = self._rows.get(j["id"])
            if row is None:
                row = _Row(j, self)
                row.act.connect(self._row_act)
                self._rows[j["id"]] = row
                # 插在 empty 之后、stretch 之前：队列顺序就是 FreeDL 的排序（跑着的最上面）
                self.rows_box.insertWidget(max(0, self.rows_box.count() - 1), row)
            row.update_from(j)
        for jid in list(self._rows):
            if jid in seen:
                continue
            row = self._rows.pop(jid)
            row.setParent(None)
            row.deleteLater()
        self.empty.setVisible(not jobs)

    def _say(self, text: str) -> None:
        self.tip.setText(str(text or ""))
        QTimer.singleShot(6000, lambda t=str(text or ""): self._clear_tip(t))

    def _clear_tip(self, only: str) -> None:
        try:
            if self.tip.text() == only:
                self.tip.setText("")
        except RuntimeError:                    # silent-ok: 窗口已经关了，这行提示没地方可清
            pass

    # ---------- 可见性 / 收尾 ----------

    def showEvent(self, ev) -> None:            # noqa: N802
        super().showEvent(ev)
        self.poll.set_visible(True)
        self.refresh()

    def hideEvent(self, ev) -> None:            # noqa: N802
        super().hideEvent(ev)
        self.poll.set_visible(False)

    def closeEvent(self, ev) -> None:           # noqa: N802
        self.poll.stop()
        self.poll.wait(1200)
        if self._boot is not None and self._boot.isRunning():
            self._boot.wait(1200)
        super().closeEvent(ev)


def _repolish(w) -> None:
    w.style().unpolish(w)
    w.style().polish(w)


# ------------------------------------------------------------------ 窗口门面

def open_downloads(parent):
    """弹出下载页。非模态、常驻复用：点一下开着，再点一下只是把它抬到前面。"""
    win = QDialog(parent)
    win.setObjectName("downloadsWindow")
    win.setWindowTitle("Halm · 下载")
    win.setModal(False)
    win.resize(1120, 760)
    v = QVBoxLayout(win)
    v.setContentsMargins(0, 0, 0, 0)
    page = DownloadsPage(win)
    v.addWidget(page)
    win._page = page
    win.show()
    return win


def show_downloads(host):
    """开下载页（跟出视频页同一套懒建/复用口径）。"""
    win = getattr(host, "dl_win", None)
    if win is None:
        win = open_downloads(host)
        host.dl_win = win
    page = getattr(win, "_page", None)
    if page is not None:
        page.refresh()
    win.show()
    win.raise_()
    win.activateWindow()
    return win
