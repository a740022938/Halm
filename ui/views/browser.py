"""浏览页：壳里的浏览器遥控台（13l）。

**它不是那个浏览器窗口本身。** 浏览器在自己的进程里（Qt WebEngine），
这一页是「遥控 + 看」：地址栏、前进后退刷新、当前标题、一张截图预览。
你可以在浏览器窗口里自己点，也可以用这里的地址栏指挥它。

为什么不做成嵌进来的面板：见 core/browser_pack.py —— QtWebEngine 要卸得干净
就只能独立一套 venv，跨进程没法把 widget 嵌进壳里。取舍写在施工日志 13l。
"""
from __future__ import annotations

from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QPixmap
from PySide6.QtWidgets import (
    QDialog, QHBoxLayout, QLabel, QLineEdit, QPlainTextEdit, QVBoxLayout, QWidget,
)

from core import browser_client, browser_pack
from ui.widgets import kit


class BrowserPage(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        self._shot = ""                      # 最近一张截图的路径
        self._busy = False

        v = QVBoxLayout(self)
        v.setContentsMargins(16, 14, 16, 12)
        v.setSpacing(10)

        # --- 第一行：装没装、装的是哪一版
        self.head = QLabel("")
        self.head.setObjectName("browseHead")
        v.addWidget(self.head)

        # --- 第二行：地址栏
        bar = QHBoxLayout()
        bar.setSpacing(6)
        self.back_btn = kit.button("←", "ghost")
        self.back_btn.setToolTip("后退")
        self.back_btn.clicked.connect(lambda: self._do("back"))
        self.fwd_btn = kit.button("→", "ghost")
        self.fwd_btn.setToolTip("前进")
        self.fwd_btn.clicked.connect(lambda: self._do("forward"))
        self.reload_btn = kit.button("刷新", "ghost")
        self.reload_btn.clicked.connect(lambda: self._do("reload"))
        self.addr = QLineEdit()
        self.addr.setPlaceholderText("输入网址或搜索词，回车打开")
        self.addr.returnPressed.connect(self._goto)
        self.go_btn = kit.button("打开", "primary")
        self.go_btn.clicked.connect(self._goto)
        for w in (self.back_btn, self.fwd_btn, self.reload_btn):
            bar.addWidget(w)
        bar.addWidget(self.addr, 1)
        bar.addWidget(self.go_btn)
        v.addLayout(bar)

        # --- 第三行：窗口与截图
        bar2 = QHBoxLayout()
        bar2.setSpacing(6)
        self.show_btn = kit.button("显示窗口", "ghost")
        self.show_btn.clicked.connect(lambda: self._do("show"))
        self.hide_btn = kit.button("收起窗口", "ghost")
        self.hide_btn.clicked.connect(lambda: self._do("hide"))
        self.shot_btn = kit.button("截图", "ghost")
        self.shot_btn.clicked.connect(self._shot_now)
        self.stop_btn = kit.button("关掉浏览器", "ghost")
        self.stop_btn.setToolTip("结束浏览器进程（浏览数据不动，下次还在）")
        self.stop_btn.clicked.connect(self._stop)
        for w in (self.show_btn, self.hide_btn, self.shot_btn, self.stop_btn):
            bar2.addWidget(w)
        bar2.addStretch(1)
        self.tip = QLabel("")
        self.tip.setObjectName("browseTip")
        bar2.addWidget(self.tip)
        v.addLayout(bar2)

        # --- 预览
        self.preview = QLabel("还没截图。点「截图」看一眼它现在长什么样。")
        self.preview.setObjectName("browseShot")
        self.preview.setAlignment(Qt.AlignCenter)
        self.preview.setMinimumHeight(260)
        self.preview.setWordWrap(True)
        v.addWidget(self.preview, 1)

        # --- 最近发生了什么（不弹窗，落在这里）
        self.log = QPlainTextEdit()
        self.log.setReadOnly(True)
        self.log.setMaximumHeight(96)
        self.log.setPlaceholderText("这里会记下每一步：打开了什么、截图存哪、哪一步失败了")
        v.addWidget(self.log)

        self.refresh()
        browser_client.CLIENT.on_event = self._on_event      # 标题/地址变化实时反映

        self._timer = QTimer(self)
        self._timer.setInterval(4000)
        self._timer.timeout.connect(self._tick)

    # ---------- 状态 ----------

    def refresh(self) -> None:
        st = browser_pack.state()
        if st["status"] == "installed":
            self.head.setText(f"浏览器包已装：PySide6 {st['version']} · {st['size_mb']} MB · "
                              f"装于 {st.get('installed_at') or '—'}")
            self.head.setProperty("state", "ok")
            for b in (self.back_btn, self.fwd_btn, self.reload_btn, self.go_btn,
                      self.show_btn, self.hide_btn, self.shot_btn, self.stop_btn):
                b.setEnabled(True)
        elif st["status"] == "broken":
            self.head.setText("浏览器包装坏了：" + (st.get("why") or "去设置里重装一下"))
            self.head.setProperty("state", "bad")
            self._enable(False)
        else:
            self.head.setText("浏览器包还没装（在「设置 · 浏览器」里一次装好，约 662 MB，"
                              "装在 engines/webview，随时可卸）")
            self.head.setProperty("state", "none")
            self._enable(False)
        self.head.style().unpolish(self.head)
        self.head.style().polish(self.head)
        self.addr.setEnabled(st["status"] == "installed")

    def _enable(self, on: bool) -> None:
        for b in (self.back_btn, self.fwd_btn, self.reload_btn, self.go_btn,
                  self.show_btn, self.hide_btn, self.shot_btn, self.stop_btn):
            b.setEnabled(on)

    def _say(self, text: str) -> None:
        self.log.appendPlainText(text)

    def _on_event(self, ev: dict) -> None:
        if ev.get("kind") == "title":
            self.tip.setText(str(ev.get("value") or "")[:80])
        elif ev.get("kind") == "url":
            if not self.addr.hasFocus():
                self.addr.setText(str(ev.get("value") or ""))

    # ---------- 动作 ----------

    def _guard(self) -> bool:
        if self._busy:
            self._say("上一条还没回来，等一下")
            return False
        st = browser_pack.state()
        if st["status"] != "installed":
            self._say("浏览器包没装好，先去设置 · 浏览器里装")
            return False
        self._busy = True
        return True

    def _goto(self) -> None:
        url = self.addr.text().strip()
        if not url:
            return
        if not self._guard():
            return
        try:
            r = browser_client.CLIENT.call("goto", url=url, timeout=60)
            self._say(f"打开：{r.get('title') or ''}  {r.get('url') or ''}")
            self.addr.setText(r.get("url") or url)
            self._shot_now()
        except browser_client.BrowserError as e:
            self._say(f"打开失败：{e}")
        finally:
            self._busy = False

    def _do(self, op: str) -> None:
        if not self._guard():
            return
        try:
            r = browser_client.CLIENT.call(op, timeout=60)
            if r.get("url"):
                self.addr.setText(r["url"])
            self._say(f"{op}：{r.get('title') or r.get('url') or '完成'}")
        except browser_client.BrowserError as e:
            self._say(f"{op} 失败：{e}")
        finally:
            self._busy = False

    def _shot_now(self) -> None:
        try:
            r = browser_client.CLIENT.call("shot", timeout=40)
        except browser_client.BrowserError as e:
            self._say(f"截图失败：{e}")
            return
        path = r.get("path") or ""
        if not path:
            self._say("截图没拿到路径")
            return
        self._shot = path
        pm = QPixmap(path)
        if pm.isNull():
            self._say(f"截图存下来了但读不出来：{path}")
            return
        self.preview.setPixmap(pm.scaled(self.preview.width() or 900,
                                         self.preview.height() or 320,
                                         Qt.KeepAspectRatio, Qt.SmoothTransformation))
        self._say(f"截图：{path}（{r.get('w')}×{r.get('h')}）")

    def _stop(self) -> None:
        browser_client.CLIENT.stop()
        self._say("浏览器进程已结束（浏览数据还在）")

    def _tick(self) -> None:
        """窗口开着的时候让它自己跟上：地址变了就刷新预览。"""
        if not self.isVisible() or browser_pack.state()["status"] != "installed":
            return
        if not browser_client.CLIENT.running():
            return
        try:
            st = browser_client.CLIENT.call("state", timeout=8)
        except browser_client.BrowserError:      # silent-ok: 4 秒一次的看门轮询，浏览器没起／没回话就跳过，下一轮再看；报出来只会把日志刷满
            return
        if st.get("title"):
            self.tip.setText(str(st["title"])[:80])
        if st.get("url") and not self.addr.hasFocus():
            self.addr.setText(str(st["url"]))

    # ---------- Qt ----------

    def showEvent(self, ev) -> None:            # noqa: N802
        super().showEvent(ev)
        self.refresh()
        self._timer.start()

    def hideEvent(self, ev) -> None:            # noqa: N802
        super().hideEvent(ev)
        self._timer.stop()

    def resizeEvent(self, ev) -> None:          # noqa: N802
        super().resizeEvent(ev)
        if self._shot:
            pm = QPixmap(self._shot)
            if not pm.isNull():
                self.preview.setPixmap(pm.scaled(self.preview.size(),
                                                 Qt.KeepAspectRatio,
                                                 Qt.SmoothTransformation))


def show_browser(host):
    """开浏览页（S7n-3 从 main_window 搬来）：非模态、常驻复用，要能一边聊一边看。

    每次抬起来都重读一遍装机状态（可能刚在设置里装完/卸掉），页面本身是同一个实例，
    地址栏里刚敲的字还在。
    """
    win = getattr(host, "browse_win", None)
    if win is None:
        win = open_browser(host)
        host.browse_win = win
    page = getattr(win, "_page", None)
    if page is not None:
        page.refresh()
    win.show()
    win.raise_()
    win.activateWindow()
    return win


def open_browser(parent):
    """弹浏览页。非模态、常驻复用：要能边干活边把窗口摆出来看。"""
    win = QDialog(parent)
    win.setObjectName("browserWindow")
    win.setWindowTitle("Halm · 浏览")
    win.setModal(False)
    win.resize(1000, 760)
    v = QVBoxLayout(win)
    v.setContentsMargins(0, 0, 0, 0)
    page = BrowserPage(win)
    v.addWidget(page)
    win._page = page
    return win
