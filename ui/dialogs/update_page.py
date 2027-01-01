"""设置页最后一页「更新」：壳自己查新版、下新版、装新版（#54）。

用户口径（2027-01-01）：「增加一个 Halm 自动检测更新功能，比如开启自动更新/手动更新，
新版要去哪里检测你来搞定」。

这一页只做四件事，且把边界写在脸上：

1. **手动查**（一颗按钮）：查的是 GitHub Releases 的 `latest`，两秒内要么给版本，要么
   给「试了哪几条路、每条为什么不通」——不给一句「检查失败」了事；
2. **自动查**（一个开关）：只在启动时按 `update.due()` 判一次，一天最多一次；自动这条路
   **只报告不安装**；
3. **下**：落到 `data/tmp/`，下完核体积、有摘要就逐字节核；
4. **装**：静默 `/S`。这颗按钮是唯一会真动用户机器的地方，所以它前面必须已经下好、
   校验通过——没下完就点不着。

不做的：不做增量、不做后台常驻轮询、不替用户点「安装」。
"""
from __future__ import annotations

import threading
import time

from PySide6.QtCore import Qt, QThread, Signal
from PySide6.QtWidgets import (
    QHBoxLayout, QLabel, QMessageBox, QPlainTextEdit, QVBoxLayout, QWidget,
)

from core.infra import config, update
from ui.widgets import kit


class _Check(QThread):
    done = Signal(dict)

    def run(self) -> None:                     # noqa: D401
        try:
            self.done.emit(update.check(config.APP_VERSION))
        except Exception as e:                 # noqa: BLE001
            self.done.emit({"ok": False, "error": f"{type(e).__name__}: {e}",
                            "current": config.APP_VERSION, "newer": False, "asset": {}})


class _Down(QThread):
    line = Signal(str)
    done = Signal(dict)

    def __init__(self, asset: dict, parent=None):
        super().__init__(parent)
        self.asset = dict(asset or {})
        self._stop = threading.Event()

    def stop(self) -> None:
        self._stop.set()

    def run(self) -> None:                     # noqa: D401
        try:
            self.done.emit(update.download(self.asset, log=self.line.emit,
                                           stop=self._stop))
        except Exception as e:                 # noqa: BLE001
            self.done.emit({"ok": False, "path": "", "error": f"{type(e).__name__}: {e}"})


class UpdatePanel(QWidget):
    """设置里那一页：版本 + 自动更新开关 + 检查/下载/安装 + 现场日志。"""

    def __init__(self, cfg: dict, on_changed=None, parent=None):
        super().__init__(parent)
        self.cfg = cfg or {}
        self._on_changed = on_changed
        self._checker = None
        self._downer = None
        self._asset: dict = {}
        self._file = ""

        lay = QVBoxLayout(self)
        lay.setContentsMargins(12, 12, 12, 12)
        lay.setSpacing(12)

        card_ver = kit.Card("版本", note="查的是 GitHub Releases 的 latest；"
                                        "国内直连不通会自己换通道，换了几条、为什么不通都写在下面")
        self.ver_now = QLabel()
        self.ver_now.setObjectName("kitCardNote")
        row = kit.plain(False, spacing=8)
        self.btn_check = kit.button("检查更新", "primary", self)
        self.btn_check.clicked.connect(self.check_now)
        row.box.addWidget(self.btn_check)
        row.box.addStretch(1)
        self.btn_down = kit.button("下载", "ghost", self)
        self.btn_down.setEnabled(False)
        self.btn_down.clicked.connect(self.download_now)
        self.btn_install = kit.button("下载并安装", "ghost", self)
        self.btn_install.setEnabled(False)
        self.btn_install.clicked.connect(self.install_now)
        row.box.addWidget(self.btn_down)
        row.box.addWidget(self.btn_install)
        card_ver.add(self.ver_now)
        card_ver.add(row)
        self.say_ver = QLabel("还没查过")
        self.say_ver.setObjectName("kitCardNote")
        self.say_ver.setWordWrap(True)
        card_ver.add(self.say_ver)

        card_auto = kit.Card("自动更新", note="只检查，不安装：有新版本弹一条气泡，装不装你点这一页")
        self.sw = kit.Switch(bool((self.cfg.get("update") or {}).get("auto", True)))
        self.sw.toggled.connect(self._auto_changed)
        card_auto.add_row("启动时自动检查（一天一次）", self.sw,
                          hint="查完会把时间写进配置，同一天不重复问")

        card_log = kit.Card("现场", note="下载与校验的每一句都在这里，装之前先看这行有没有红字")
        self.log = QPlainTextEdit()
        self.log.setReadOnly(True)
        self.log.setMaximumBlockCount(500)
        self.log.setMinimumHeight(120)
        card_log.add(self.log)

        for c in (card_ver, card_auto, card_log):
            lay.addWidget(c)
        lay.addStretch(1)
        self._sync_now()

    # ---------- 给设置窗用的值 ----------
    def update_values(self) -> dict:
        old = dict(self.cfg.get("update") or {})
        old["auto"] = bool(self.sw.isChecked())
        return old

    # ---------- 内部 ----------
    def _auto_changed(self, on: bool) -> None:
        up = dict(self.cfg.get("update") or {})
        up["auto"] = bool(on)
        self.cfg["update"] = up
        if self._on_changed:
            self._on_changed()

    def _sync_now(self) -> None:
        self.ver_now.setText(f"当前版本：<b>v{config.APP_VERSION}</b> · "
                             f"检测源：github.com/{update.REPO}/releases")

    def _say(self, text: str) -> None:
        self.say_ver.setText(text)

    def _log(self, line: str) -> None:
        self.log.appendPlainText(str(line))

    def _busy(self, on: bool) -> None:
        self.btn_check.setEnabled(not on)
        self.btn_down.setEnabled(not on and bool(self._asset))
        self.btn_install.setEnabled(not on and bool(self._file))

    # ---------- 三个动作 ----------
    def check_now(self) -> None:
        if self._checker is not None and self._checker.isRunning():
            return
        self._busy(True)
        self._say("正在问上游…")
        self._checker = _Check(self)
        self._checker.done.connect(self._checked)
        self._checker.start()

    def _checked(self, res: dict) -> None:
        up = dict(self.cfg.get("update") or {})
        up["last_check"] = time.time()
        self.cfg["update"] = up
        if not res.get("ok"):
            self._asset, self._file = {}, ""
            self._busy(False)
            self._say(f"查不了：{res.get('error') or '未知原因'}")
            self._log(f"检查失败：{res.get('error') or ''}")
            return
        self._asset = res.get("asset") or {}
        if res.get("newer"):
            size = int(self._asset.get("size") or 0)
            self._say(f"有新版本：<b>v{res['latest']}</b>（现在 v{res['current']}）"
                      + (f" · 安装包 {size / 1048576:.1f} MB" if size else "")
                      + (" · 上游这次没挂安装包" if not self._asset else ""))
            self._log(f"上游最新 {res.get('tag')} ← {res.get('source')}")
        else:
            self._say(f"已是最新（v{res['current']}）")
            self._log(f"上游最新 {res.get('tag')}，不比当前新")
        if self._on_changed:
            self._on_changed()
        self._busy(False)

    def download_now(self) -> None:
        if not self._asset or (self._downer is not None and self._downer.isRunning()):
            return
        self._busy(True)
        self._say("正在下载…")
        self._downer = _Down(self._asset, self)
        self._downer.line.connect(self._log)
        self._downer.done.connect(self._downloaded)
        self._downer.start()

    def _downloaded(self, res: dict) -> None:
        self._file = res.get("path") or ""
        self._busy(False)
        if not res.get("ok"):
            self._say(f"没下成：{res.get('error') or ''}")
            self._log(f"下载失败：{res.get('error') or ''}")
            return
        how = "摘要一致" if res.get("checked") else "上游没给摘要，只核了体积"
        self._say(f"下好了（{how}）· 点「下载并安装」就静默装")
        self._log(f"落盘 {res.get('path')}")

    def install_now(self) -> None:
        if not self._file:
            return
        ok = QMessageBox.question(
            self, "装新版",
            f"现在静默安装：\n{self._file}\n\n装的过程中壳会退出，装完自己起来。",
            QMessageBox.Yes | QMessageBox.No, QMessageBox.No)
        if ok != QMessageBox.Yes:
            return
        if not update.install(self._file):
            self._say("安装器起不来：文件没了或不是 exe")
            return
        self._say("安装器已经起来了，壳这就退")
        win = self.window()
        if hasattr(win, "_quitting"):
            win._quitting = True
        if hasattr(win, "close"):
            win.close()


__all__ = ["UpdatePanel"]
