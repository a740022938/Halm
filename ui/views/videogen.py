"""出视频页：人自己按的那一块（13o）。

**为什么 AI 能出视频了还要这一页。** 跟出图页同一个理由：AI 出片是「一句话换一段」，
参数由它猜；人想自己定尺寸、帧数、fps、种子、想看着进度、想在跑偏时**立刻停掉**——
这是自由度的事。两个入口共用同一条链路、同一把锁（`core/videogen.py`）。

**这一页比出图页多了两样东西，因为视频的性质不一样：**
  * **进度条**——出图一条请求到底（`/sdapi/v1/txt2img`），视频是作业制，天生能报
    `stage / completed / total`。一条片子几分钟到十几分钟，只写「等着」等于把人晾着。
  * **停**——出图没做完就没做完，视频要是不想等了，必须能停（走 `/sdcpp/v1/jobs/<id>/cancel`），
    不然只能干等或等它把内存撑爆。

**预览为什么是首帧。** 壳里没有视频解码器（QtMultimedia 没打进产物），所以在窗口里
「播」是做不到的；抽一帧当缩略图（ffmpeg 在 freedl 的引擎目录里），要看整段就交给
系统播放器。别骗人：页面上写清「点了播是外部播放器打开」。
"""
from __future__ import annotations

import glob
import os
import subprocess
import time
from pathlib import Path

from PySide6.QtCore import Qt, QThread, QTimer, Signal
from PySide6.QtGui import QPixmap
from PySide6.QtWidgets import (
    QComboBox, QDialog, QGridLayout, QHBoxLayout, QLabel, QLineEdit, QPlainTextEdit,
    QProgressBar, QVBoxLayout, QWidget,
)

from core import videogen
from core.infra import home
from ui.widgets import kit

PRESETS = (("512×320", 512, 320), ("640×384", 640, 384), ("768×448", 768, 448))

# 引擎有变化时总线上的事件名（与出图页同一个串：发的人只有一个，收的有两处）
ENGINE_EVENT = "engine.changed"


def _bus_subscribe(fn) -> int:
    """引擎真有变化时叫我一声（S7m-2c-13q）。拿不到总线就不订，别带崩这一页。"""
    try:
        from ui.shell.adapter import KERNELS
        return KERNELS.watch(fn)
    except Exception:                               # silent-ok: 纯页面自测时总线没装配
        return 0


def _bus_unsubscribe(tok) -> None:
    if not tok:
        return
    try:
        from ui.shell.adapter import KERNELS
        KERNELS.unwatch(tok)
    except Exception:                               # silent-ok: 退订失败不值得带崩关窗
        return


def find_ffmpeg() -> str:
    """壳里自带的那份 ffmpeg（freedl 引擎目录里）；找不到就返回空串。"""
    root = Path(home.ROOT) / "engines"
    for pat in ("freedl/**/ffmpeg.exe", "freedl/**/ffmpeg"):
        got = glob.glob(str(root / pat), recursive=True)
        if got:
            return got[0]
    return ""


class _Worker(QThread):
    """一次出片。**必须离开 UI 线程**：一条片子几分钟，主线程等它整个窗口就死了。"""

    progress = Signal(dict, str)
    done = Signal(dict)
    failed = Signal(str)

    def __init__(self, kw: dict, parent=None):
        super().__init__(parent)
        self.kw = kw

    def run(self) -> None:
        try:
            kw = dict(self.kw)
            kw["on_progress"] = lambda pr, st: self.progress.emit(dict(pr), st)
            self.done.emit(videogen.generate(**kw))
        except videogen.VideoError as e:
            self.failed.emit(str(e))
        except Exception as e:                      # noqa: BLE001
            self.failed.emit(f"{type(e).__name__}: {e}")


class VideoGenPage(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        self._worker: _Worker | None = None
        self._t0 = 0.0
        self._thumb = ""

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

        self.fix_btn = kit.button("去引擎中心", "ghost")
        self.fix_btn.setVisible(False)
        self.fix_btn.clicked.connect(self._open_engine)
        left.addWidget(self.fix_btn, 0, Qt.AlignLeft)

        left.addWidget(QLabel("拍什么（提示词）"))
        self.prompt = QPlainTextEdit()
        self.prompt.setPlaceholderText("主体 + 动作 + 场景 + 光线 + 运镜，一句就够。\n"
                                       "例：木桌上一颗红苹果，镜头缓慢推近，柔光，浅景深")
        self.prompt.setFixedHeight(72)
        left.addWidget(self.prompt)

        self.neg = QLineEdit()
        self.neg.setPlaceholderText("不要出现什么（可空）：文字, 水印, 抖动, 变形")
        left.addWidget(self.neg)

        grid = QGridLayout()
        grid.setSpacing(6)
        for i, (label, w, h) in enumerate(PRESETS):
            b = kit.button(label, "ghost")
            b.clicked.connect(lambda _=False, w=w, h=h: (self.width.setValue(w),
                                                         self.height.setValue(h)))
            grid.addWidget(b, 0, i)
        left.addLayout(grid)

        size = QHBoxLayout()
        size.setSpacing(8)
        size.addWidget(QLabel("宽"))
        self.width = kit.NumberField(512, 128, 1536, 32, "px")
        size.addWidget(self.width, 1)
        size.addWidget(QLabel("高"))
        self.height = kit.NumberField(320, 128, 1536, 32, "px")
        size.addWidget(self.height, 1)
        left.addLayout(size)

        clip = QHBoxLayout()
        clip.setSpacing(8)
        clip.addWidget(QLabel("帧数"))
        self.frames = kit.NumberField(25, 9, 121, 4)
        clip.addWidget(self.frames, 1)
        clip.addWidget(QLabel("fps"))
        self.fps = kit.NumberField(24, 8, 30, 1)
        clip.addWidget(self.fps, 1)
        self.dur = QLabel("")
        self.dur.setObjectName("browseTip")
        clip.addWidget(self.dur, 1)
        left.addLayout(clip)

        more = QHBoxLayout()
        more.setSpacing(8)
        more.addWidget(QLabel("步数"))
        self.steps = kit.NumberField(8, 1, 40, 1)
        more.addWidget(self.steps, 1)
        more.addWidget(QLabel("cfg"))
        self.cfg = QLineEdit("1.0")
        self.cfg.setFixedWidth(56)
        more.addWidget(self.cfg)
        more.addWidget(QLabel("种子"))
        self.seed = QLineEdit("")
        self.seed.setPlaceholderText("-1 = 随机")
        self.seed.setFixedWidth(90)
        more.addWidget(self.seed)
        left.addLayout(more)

        tail = QHBoxLayout()
        tail.setSpacing(8)
        tail.addWidget(QLabel("格式"))
        self.fmt = QComboBox()
        self.fmt.addItems(["webm", "avi"])
        self.fmt.setToolTip("webm：浏览器/播放器直接能放，体积小；avi：老爷机也能放，体积大")
        self.fmt.setFixedWidth(90)
        tail.addWidget(self.fmt)
        keep_lbl = QLabel("出完留着引擎")
        keep_tip = ("留着：下一段快不少；关掉：出完立刻把显存还回去，"
                    "但下一段又要等它读一遍 22.7G 权重")
        keep_lbl.setToolTip(keep_tip)
        self.keep = kit.Switch(False)
        self.keep.setToolTip(keep_tip)
        tail.addWidget(keep_lbl)
        tail.addWidget(self.keep)
        tail.addStretch(1)
        left.addLayout(tail)

        # 进度：视频比出图多这一条，见文件头注释。
        # 阶段文字单独一格、条里只放百分比——挤一条里时中文会被填充色压住看不清。
        bar_row = QHBoxLayout()
        bar_row.setSpacing(8)
        self.stage_lb = QLabel("还没开始")
        self.stage_lb.setObjectName("browseTip")
        self.stage_lb.setMinimumWidth(132)
        bar_row.addWidget(self.stage_lb)
        self.bar = QProgressBar()
        self.bar.setRange(0, 100)
        self.bar.setValue(0)
        self.bar.setTextVisible(True)
        self.bar.setFormat("%p%")
        self.bar.setFixedHeight(14)
        bar_row.addWidget(self.bar, 1)
        left.addLayout(bar_row)

        act = QHBoxLayout()
        act.setSpacing(8)
        self.go_btn = kit.button("开始出视频", "primary")
        self.go_btn.clicked.connect(self._go)
        self.stop_btn = kit.button("停", "ghost")
        self.stop_btn.setEnabled(False)
        self.stop_btn.setToolTip("让引擎自己收尾（不硬断进程，免得写出半截文件）")
        self.stop_btn.clicked.connect(self._stop)
        self.dir_btn = kit.button("打开视频库", "ghost")
        self.dir_btn.clicked.connect(self._open_dir)
        act.addWidget(self.go_btn)
        act.addWidget(self.stop_btn)
        act.addWidget(self.dir_btn)
        act.addStretch(1)
        self.timer_lbl = QLabel("")
        self.timer_lbl.setObjectName("browseTip")
        act.addWidget(self.timer_lbl)
        left.addLayout(act)

        self.log = QPlainTextEdit()
        self.log.setReadOnly(True)
        self.log.setPlaceholderText("每一步都记在这儿：谁被停了、片存哪、卡在哪一段")
        left.addWidget(self.log, 1)
        leftw = QWidget()
        leftw.setLayout(left)
        leftw.setFixedWidth(430)
        root.addWidget(leftw)

        # ---------------- 右：看
        right = QVBoxLayout()
        right.setSpacing(8)
        self.preview = QLabel("还没出片。左边写好提示词，点「开始出视频」。\n\n"
                              "第一次会慢：要先把 22.7G 权重读进来（实测首条约 2 分钟才出 1 秒片）。\n"
                              "画面和声音是一次生成出来的（LTX-2.3 音视频同出）。")
        self.preview.setObjectName("browseShot")
        self.preview.setAlignment(Qt.AlignCenter)
        self.preview.setWordWrap(True)
        self.preview.setMinimumHeight(300)
        right.addWidget(self.preview, 1)

        play_row = QHBoxLayout()
        play_row.setSpacing(8)
        self.play_btn = kit.button("用系统播放器打开", "ghost")
        self.play_btn.setVisible(False)
        self.play_btn.setToolTip("壳里没有视频解码器，整段交给系统播放器；这里只给首帧")
        self.play_btn.clicked.connect(self._play)
        play_row.addWidget(self.play_btn)
        play_row.addStretch(1)
        right.addLayout(play_row)

        self.foot = QLabel("")
        self.foot.setObjectName("browseTip")
        self.foot.setWordWrap(True)
        right.addWidget(self.foot)
        root.addLayout(right, 1)

        self._tick = QTimer(self)
        self._tick.setInterval(1000)
        self._tick.timeout.connect(self._elapsed)
        # 帧数/fps 一动就把「≈X 秒」重算——不然人得自己心算片长
        if hasattr(self.frames, "valueChanged"):
            self.frames.valueChanged.connect(self._upd_dur)
        if hasattr(self.fps, "valueChanged"):
            self.fps.valueChanged.connect(self._upd_dur)
        self._upd_dur()
        self.refresh()
        # 引擎装完/卸完/切版后这页跟着变（同出图页）：不然人装好了回来还看着红字
        self._bus_tok = _bus_subscribe(self._on_engine)

    # ---------- 状态 ----------

    def _on_engine(self, ev: dict = None) -> None:
        """只认引擎那一种事件：对话流也在同一条总线上，全重算等于白扫模型目录。"""
        if str((ev or {}).get("type") or "") != ENGINE_EVENT:
            return
        self.refresh()

    def refresh(self) -> None:
        st = videogen.status()
        if st["ok"]:
            if st["running"] and st["flavor"] == "video":
                where = "在跑（视频那套参数）"
            elif st["running"]:
                where = "在跑（出图那套参数，出片时会重起）"
            else:
                where = "空闲（出片时自动起）"
            busy = " · 正在出一条" if st["busy"] else ""
            self.head.setText(f"{st['engine']}:{st['port']} · {where}{busy}")
            self.head.setProperty("state", "ok")
            self.fix_btn.setVisible(False)
            self.go_btn.setEnabled(self._worker is None)
        else:
            self.head.setText("现在出不了视频：" + st["why"])
            self.head.setProperty("state", "bad")
            self.fix_btn.setVisible(bool(st.get("kind")))
            self.fix_btn.setToolTip(st["why"])
            self.go_btn.setEnabled(False)
        self.head.style().unpolish(self.head)
        self.head.style().polish(self.head)

    def _open_engine(self) -> None:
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

    def _upd_dur(self) -> None:
        try:
            fr = int(self.frames.value())
            fp = max(1, int(self.fps.value()))
            self.dur.setText(f"≈ {fr / fp:.1f} 秒")
        except Exception:                          # noqa: BLE001  silent-ok: 只是界面上一句预估，算不出来就不显示
            self.dur.setText("")

    def _elapsed(self) -> None:
        if not self._t0:
            return
        s = int(time.time() - self._t0)
        note = "（首次要读 22.7G 权重，慢是正常的）" if s > 90 else ""
        self.timer_lbl.setText(f"已等 {s}s{note}")

    def _on_progress(self, pr: dict, status: str) -> None:
        stage = str(pr.get("stage", "") or "")
        done = pr.get("completed")
        total = pr.get("total")
        unit = pr.get("unit") or ""
        pct = -1
        if isinstance(done, (int, float)) and isinstance(total, (int, float)) and total:
            pct = int(max(0, min(100, round(100.0 * done / total))))
        elif stage in ("encoding", "decoding", "saving"):
            pct = 100
        if pct >= 0:
            self.bar.setValue(pct)
        label = {"loading": "读权重", "sampling": "采样", "decoding": "解码",
                 "encoding": "封装", "queued": "排队"}.get(stage, stage or status)
        if isinstance(done, (int, float)) and isinstance(total, (int, float)):
            self.stage_lb.setText(f"{label} {done}/{total}{unit}")
        else:
            self.stage_lb.setText(label)

    # ---------- 动作 ----------

    def _go(self) -> None:
        if self._worker is not None:
            self._say("上一段还在出，等它回来（或点「停」）")
            return
        prompt = self.prompt.toPlainText().strip()
        if not prompt:
            self._say("提示词是空的：先写要拍什么")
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
              "frames": self.frames.value(), "fps": self.fps.value(),
              "steps": self.steps.value(), "cfg": cfg,
              "seed": None if seed < 0 else seed,
              "fmt": self.fmt.currentText(), "keep_engine": self.keep.isChecked()}

        self.go_btn.setEnabled(False)
        self.stop_btn.setEnabled(True)
        self.bar.setValue(0)
        self.stage_lb.setText("准备中")
        self._t0 = time.time()
        self._tick.start()
        self.timer_lbl.setText("已等 0s")
        self._say(f"开始：{kw['width']}×{kw['height']} · {kw['frames']} 帧 @{kw['fps']}fps · "
                  f"{kw['steps']} 步 · {kw['fmt']}")
        self._say("出片前会停本地大模型腾显存，出完自动拉回（对话会等它加载完）")

        self._worker = _Worker(kw, self)
        self._worker.progress.connect(self._on_progress)
        self._worker.done.connect(self._on_done)
        self._worker.failed.connect(self._on_fail)
        self._worker.finished.connect(self._on_finish)
        self._worker.start()

    def _stop(self) -> None:
        if videogen.cancel():
            self._say("已请求停止：让引擎自己收尾（不会立刻生效，等它把这一段收干净）")
            self.stop_btn.setEnabled(False)
        else:
            self._say("没有正在跑的作业可停")

    def _on_done(self, res: dict) -> None:
        self._tick.stop()
        self.timer_lbl.setText("")
        self.bar.setValue(100)
        self.stage_lb.setText("出好了")
        secs = res["frames"] / max(1, res["fps"])
        self._say(f"出好了：{res['w']}×{res['h']} · {res['frames']} 帧 "
                  f"（≈{secs:.1f} 秒）· 用时 {res['seconds']}s")
        self._say("  " + res["path"])
        if res.get("paused"):
            self._say("停过并已拉回：" + "、".join(res["paused"]))
        self._show(res["path"])
        self.foot.setText(f"{res['frames']} 帧 · 用时 {res['seconds']}s · "
                          f"{res['w']}×{res['h']} · {res['fmt']} · 视频库 {Path(res['path']).parent}")

    def _on_fail(self, why: str) -> None:
        self._tick.stop()
        self.timer_lbl.setText("")
        self.stop_btn.setEnabled(False)
        self.bar.setValue(0)
        self.stage_lb.setText("没成")
        self._say("没成：" + why)
        self.foot.setText("这次没出来：" + why)

    def _on_finish(self) -> None:
        self._worker = None
        self.stop_btn.setEnabled(False)
        self.refresh()

    # ---------- 展示 ----------

    def _show(self, path: str) -> None:
        """抽首帧当缩略图。抽不出来就只报路径——**不许拿假的画面充数**。"""
        ff = find_ffmpeg()
        if ff:
            out = Path(videogen.out_dir()) / (Path(path).stem + ".thumb.png")
            try:
                subprocess.run([ff, "-y", "-loglevel", "error", "-i", str(path),
                                "-frames:v", "1", str(out)],
                               check=False, timeout=30)
            except Exception as e:                 # noqa: BLE001
                self._say(f"抽首帧失败（不影响片子）：{e}")
            else:
                if out.is_file():
                    self._paint(str(out))
        self.play_btn.setVisible(True)
        self.play_btn.setProperty("file", str(path))

    def _paint(self, img: str) -> None:
        pm = QPixmap(img)
        if pm.isNull():
            return
        self._thumb = img
        self.preview.setPixmap(pm.scaled(self.preview.width() or 640,
                                         self.preview.height() or 300,
                                         Qt.KeepAspectRatio, Qt.SmoothTransformation))

    def _play(self) -> None:
        path = str(self.play_btn.property("file") or "")
        if not path or not os.path.isfile(path):
            self._say("找不到片子文件，可能已被移走")
            return
        try:
            os.startfile(path)                     # noqa: S606  只开自己刚出的那段
        except Exception as e:                     # noqa: BLE001
            self._say(f"打不开播放器：{e}")

    def _open_dir(self) -> None:
        # #50：同 imagegen —— 目录先建出来，建不出来要说原因，不能点了没反应。
        try:
            d = Path(videogen.out_dir())
            d.mkdir(parents=True, exist_ok=True)
            subprocess.Popen(["explorer", str(d)])   # noqa: S606
        except Exception as e:                     # noqa: BLE001
            self._say(f"打不开文件夹：{e}")

    # ---------- Qt ----------

    def resizeEvent(self, ev) -> None:             # noqa: N802
        super().resizeEvent(ev)
        if self._thumb:
            pm = QPixmap(self._thumb)
            if not pm.isNull():
                self.preview.setPixmap(pm.scaled(self.preview.size(), Qt.KeepAspectRatio,
                                                 Qt.SmoothTransformation))

    def closeEvent(self, ev) -> None:              # noqa: N802
        _bus_unsubscribe(getattr(self, "_bus_tok", 0))
        self._bus_tok = 0
        if self._worker is not None:
            self._worker.wait(200)                 # 出片中就直接走：进程会被引擎宿主收尾
        super().closeEvent(ev)


def show_videogen(host):
    """开自己操作的出视频页（S7n-3 从 main_window 搬来）：非模态、常驻复用。

    跟 AI 那条 `video_generate` 工具**同一条链路、同一把锁**（core/videogen.py），
    也跟出图页抢同一张卡：谁在跑，另一边就排队。
    """
    win = getattr(host, "vid_win", None)
    if win is None:
        win = open_videogen(host)
        host.vid_win = win
    page = getattr(win, "_page", None)
    if page is not None:
        page.refresh()
    win.show()
    win.raise_()
    win.activateWindow()
    return win


def open_videogen(parent):
    """弹出视频页。非模态、常驻复用：出片中也能切回去聊（只是对话这会儿可能被停工）。"""
    win = QDialog(parent)
    win.setObjectName("videogenWindow")
    win.setWindowTitle("Halm · 出视频")
    win.setModal(False)
    win.resize(1120, 780)
    v = QVBoxLayout(win)
    v.setContentsMargins(0, 0, 0, 0)
    page = VideoGenPage(win)
    v.addWidget(page)
    win._page = page
    win.show()
    return win
