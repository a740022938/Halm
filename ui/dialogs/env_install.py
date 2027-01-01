"""安装运行环境的小窗（S7m-2c-13）：点一下开始，实时看日志，能停。

**为什么单独一个窗而不是在主窗里跑**
    装环境是分钟级的事（建 venv + 升 pip + 拉 torch 几 GB）。在主窗里跑要么把
    整个界面挂住，要么到处埋进度回调。一个模态小窗 + 后台线程最省：关掉窗也能
    停，日志留在屏上给人看「它到底卡在哪一步」。

**为什么不复用下载队列页**
    那是「下一批文件」的账本（可断点、可重试、可留历史）。装环境是有顺序的
    三个动作（建 → 升 pip → 装依赖），中间断了只能从头来，塞进下载账本只会
    让那个页面多一类「装了一半的环境」。
"""
from __future__ import annotations

import threading

from PySide6.QtCore import QThread, Signal
from PySide6.QtWidgets import (QDialog, QLabel, QPlainTextEdit, QProgressBar,
                               QVBoxLayout)

from core import tokens
from core.infra.engine import runtime_env as envm
from ui.widgets import kit


class _Runner(QThread):
    """后台装环境。日志与阶段都通过信号回主线程（跨线程直接改控件会崩）。"""
    log = Signal(str)
    stage = Signal(int, int, str)
    done = Signal(bool, dict, str)

    def __init__(self, manager, name: str, runtime, parent=None):
        super().__init__(parent)
        self.mgr = manager
        self.name = name
        self.rt = runtime
        self.stop = threading.Event()

    def run(self):                       # noqa: D102
        try:
            st = envm.install(self.mgr, self.name, self.rt,
                              log=lambda s: self.log.emit(str(s)),
                              stop_event=self.stop,
                              on_stage=lambda a, b, c: self.stage.emit(a, b, c))
            self.done.emit(True, st, "")
        except envm.EnvError as e:
            self.done.emit(False, {}, str(e))
        except Exception as e:           # 兜住一切：线程里抛出去没人接
            self.done.emit(False, {}, f"{type(e).__name__}: {e}")


class EnvInstallDialog(QDialog):
    """一台引擎的环境安装窗。`runtime` 是 manifest 的 Runtime。"""

    installed = Signal(bool)             # 装完通知外面刷新那张卡

    def __init__(self, manager, name: str, runtime, label: str = "", parent=None):
        super().__init__(parent)
        self.mgr = manager
        self.name = name
        self.rt = runtime
        self._runner = None
        self._ok = False
        self.setWindowTitle(f"安装运行环境 · {label or name}")
        self.setMinimumWidth(720)
        self.resize(760, 520)

        root = QVBoxLayout(self)
        root.setContentsMargins(tokens.SPACE["md"], tokens.SPACE["md"],
                                tokens.SPACE["md"], tokens.SPACE["md"])
        root.setSpacing(tokens.SPACE["md"])

        head = kit.Band(spacing=10)
        self.dot = QLabel("●")
        self.dot.setObjectName("engineDot")
        self.dot.setProperty("state", "warn")
        self.dot.setFixedWidth(16)
        head.add(self.dot)
        col = kit.plain(spacing=2)
        self.title = QLabel(f"安装运行环境 · {label or name}")
        self.title.setObjectName("engineName")
        col.box.addWidget(self.title)
        self.sub = QLabel(self._subtitle(runtime))
        self.sub.setObjectName("muted")
        col.box.addWidget(self.sub)
        head.add(col)
        head.stretch()
        # #39：4 条 pip 加起来是分钟级的事，而阶段文字能几分钟不变——加一格走动的
        # 秒数，人一眼就知道它还在干活（用户：「只要能感知它在活着就行」）。
        self.clock = kit.Clock("已用时 ")
        head.add(self.clock)
        root.addWidget(head)

        self.bar = QProgressBar()
        self.bar.setRange(0, 3)
        self.bar.setValue(0)
        self.bar.setTextVisible(True)
        self.bar.setFormat("等待开始")
        root.addWidget(self.bar)

        self.logs = QPlainTextEdit()
        self.logs.setReadOnly(True)
        self.logs.setMaximumBlockCount(4000)
        self.logs.setPlaceholderText("装环境的过程会一行行出现在这里")
        root.addWidget(self.logs, 1)

        foot = kit.Band(spacing=8)
        self.hint = QLabel("")
        self.hint.setObjectName("muted")
        foot.add(self.hint)
        foot.stretch()
        self.stop_btn = kit.button("停止", "quiet")
        self.stop_btn.clicked.connect(self._stop)
        self.stop_btn.setEnabled(False)
        foot.add(self.stop_btn)
        self.close_btn = kit.button("关闭", "primary")
        self.close_btn.clicked.connect(self.reject)
        foot.add(self.close_btn)
        root.addWidget(foot)

        self._start()

    # ---------- 文案 ----------

    @staticmethod
    def _subtitle(rt) -> str:
        get = (lambda k, d="": rt.get(k, d)) if isinstance(rt, dict) else \
            (lambda k, d="": getattr(rt, k, d))
        bits = ["Python 环境"]
        if get("python", ""):
            bits.append(f"要 Python {get('python')}")
        else:
            bits.append("用壳自己的解释器")
        if get("entry", ""):
            bits.append(f"入口 {get('entry')}")
        n = len(get("pip", ()) or ())
        bits.append(f"{n} 条 pip 命令" if n else "不装额外依赖")
        return " · ".join(bits)

    # ---------- 动作 ----------

    def _start(self):
        self._runner = _Runner(self.mgr, self.name, self.rt, self)
        self._runner.log.connect(self._on_log)
        self._runner.stage.connect(self._on_stage)
        self._runner.done.connect(self._on_done)
        self.stop_btn.setEnabled(True)
        self.hint.setText("正在装，别关窗")
        self.clock.start()
        self.logs.appendPlainText(f"目标目录：{envm.root_of(self.mgr, self.name)}")
        self._runner.start()

    def _stop(self):
        if self._runner is not None:
            self._runner.stop.set()
            self.hint.setText("正在停…")

    def _on_log(self, text: str) -> None:
        self.logs.appendPlainText(text)

    def _on_stage(self, step: int, total: int, label: str) -> None:
        self.bar.setRange(0, max(1, int(total)))
        self.bar.setValue(max(0, int(step) - 1))
        self.bar.setFormat(f"{label}（{step}/{total}）")

    def _on_done(self, ok: bool, st: dict, err: str) -> None:
        self._ok = bool(ok)
        self.clock.stop()
        self.bar.setRange(0, 1)
        self.bar.setValue(1 if ok else 0)
        self.bar.setFormat("装好了" if ok else "没装成")
        self.dot.setProperty("state", "ok" if ok else "bad")
        self.dot.style().unpolish(self.dot)
        self.dot.style().polish(self.dot)
        self.stop_btn.setEnabled(False)
        if ok:
            self.hint.setText(f"Python {st.get('python') or '?'} · 可以起引擎了"
                              f"（用时 {self.clock.stamp()}）")
            self.logs.appendPlainText(f"✓ 环境就绪，用时 {self.clock.stamp()}")
        else:
            self.hint.setText((err or "失败了，看上面的日志")
                              + f"（用时 {self.clock.stamp()}）")
            self.logs.appendPlainText(f"✗ {err} · 用时 {self.clock.stamp()}")
        self.installed.emit(self._ok)

    def reject(self):                    # noqa: D102 — 关窗前先停线程
        self.clock.stop()
        if self._runner is not None and self._runner.isRunning():
            self._runner.stop.set()
            self._runner.wait(3000)
        super().reject()
