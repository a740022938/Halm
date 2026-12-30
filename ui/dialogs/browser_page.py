"""设置页第五页「浏览器」：一个开关，按需装、随时卸（13l）。

**为什么这一页存在**：浏览器包是 400MB 的独立运行环境，不该焊在 exe 里。
所以壳保持轻，用的人点一下装、不用就卸；这一页就是那个开关。

三条必须说明白的事（页面上也照这个写）：
1. 装在哪儿 —— `engines/webview`，跟壳分开；
2. 卸了留什么 —— 浏览数据在 `data/browser`，卸载默认**不删**；
3. 装完怎么算好 —— 真跑一次导入检查，不是「文件放下就算装好」。
"""
from __future__ import annotations

import threading

from PySide6.QtCore import Qt, QThread, Signal
from PySide6.QtWidgets import (
    QLabel, QMessageBox, QPlainTextEdit, QVBoxLayout, QWidget,
)

from core import browser_pack
from ui.widgets import kit


class _Install(QThread):
    line = Signal(str)
    stage = Signal(int, int, str)
    done = Signal(bool, str)

    def __init__(self, mode: str = "install", parent=None):
        super().__init__(parent)
        self.mode = mode
        self._stop = threading.Event()

    def stop(self) -> None:
        self._stop.set()

    def run(self) -> None:                     # noqa: D401
        try:
            if self.mode == "uninstall":
                browser_pack.uninstall(keep_profile=True)
                self.done.emit(True, "卸载完成（浏览数据保留在 data/browser）")
                return
            st = browser_pack.install(log=self.line.emit, stop_event=self._stop,
                                      on_stage=lambda a, b, c: self.stage.emit(a, b, c))
            self.done.emit(True, f"装好了：PySide6 {st['version']} · {st['size_mb']} MB")
        except Exception as e:                 # noqa: BLE001
            self.done.emit(False, f"{type(e).__name__}: {e}")


class BrowserPanel(QWidget):
    """设置页那一页：状态 + 安装 / 卸载 + 现场日志。"""

    def __init__(self, on_changed=None, parent=None):
        super().__init__(parent)
        self._task = None
        self._on_changed = on_changed

        lay = QVBoxLayout(self)
        lay.setContentsMargins(12, 12, 12, 12)
        lay.setSpacing(12)

        self.head = QLabel("")
        self.head.setObjectName("browseState")
        self.head.setWordWrap(True)
        lay.addWidget(self.head)

        note = QLabel(browser_pack.NOTICE + "\n"
                      "浏览数据（登录态、收藏）在 data/browser，卸载不删。")
        note.setObjectName("muted")
        note.setWordWrap(True)
        lay.addWidget(note)

        row = kit.Band(spacing=8)
        self.install_btn = kit.button("安装浏览器", "primary")
        self.install_btn.clicked.connect(lambda: self._start("install"))
        self.reinstall_btn = kit.button("重装", "ghost")
        self.reinstall_btn.clicked.connect(lambda: self._start("install"))
        self.uninstall_btn = kit.button("卸载", "ghost")
        self.uninstall_btn.setToolTip("删掉 engines/webview；你的登录态和收藏不动")
        self.uninstall_btn.clicked.connect(self._confirm_uninstall)
        self.probe_btn = kit.button("检查能不能用", "ghost")
        self.probe_btn.clicked.connect(self._probe)
        for b in (self.install_btn, self.reinstall_btn, self.uninstall_btn,
                  self.probe_btn):
            row.add(b)
        row.stretch()
        lay.addWidget(row)

        self.where = QLabel("")
        self.where.setObjectName("muted")
        self.where.setWordWrap(True)
        self.where.setTextInteractionFlags(Qt.TextSelectableByMouse)
        lay.addWidget(self.where)

        self.log = QPlainTextEdit()
        self.log.setReadOnly(True)
        self.log.setPlaceholderText("装的时候这里滚 pip 的实时输出；装完会写一行结论")
        lay.addWidget(self.log, 1)

        self.refresh()

    # ---------- 状态

    def refresh(self) -> None:
        st = browser_pack.state()
        if st["status"] == "installed":
            self.head.setText(f"已安装 · PySide6 {st['version']} · {st['size_mb']} MB · "
                              f"装于 {st.get('installed_at') or '—'}")
            self.head.setProperty("state", "ok")
            self.install_btn.setEnabled(False)
            self.reinstall_btn.setEnabled(True)
            self.uninstall_btn.setEnabled(True)
        elif st["status"] == "broken":
            self.head.setText("装坏了：" + (st.get("why") or "建议重装"))
            self.head.setProperty("state", "bad")
            self.install_btn.setEnabled(True)
            self.reinstall_btn.setEnabled(True)
            self.uninstall_btn.setEnabled(True)
        else:
            # 别在这里写「约 400MB」——实测装完是 662 MB，两句对不上会让人以为装漏了。
            # 具体体积由下面那段说明（实测 662 MB）负责，这里只讲状态。
            self.head.setText("未安装（没装就没有浏览器；装好约 662 MB）")
            self.head.setProperty("state", "none")
            self.install_btn.setEnabled(True)
            self.reinstall_btn.setEnabled(False)
            self.uninstall_btn.setEnabled(False)
        self.head.style().unpolish(self.head)
        self.head.style().polish(self.head)
        self.where.setText(browser_pack.where())

    def _busy(self, on: bool) -> None:
        for b in (self.install_btn, self.reinstall_btn, self.uninstall_btn,
                  self.probe_btn):
            b.setEnabled(not on)
        if not on:
            self.refresh()

    # ---------- 动作

    def _start(self, mode: str) -> None:
        if self._task is not None and self._task.isRunning():
            self.log.appendPlainText("上一次还没跑完，等一下")
            return
        if mode == "install":
            st = browser_pack.state()
            if st["status"] == "installed":
                self.log.appendPlainText("已经装好了，要重来先卸载")
                return
        self.log.clear()
        self._busy(True)
        self._task = _Install(mode, self)
        self._task.line.connect(self.log.appendPlainText)
        self._task.stage.connect(
            lambda a, b, c: self.log.appendPlainText(f"[{a}/{b}] {c}"))
        self._task.done.connect(self._finished)
        self._task.start()

    def _finished(self, ok: bool, msg: str) -> None:
        self.log.appendPlainText(("✓ " if ok else "✗ ") + msg)
        self._busy(False)
        if ok and self._on_changed is not None:
            self._on_changed()

    def _confirm_uninstall(self) -> None:
        st = browser_pack.state()
        r = QMessageBox.question(
            self, "卸载浏览器",
            f"要删掉这个目录吗？\n{st['dir']}\n（{st['size_mb']} MB）\n\n"
            "你的登录状态和收藏在 data/browser，不会被动。",
            QMessageBox.Yes | QMessageBox.No, QMessageBox.No)
        if r == QMessageBox.Yes:
            self._start("uninstall")

    def _probe(self) -> None:
        self.log.appendPlainText("在查它到底能不能跑（起一次导入检查）…")
        ok, why = browser_pack.probe()
        self.log.appendPlainText(("✓ 能用：" if ok else "✗ 用不了：") + why)
        self.refresh()
