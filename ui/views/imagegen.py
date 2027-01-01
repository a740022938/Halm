"""出图页：人自己按的那一块（13m）。

**为什么 AI 能出图了还要这一页。** AI 出图是「一句话换一张图」，参数由它猜；
人想自己定尺寸、步数、种子、连出几张、想看看历史图——这是自由度的事，
不能只有一条自动流水线。两入口共用同一条链路、同一把锁（`core/imagegen.py`），
所以谁在出图，另一个就排队等，不存在两边抢那张 3060。

页面只做三件事：收参数、把长任务丢到后台线程（不冻界面）、把结果摊开给人看。
起停引擎、腾显存、停完把大模型拉回来，全在服务层，这里不重复。
"""
from __future__ import annotations

import os
import subprocess
import time
from pathlib import Path

from PySide6.QtCore import Qt, QThread, QTimer, Signal
from PySide6.QtGui import QPixmap
from PySide6.QtWidgets import (
    QDialog, QGridLayout, QHBoxLayout, QLabel, QLineEdit, QPlainTextEdit, QVBoxLayout, QWidget,
)

from core import imagegen
from ui.widgets import kit

PRESETS = (("512 方", 512, 512), ("768 方", 768, 768),
           ("768×432 横", 768, 432), ("432×768 竖", 432, 768))

# 引擎有变化时总线上的事件名（发、收两端共用这一个串，别各写一遍）
ENGINE_EVENT = "engine.changed"


def _bus_subscribe(fn) -> int:
    """引擎真有变化时叫我一声（S7m-2c-13q）。

    总线拿不到就退化成「不订」：这页少一次自动刷新，总好过整页起不来——纯页面自测
    时（没装配总线的测试脚本）就是这个场景。
    """
    try:
        from ui.shell.adapter import KERNELS
        return KERNELS.watch(fn)
    except Exception:                               # silent-ok: 总线没装配时不许带崩出图页
        return 0


def _bus_unsubscribe(tok) -> None:
    """关窗时把订阅摘掉。摘失败等于总线上留一根死线，不值得为它报错。"""
    if not tok:
        return
    try:
        from ui.shell.adapter import KERNELS
        KERNELS.unwatch(tok)
    except Exception:                               # silent-ok: 同上，关窗不该被退订拖住
        return


class _Worker(QThread):
    """一次出图。**必须离开 UI 线程**：首张要 170 秒，卡在主线程整个窗口就死了
    （13l 里那个「等首帧」的坑也是同一类：Qt 的事件循环不是用来等的）。"""

    done = Signal(dict)
    failed = Signal(str)

    def __init__(self, kw: dict, parent=None):
        super().__init__(parent)
        self.kw = kw

    def run(self) -> None:
        try:
            self.done.emit(imagegen.generate(**self.kw))
        except imagegen.ImageError as e:
            self.failed.emit(str(e))
        except Exception as e:                      # noqa: BLE001
            self.failed.emit(f"{type(e).__name__}: {e}")


class ImageGenPage(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        self._worker: _Worker | None = None
        self._t0 = 0.0
        self._shot = ""

        root = QHBoxLayout(self)
        root.setContentsMargins(16, 14, 16, 12)
        root.setSpacing(14)

        # ---------------- 左：参数
        left = QVBoxLayout()
        left.setSpacing(8)

        self.head = QLabel("")
        self.head.setObjectName("browseHead")
        self.head.setWordWrap(True)
        left.addWidget(self.head)

        # 出不了图时给一个「去修」的口子（S7m-2c-13n）：引擎没装、模型缺、清单没读到，
        # 三种都在引擎中心能解决；只写一句话让人自己找地方，等于把活推回去。
        self.fix_btn = kit.button("去引擎中心", "ghost")
        self.fix_btn.setVisible(False)
        self.fix_btn.clicked.connect(self._open_engine)
        left.addWidget(self.fix_btn, 0, Qt.AlignLeft)

        left.addWidget(QLabel("画什么（提示词）"))
        self.prompt = QPlainTextEdit()
        self.prompt.setPlaceholderText("主体 + 场景 + 风格 + 光线，一句就够。\n"
                                       "例：木桌上一颗红苹果，柔光，浅景深，写实摄影")
        self.prompt.setFixedHeight(78)
        left.addWidget(self.prompt)

        self.neg = QLineEdit()
        self.neg.setPlaceholderText("不要出现什么（可空）：文字, 水印, 变形的手")
        left.addWidget(self.neg)

        grid = QGridLayout()
        grid.setSpacing(6)
        for i, (label, w, h) in enumerate(PRESETS):
            b = kit.button(label, "ghost")
            b.clicked.connect(lambda _=False, w=w, h=h: (self.width.setValue(w),
                                                         self.height.setValue(h)))
            grid.addWidget(b, i // 2, i % 2)
        left.addLayout(grid)

        size = QHBoxLayout()
        size.setSpacing(8)
        size.addWidget(QLabel("宽"))
        self.width = kit.NumberField(512, 256, 1536, 64, "px")
        size.addWidget(self.width, 1)
        size.addWidget(QLabel("高"))
        self.height = kit.NumberField(512, 256, 1536, 64, "px")
        size.addWidget(self.height, 1)
        left.addLayout(size)

        more = QHBoxLayout()
        more.setSpacing(8)
        more.addWidget(QLabel("步数"))
        self.steps = kit.NumberField(4, 1, 60, 1)
        more.addWidget(self.steps, 1)
        more.addWidget(QLabel("张数"))
        self.count = kit.NumberField(1, 1, 4, 1)
        more.addWidget(self.count, 1)
        left.addLayout(more)

        misc = QHBoxLayout()
        misc.setSpacing(8)
        misc.addWidget(QLabel("cfg"))
        self.cfg = QLineEdit("1.0")
        self.cfg.setFixedWidth(64)
        misc.addWidget(self.cfg)
        misc.addWidget(QLabel("种子"))
        self.seed = QLineEdit("")
        self.seed.setPlaceholderText("-1 = 随机")
        self.seed.setFixedWidth(96)
        misc.addWidget(self.seed)
        misc.addStretch(1)
        keep_lbl = QLabel("出完留着引擎")
        keep_lbl.setToolTip("留着：下一张十几秒就好；关掉：出完立刻把显存还回去，"
                            "但下一张又要等它重新加载权重")
        self.keep = kit.Switch(True)
        self.keep.setToolTip("留着：下一张十几秒就好；关掉：出完立刻把显存还回去，"
                             "但下一张又要等它重新加载权重")
        misc.addWidget(keep_lbl)
        misc.addWidget(self.keep)
        left.addLayout(misc)

        act = QHBoxLayout()
        act.setSpacing(8)
        self.go_btn = kit.button("开始出图", "primary")
        self.go_btn.clicked.connect(self._go)
        self.dir_btn = kit.button("打开图库", "ghost")
        self.dir_btn.clicked.connect(self._open_dir)
        act.addWidget(self.go_btn)
        act.addWidget(self.dir_btn)
        act.addStretch(1)
        self.timer_lbl = QLabel("")
        self.timer_lbl.setObjectName("browseTip")
        act.addWidget(self.timer_lbl)
        left.addLayout(act)

        self.log = QPlainTextEdit()
        self.log.setReadOnly(True)
        self.log.setPlaceholderText("每一步都记在这儿：谁被停了、图存哪、为什么慢")
        left.addWidget(self.log, 1)
        leftw = QWidget()
        leftw.setLayout(left)
        leftw.setFixedWidth(420)
        root.addWidget(leftw)

        # ---------------- 右：看
        right = QVBoxLayout()
        right.setSpacing(8)
        self.preview = QLabel("还没出图。左边写好提示词，点「开始出图」。\n\n"
                              "第一次会慢：要先把 27G 权重读进显存（实测约 170 秒），"
                              "之后同一进程里十几秒。")
        self.preview.setObjectName("browseShot")
        self.preview.setAlignment(Qt.AlignCenter)
        self.preview.setWordWrap(True)
        self.preview.setMinimumHeight(320)
        right.addWidget(self.preview, 1)

        self.foot = QLabel("")
        self.foot.setObjectName("browseTip")
        self.foot.setWordWrap(True)
        right.addWidget(self.foot)
        root.addLayout(right, 1)

        self._tick = QTimer(self)
        self._tick.setInterval(1000)
        self._tick.timeout.connect(self._elapsed)
        self.refresh()
        # 引擎那边装完/卸完/切了版，这页要跟着变（S7m-2c-13q）：别让「装好了」只留在
        # 引擎中心那一页，人切回来还看着「还没装引擎包」——那正是打包版最容易被骂的一幕。
        self._bus_tok = _bus_subscribe(self._on_engine)

    # ---------- 状态 ----------

    def _on_engine(self, ev: dict = None) -> None:
        """引擎装完 / 卸完 / 切版 → 重算「现在能不能出图」。

        只认 `engine.changed`：总线同一个频道上还跑着对话流那些事件，全都重算一遍
        等于给每轮对话加一次目录扫描。
        """
        if str((ev or {}).get("type") or "") != ENGINE_EVENT:
            return
        self.refresh()

    def refresh(self) -> None:
        st = imagegen.status()
        if st["ok"]:
            where = "在跑" if st["running"] else "空闲（出图时自动起）"
            busy = " · 正在出一张" if st["busy"] else ""
            self.head.setText(f"{st['engine']}:{st['port']} · {where}{busy}")
            self.head.setToolTip(f"引擎 {st['engine']} · 端口 {st['port']}")
            self.head.setProperty("state", "ok")
            self.go_btn.setEnabled(self._worker is None)
            self.fix_btn.setVisible(False)
        else:
            self.head.setText("现在出不了图：" + st["why"])
            self.head.setProperty("state", "bad")
            self.go_btn.setEnabled(False)
            # 端口被别的进程占着也归这里：那也是要人去引擎页停一下的事
            self.fix_btn.setVisible(bool(st.get("kind") or st.get("stray")))
            self.fix_btn.setToolTip(st["why"])
        self.head.style().unpolish(self.head)
        self.head.style().polish(self.head)

    def _open_engine(self) -> None:
        """开「引擎与启动器」：模型缺口、引擎没装、清单没读到都在那一页解决。"""
        dlg = getattr(self, "_engine_dlg", None)
        if dlg is not None and dlg.isVisible():
            dlg.raise_()
            dlg.activateWindow()
            return
        from ui.dialogs.engine_center import EngineCenter
        from ui.shell.adapter import KERNELS
        self._engine_dlg = EngineCenter(KERNELS.cfg(), self)
        self._engine_dlg.show()

    def _say(self, text: str) -> None:
        self.log.appendPlainText(text)

    def _elapsed(self) -> None:
        if not self._t0:
            return
        s = int(time.time() - self._t0)
        note = "（首张要读 27G 权重，慢是正常的）" if s > 60 else ""
        self.timer_lbl.setText(f"已等 {s}s{note}")

    # ---------- 动作 ----------

    def _go(self) -> None:
        if self._worker is not None:
            self._say("上一张还在出，等它回来")
            return
        prompt = self.prompt.toPlainText().strip()
        if not prompt:
            self._say("提示词是空的：先写要画什么")
            self.prompt.setFocus()
            return
        try:
            seed = int((self.seed.text() or "-1").strip())
        except ValueError:
            seed = -1
        try:
            cfg = float((self.cfg.text() or "1.0").strip())
        except ValueError:
            cfg = 1.0
        kw = {"prompt": prompt, "negative": self.neg.text().strip(),
              "width": self.width.value(), "height": self.height.value(),
              "steps": self.steps.value(), "cfg": cfg,
              "seed": None if seed < 0 else seed,
              "count": self.count.value(), "keep_engine": self.keep.isChecked()}

        self.go_btn.setEnabled(False)
        self._t0 = time.time()
        self._tick.start()
        self.timer_lbl.setText("已等 0s")
        self._say(f"开始：{kw['width']}×{kw['height']} · {kw['steps']} 步 · "
                  f"{kw['count']} 张 · 种子 {'随机' if seed < 0 else seed}")
        self._say("出图前会把本地大模型停下腾显存，出完自动拉回（对话会等它加载完）")

        self._worker = _Worker(kw, self)
        self._worker.done.connect(self._on_done)
        self._worker.failed.connect(self._on_fail)
        self._worker.finished.connect(self._on_finish)
        self._worker.start()

    def _on_done(self, res: dict) -> None:
        self._tick.stop()
        self.timer_lbl.setText("")
        files = res.get("paths") or []
        self._say(f"出好了 {len(files)} 张，用时 {res['seconds']}s · "
                  f"{res['w']}×{res['h']} · {res['steps']} 步")
        for p in files:
            self._say("  " + p)
        if res.get("paused"):
            self._say("停过并已拉回：" + "、".join(res["paused"]))
        if files:
            self._show(files[0])
            self.foot.setText(f"{len(files)} 张 · 用时 {res['seconds']}s · "
                              f"{res['w']}×{res['h']} · 图库 {Path(files[0]).parent}")

    def _on_fail(self, why: str) -> None:
        self._tick.stop()
        self.timer_lbl.setText("")
        self._say("没成：" + why)
        self.foot.setText("这次没出来：" + why)

    def _on_finish(self) -> None:
        self._worker = None
        self.refresh()

    def _show(self, path: str) -> None:
        pm = QPixmap(path)
        if pm.isNull():
            self._say(f"图存下来了但读不出来：{path}")
            return
        self._shot = path
        self.preview.setPixmap(pm.scaled(self.preview.width() or 720,
                                         self.preview.height() or 320,
                                         Qt.KeepAspectRatio, Qt.SmoothTransformation))

    def _open_dir(self) -> None:
        # #50：先把目录建出来再开——否则 explorer 会打开一个完全不相干的位置，
        # 看着像「按钮点错了」。建不出来就把原因写下来。
        d = Path(imagegen.out_dir())
        try:
            d.mkdir(parents=True, exist_ok=True)
            subprocess.Popen(["explorer", str(d)])   # noqa: S606  只开自己的图库目录
        except Exception as e:                       # noqa: BLE001
            self._say(f"打不开文件夹：{e}")

    # ---------- Qt ----------

    def resizeEvent(self, ev) -> None:               # noqa: N802
        super().resizeEvent(ev)
        if self._shot:
            pm = QPixmap(self._shot)
            if not pm.isNull():
                self.preview.setPixmap(pm.scaled(self.preview.size(), Qt.KeepAspectRatio,
                                                 Qt.SmoothTransformation))

    def closeEvent(self, ev) -> None:                # noqa: N802
        _bus_unsubscribe(getattr(self, "_bus_tok", 0))
        self._bus_tok = 0
        if self._worker is not None:
            self._worker.wait(200)                   # 出图中就直接走：进程会被引擎宿主收尾
        super().closeEvent(ev)


def show_imagegen(host):
    """开自己操作的出图页（S7n-3 从 main_window 搬来）：非模态、常驻复用。

    它和 AI 那条 `image_generate` 工具是**同一条链路、同一把锁**（core/imagegen.py），
    所以这里正在出一张时，AI 那边会排队；反过来也一样。窗口不冻：出图在后台线程里
    跑，切回去聊天照常（只是大模型这会儿可能被停工了）。
    """
    win = getattr(host, "gen_win", None)
    if win is None:
        win = open_imagegen(host)
        host.gen_win = win
    page = getattr(win, "_page", None)
    if page is not None:
        page.refresh()
    win.show()
    win.raise_()
    win.activateWindow()
    return win


def open_imagegen(parent):
    """弹出图页。非模态、常驻复用：界面不冻，出图中也能切回去聊。"""
    win = QDialog(parent)
    win.setObjectName("imagegenWindow")
    win.setWindowTitle("Halm · 出图")
    win.setModal(False)
    win.resize(1120, 760)
    v = QVBoxLayout(win)
    v.setContentsMargins(0, 0, 0, 0)
    page = ImageGenPage(win)
    v.addWidget(page)
    win._page = page
    return win
