# -*- coding: utf-8 -*-
"""下载队列（S7m-2c-10）：把大文件拉下来这件事，壳里也有一页。

引擎包走的是自己的安装链路（`release.install`：问版本、挑资产、校验、解压、切版），
那一页在引擎卡上。这一页管的是另一类：**模型权重、或者你手上任何一个直链**。
LocModel 那种做法是「列出来、能续、能看速度」，这边照办，只是规矩更硬：

1. **账本落盘**（`data/downloads.json`）：关掉壳再开，下到 61% 的那条还在，接着跑；
2. **一次只跑一条**：几条 40G 的模型同时下，磁盘和带宽都成瓶颈，进度还会互相拖；
3. **失败了不装死**：写清最后一句原因，点「重试」直接再排一次；
4. **不给你看不见的东西**：目标目录、已下/总大小、速度都在行上写着。

进度条用 `kit.Progress`（3px 那条），数字在右边那行字里——和壳里其它地方一个写法。
"""
from __future__ import annotations

import os
import time
from pathlib import Path

from PySide6.QtCore import Qt, QThread, Signal
from PySide6.QtGui import QFontMetrics
from PySide6.QtWidgets import (QDialog, QFileDialog, QFrame, QLabel, QLineEdit,
                               QMessageBox, QScrollArea, QSizePolicy, QVBoxLayout,
                               QWidget)

from core import tokens
from core.infra import config
from core.infra.engine import downloader as dl
from core.infra import diskeval
from core.infra.engine import tasks
from ui.widgets import kit


class _Run(QThread):
    """跑一条任务。进度走信号回主线程——下载线程里不碰界面。"""

    tick = Signal(str, int, int, float)      # id, 已下, 总共, 速度
    done = Signal(str, bool, str)            # id, 成没成, 一句话

    def __init__(self, task: dict, parent=None):
        super().__init__(parent)
        self.task = dict(task or {})
        self._stop = None

    def stop(self) -> None:
        import threading
        if self._stop is not None:
            self._stop.set()

    def run(self) -> None:
        import threading
        tid = self.task.get("id") or ""
        self._stop = threading.Event()
        dest = str(self.task.get("dest") or "")
        urls = [self.task.get("url")] if self.task.get("url") else []

        def on_tick(done, total, speed, segs=None):
            self.tick.emit(tid, int(done or 0), int(total or 0), float(speed or 0.0))

        try:
            Path(dest).parent.mkdir(parents=True, exist_ok=True)
            ok, detail = dl.download_engine(
                urls, dest, sha256=(self.task.get("sha256") or None),
                on_tick=on_tick, stop_event=self._stop)
        except Exception as e:                # noqa: BLE001 下载线程里什么错都可能冒，回执说清楚
            ok, detail = False, f"{type(e).__name__}: {e}"
        self.done.emit(tid, bool(ok), str(detail or ""))


class _NewTask(QDialog):
    """新建一条：URL、存到哪、叫什么名。sha256 可选（填了就校验）。"""

    def __init__(self, cfg: dict = None, parent=None):
        super().__init__(parent)
        self.setWindowTitle("新下载任务")
        self.setMinimumWidth(660)
        self._cfg = cfg or {}
        root = QVBoxLayout(self)
        root.setContentsMargins(tokens.SPACE["md"], tokens.SPACE["md"],
                                tokens.SPACE["md"], tokens.SPACE["md"])
        root.setSpacing(tokens.SPACE["md"])

        title = QLabel("新下载任务")
        title.setObjectName("dlgTitle")
        root.addWidget(title)
        muted = QLabel("直链（http/https/ftp）都行；镜像挂了的话，一行一个地址，"
                       "第一个不行会自动换下一个。")
        muted.setObjectName("muted")
        muted.setWordWrap(True)
        root.addWidget(muted)

        card = kit.Card()
        self.url = QLineEdit()
        self.url.setPlaceholderText("https://…/model-Q4_K_M.gguf")
        card.add_row("地址", self.url)
        self.dest = QLineEdit(str(self._default_dir()))
        card.add_row("存到", self.dest, hint="目录；文件按下面的名字存进去")
        self.name = QLineEdit()
        self.name.setPlaceholderText("留空 = 用地址里最后那一段")
        card.add_row("文件名", self.name)
        self.sha = QLineEdit()
        self.sha.setPlaceholderText("可省。填了就下完校验，不对会删掉重下")
        card.add_row("sha256", self.sha)
        root.addWidget(card)

        foot = kit.Band(spacing=8)
        pick = kit.button("选目录…", "quiet")
        pick.clicked.connect(self._pick)
        foot.add(pick)
        foot.stretch()
        cancel = kit.button("取消", "ghost")
        cancel.clicked.connect(self.reject)
        foot.add(cancel)
        ok = kit.button("开始", "primary")
        ok.clicked.connect(self.accept)
        foot.add(ok)
        root.addWidget(foot)

    def _default_dir(self) -> str:
        d = self._cfg.get("download_dir") or (Path(self._cfg.get("models_dir")
                                                or config.DEFAULTS["models_dir"]) / "downloads")
        return str(d)

    def _pick(self) -> None:
        d = QFileDialog.getExistingDirectory(self, "存到哪个目录", self.dest.text() or "")
        if d:
            self.dest.setText(d)

    def values(self) -> dict:
        url = self.url.text().strip()
        dest_dir = self.dest.text().strip() or self._default_dir()
        name = self.name.text().strip() or os.path.basename(url.split("?")[0]) or "download.bin"
        return {"url": url, "dest": str(Path(dest_dir) / name), "name": name,
                "sha256": self.sha.text().strip()}


class EngineDownloads(QDialog):
    """下载队列：进行中、下完的、挂掉的都在这张清单里。"""

    def __init__(self, cfg: dict = None, parent=None):
        super().__init__(parent)
        self.setWindowTitle("下载队列")
        self.setMinimumSize(760, 520)
        self.resize(920, 720)
        self.cfg = cfg if isinstance(cfg, dict) else {}
        self.items = tasks.load()
        self._rows: dict = {}
        self._run = None
        self._ids: dict = {}
        self._draw()
        self._rebuild()

    # ---------- 画 ----------

    def _draw(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(tokens.SPACE["md"], tokens.SPACE["md"],
                                tokens.SPACE["md"], tokens.SPACE["md"])
        root.setSpacing(tokens.SPACE["md"])

        top = kit.Band(spacing=8)
        t = QLabel("下载队列")
        t.setObjectName("dlgTitle")
        top.add(t)
        top.stretch()
        self.count_btn = kit.button("清掉已完成", "ghost")
        self.count_btn.clicked.connect(self._clear_done)
        top.add(self.count_btn)
        self.dir_btn = kit.button("打开下载目录", "ghost")
        self.dir_btn.clicked.connect(self._open_dir)
        top.add(self.dir_btn)
        add = kit.button("＋ 新任务", "primary")
        add.clicked.connect(self._add)
        top.add(add)
        root.addWidget(top)

        muted = QLabel("一次只跑一条。进度、速度、下完没有都落在 "
                       f"{tasks.FILE}，关掉壳再开还认得。")
        muted.setObjectName("muted")
        muted.setWordWrap(True)
        root.addWidget(muted)

        self.stats = kit.Band(spacing=10)
        self.cards = []
        for cap in ("进行中", "已完成", "占多少盘"):
            sc = kit.StatCard("—", cap)
            sc.setFixedHeight(84)
            self.cards.append(sc)
            self.stats.add(sc, 1)
        root.addWidget(self.stats)

        holder = QWidget()
        holder.setObjectName("kitPlain")
        hv = QVBoxLayout(holder)
        hv.setContentsMargins(0, 0, tokens.SPACE["sm"], 0)
        hv.setSpacing(tokens.SPACE["sm"])
        self.rows_box = QVBoxLayout()
        self.rows_box.setSpacing(tokens.SPACE["sm"])
        hv.addLayout(self.rows_box)
        self.empty = kit.EmptyState(
            "还没有下载任务",
            "点右上角「＋ 新任务」，把模型权重的直链丢进来。引擎包不在这一页——那是引擎卡上的「安装」。",
            action=self._new_btn())
        hv.addWidget(self.empty)
        hv.addStretch(1)

        scroll = QScrollArea()
        scroll.setObjectName("mcpScroll")
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.NoFrame)
        scroll.setWidget(holder)
        root.addWidget(scroll, 1)

        foot = kit.Band(spacing=8)
        self.say = QLabel("")
        self.say.setObjectName("muted")
        foot.add(self.say, 1)
        foot.stretch()
        close = kit.button("关闭", "ghost")
        close.clicked.connect(self.accept)
        foot.add(close)
        root.addWidget(foot)

    def _new_btn(self):
        b = kit.button("＋ 新任务", "primary")
        b.clicked.connect(self._add)
        return b

    # ---------- 行 ----------

    def _row(self, it: dict) -> QWidget:
        card = kit.Card()
        head = kit.Band(spacing=8)
        name = QLabel(str(it.get("name") or "未命名"))
        name.setObjectName("engineName")
        head.add(name)
        chip = kit.Chip(str(it.get("state") or "排队"), self._tone(it.get("state")))
        head.add(chip)
        head.stretch()
        dest_text = str(it.get("dest") or "")
        tip = QLabel(self._elide(dest_text, 330))
        tip.setObjectName("muted")
        tip.setMaximumWidth(340)
        tip.setToolTip(dest_text)            # 全路径挂悬停，别为省地方把信息删掉
        head.add(tip)
        card.body.addWidget(head)

        bar = kit.Progress(self._ratio(it))
        card.body.addWidget(bar)

        line = kit.Band(spacing=8)
        detail = QLabel(self._elide(self._detail(it), 520))
        detail.setObjectName("muted")
        detail.setToolTip(self._detail(it))
        detail.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        line.add(detail, 1)
        if it.get("state") == "失败":
            retry = kit.button("重试", "quiet")
            retry.clicked.connect(lambda _=False, i=it: self._retry(i.get("id")))
            line.add(retry)
        if it.get("state") != "下载中":
            drop = kit.button("删掉", "ghost")
            drop.clicked.connect(lambda _=False, i=it: self._drop(i.get("id")))
            line.add(drop)
        card.body.addWidget(line)
        self._rows[it.get("id")] = (bar, detail, chip)
        return card

    def _elide(self, text: str, px: int) -> str:
        """中间省略到 `px` 宽。路径两头都有信息（盘 + 文件名），掐尾巴最不可读。"""
        s = str(text or "")
        if not s:
            return ""
        fm = QFontMetrics(self.font())
        return fm.elidedText(s, Qt.ElideMiddle, max(60, int(px)))

    @staticmethod
    def _tone(state: str) -> str:
        """胶囊颜色按状态语义：跑着=琥珀、完了=蓝、挂了=红、其余=灰。"""
        return {"下载中": "exec", "完成": "read", "失败": "danger"}.get(str(state or ""), "muted")

    @staticmethod
    def _ratio(it: dict) -> float:
        total = float(it.get("size") or 0)
        done = float(it.get("done") or 0)
        if total > 0:
            return max(0.0, min(1.0, done / total))
        return 1.0 if it.get("state") == "完成" else 0.0

    @staticmethod
    def _detail(it: dict) -> str:
        state = it.get("state") or ""
        size = tasks.fmt_size(it.get("size") or 0)
        done = tasks.fmt_size(it.get("done") or 0)
        if state == "下载中":
            return (f"{done} / {size} · {tasks.fmt_speed(it.get('speed'))}"
                    f" · 已跑 {_hms(time.time() - float(it.get('t0') or time.time()))}")
        if state == "完成":
            secs = max(0.0, float(it.get("t1") or 0) - float(it.get("t0") or 0))
            return f"{size} · 用了 {_hms(secs)} · {it.get('dest') or ''}"
        if state == "失败":
            return f"{it.get('note') or '下载没成'}"
        if state == "暂停":
            return f"{done} / {size} · 已暂停（点「重试」接着下）"
        return f"{size} · 排队中"

    def _rebuild(self) -> None:
        while self.rows_box.count():
            it = self.rows_box.takeAt(0)
            w = it.widget()
            if w is not None:
                w.setParent(None)
                w.deleteLater()
        self._rows = {}
        items = sorted(self.items, key=lambda d: (d.get("state") == "完成",
                                                  -float(d.get("t0") or 0)))
        for it in items:
            self.rows_box.addWidget(self._row(it))
        self.empty.setVisible(not items)
        live = [it for it in self.items if it.get("state") in ("排队", "下载中")]
        done = [it for it in self.items if it.get("state") == "完成"]
        self.cards[0].set_value(str(len(live)))
        self.cards[1].set_value(str(len(done)))
        self.cards[2].set_value(tasks.fmt_size(sum(int(it.get("size") or 0) for it in self.items)))

    # ---------- 动 ----------

    def _add(self) -> None:
        dlg = _NewTask(self.cfg, self)
        if not kit.exec_modal(dlg):
            return
        v = dlg.values()
        if not v.get("url"):
            self._say("地址没填")
            return
        # #40：加任务这一刻就问，别等排进去再在后台默默建目录失败。
        if not self._gate(str(Path(v["dest"]).parent)):
            return
        tasks.add(self.items, v["name"], v["url"], v["dest"], v.get("sha256") or "")
        tasks.save(self.items)
        self._rebuild()
        self._run_next()
        self._say(f"排上了：{v['name']}")

    def _retry(self, tid: str) -> None:
        if not tasks.update(self.items, tid, state="排队", note="", done=0, speed=0.0, t0=time.time()):
            return
        tasks.save(self.items)
        self._rebuild()
        self._run_next()

    def _drop(self, tid: str) -> None:
        if not tasks.drop(self.items, tid):
            return
        tasks.save(self.items)
        self._rebuild()

    def _clear_done(self) -> None:
        n = tasks.clear_done(self.items)
        if n:
            tasks.save(self.items)
            self._rebuild()
        self._say(f"清掉 {n} 条已完成" if n else "没有已完成的")

    def _open_dir(self) -> None:
        """#50：建不出来要说话。

        以前 `mkdir` 写在 try 外面：默认落 `models_dir/downloads`，而这台机器上
        可能根本没有那个盘（老默认指向一个别人机器上的目录），`mkdir` 当场抛 OSError，
        Qt 把槽里的异常吞了 —— 按钮就成了「点了没反应」，连一行提示都没有。
        现在的顺序：算目录 → 试建（失败就解释 + 给一键切走）→ 再 startfile。
        """
        d = self._dir_to_open()
        try:
            Path(d).mkdir(parents=True, exist_ok=True)
        except OSError as e:
            self._dir_failed(d, f"建不出来 / 打不开：{e}", "no_write")
            return
        try:
            os.startfile(d)                     # noqa: S606 用户点开的目录，不是执行
        except OSError as e:
            self._dir_failed(d, f"建不出来 / 打不开：{e}", "no_write")

    def _dir_to_open(self) -> str:
        for it in self.items:
            if it.get("dest"):
                return str(Path(it["dest"]).parent)
        return str(Path(self.cfg.get("download_dir")
                        or (Path(self.cfg.get("models_dir") or config.DEFAULTS["models_dir"])
                            / "downloads")))

    def _dir_failed(self, d: str, why: str, reason: str = "") -> None:
        """目录用不了：把路径和原因摆到人眼前，并给一条退路（#50 / #40）。

        `reason` 用 `diskeval.precheck` 那套：no_drive / no_space / no_write。
        空间不够的时候不给「换目录」这颗按钮 —— 换到壳内通常还是同一块盘，
        给了等于骗人；那条任务留在队列里，腾出空间点「重试」就行。
        """
        self._say(f"落不了盘：{why}")
        box = QMessageBox(self)
        box.setIcon(QMessageBox.Warning)
        box.setWindowTitle("下载目录用不了")
        box.setText(f"下载目录：{d}\n\n{why}")
        hint = {
            "no_drive": "这台机器上没有那个盘 —— 配置大概是别处拷来的，或者移动盘没插。",
            "no_space": "先腾点空间；这条会留在队列里，空间够了点「重试」接着来。",
            "no_write": "目录在，但写不进去：权限不够，或者盘是只读的。",
        }.get(reason, "模型盘可能是别的机器上配的路径。")
        can_switch = reason != "no_space"
        if can_switch:
            hint += " 要改成壳内的 downloads 吗？（会存进配置，下次还用它）"
        box.setInformativeText(hint)
        b_switch = box.addButton("改到壳内 downloads", QMessageBox.AcceptRole) if can_switch else None
        box.addButton("知道了" if not can_switch else "先不动", QMessageBox.RejectRole)
        kit.exec_modal(box)
        if b_switch is None or box.clickedButton() is not b_switch:
            return
        target = Path(config.DATA_DIR) / "downloads"
        try:
            target.mkdir(parents=True, exist_ok=True)
        except OSError as e:
            self._say(f"壳内目录也建不出来：{e}")
            return
        self.cfg["download_dir"] = str(target)
        try:
            config.save(self.cfg)
        except Exception as e:      # noqa: BLE001 写盘失败不该把窗口带走
            self._say(f"配置没写进去：{e}")
        self._say(f"下载目录已改到 {target}")

    def _gate(self, dest_dir: str, need: int = 0) -> bool:
        """#40：真正动手之前问三问。过不了就把原因写下来，**不进「下载中」**。"""
        got = diskeval.precheck(dest_dir, need)
        if got["ok"]:
            return True
        self._dir_failed(got["dir"] or dest_dir, got["detail"], got["reason"])
        return False

    def _run_next(self) -> None:
        """一次只跑一条：正在跑就不再起第二条。"""
        if self._run is not None and self._run.isRunning():
            return
        got = tasks.pending(self.items)
        if not got:
            return
        it = got[0]
        # #40：三问不过就不许进「下载中」——落不了盘还装成在跑，比报错更糟。
        dest = str(it.get("dest") or "")
        if not self._gate(str(Path(dest).parent) if dest
                          else str(Path(config.DATA_DIR) / "downloads"),
                          int(it.get("size") or 0)):
            tasks.update(self.items, str(it.get("id") or ""), state="失败",
                         note="落不了盘（原因见弹窗）", speed=0.0)
            tasks.save(self.items)
            self._rebuild()
            return
        it["state"] = "下载中"
        it["t0"] = it.get("t0") or time.time()
        it["speed"] = 0.0
        tasks.save(self.items)
        self._run = _Run(it, self)
        self._run.tick.connect(self._on_tick)
        self._run.done.connect(self._on_done)
        self._run.start()
        self._rebuild()

    def _on_tick(self, tid: str, done: int, total: int, speed: float) -> None:
        tasks.update(self.items, tid, done=done, size=total, speed=speed)
        got = self._rows.get(tid)
        if got is not None:
            bar, detail, _chip = got
            bar.set_value(done / total if total else 0.0)
            it = tasks.find(self.items, tid) or {}
            detail.setText(self._detail({**it, "done": done, "size": total, "speed": speed}))

    def _on_done(self, tid: str, ok: bool, detail: str) -> None:
        it = tasks.find(self.items, tid)
        if it is not None:
            it["state"] = "完成" if ok else "失败"
            it["t1"] = time.time()
            it["speed"] = 0.0
            if ok:
                it["done"] = it.get("size") or it.get("done") or 0
            it["note"] = "" if ok else (detail or "下载没成")
            tasks.save(self.items)
        self._rebuild()
        self._say(f"下完了：{it.get('name')}" if ok and it
                  else f"没下成：{detail or '（没说原因）'}")
        self._run_next()

    def _say(self, text: str) -> None:
        self.say.setText(text)

    # ---------- 收摊 ----------

    def shutdown(self, ms: int = 3000) -> None:
        if self._run is not None and self._run.isRunning():
            self._run.stop()
            self._run.wait(ms)
        self._run = None
        tasks.save(self.items)

    def closeEvent(self, e) -> None:              # noqa: N802
        self.shutdown()
        super().closeEvent(e)


def _hms(sec: float) -> str:
    s = int(max(0.0, sec))
    if s < 60:
        return f"{s} 秒"
    m, s = divmod(s, 60)
    if m < 60:
        return f"{m} 分 {s} 秒"
    h, m = divmod(m, 60)
    return f"{h} 时 {m} 分"


def open_downloads(cfg: dict, parent=None) -> EngineDownloads:
    return EngineDownloads(cfg, parent)


__all__ = ["EngineDownloads", "open_downloads", "_NewTask", "_Run"]
