"""填一个 HF 仓库名，把里面的一份权重下到模型目录（#55）。

**为什么是这个形状。** #52 之后壳不预设任何权重，模型列表只认本机扫到的。于是
「新机器装完引擎、没模型可跑」就剩下两条路：自己把 gguf 拖进模型目录（有效，但
得先知道放哪），或者由壳代问一次仓库。这一框就是第二条——**只给仓库名，不预设
选谁**：仓库里常驻十几种量化（Q4_K_M / Q8_0 / IQ2_XS），体积与取舍摆出来让人自己挑。

三件事按顺序说清楚：问仓库（镜像先、官方兜底）→ 列出权重与体积 → 下一份到
`models/` 下。下完不写清单、不改预设：文件落在扫得到的根里，模型下拉自己就出现了。
"""
from __future__ import annotations

from PySide6.QtCore import Qt, QThread, Signal
from PySide6.QtWidgets import (QDialog, QHBoxLayout, QLabel, QLineEdit, QScrollArea,
                               QVBoxLayout, QWidget)

from core import tokens
from core.infra.engine import hub
from ui.widgets import kit


class _Ask(QThread):
    """问仓库里有哪些权重。跑在后台：镜像 + 官方两条腿，最坏几十秒。"""

    got = Signal(object, str)

    def __init__(self, repo: str, parent=None):
        super().__init__(parent)
        self.repo = repo
        self.stop = False

    def run(self) -> None:                  # noqa: D401
        try:
            rows = hub.list_files(self.repo)
            if not self.stop:
                self.got.emit(rows, "")
        except hub.HubError as e:
            if not self.stop:
                self.got.emit([], str(e))
        except Exception as e:              # noqa: BLE001  后台线程不许把异常抛穿
            if not self.stop:
                self.got.emit([], f"{type(e).__name__}: {e}")


class _Pull(QThread):
    """下一份。进度按 fetch 的心跳往上报。"""

    tick = Signal(int, int, float)
    done = Signal(bool, str)

    def __init__(self, repo: str, file: str, size: int, sha256: str, parent=None):
        super().__init__(parent)
        self.repo = repo
        self.file = file
        self.size = int(size or 0)
        self.sha = sha256 or ""
        self.stop = False

    def run(self) -> None:                  # noqa: D401
        def on_tick(done_, tot, speed, segs=None):
            if not self.stop:
                self.tick.emit(int(done_ or 0), int(tot or 0), float(speed or 0))

        ok, detail = hub.pull(self.repo, self.file, on_tick=on_tick,
                              sha256=self.sha, size=self.size)
        if not self.stop:
            self.done.emit(bool(ok), str(detail or ""))


class ModelPullDialog(QDialog):
    """手填仓库下模型。查完列出来、挑一份下；下完把落点写给人看。"""

    def __init__(self, cfg=None, parent=None, why: str = ""):
        super().__init__(parent)
        self.cfg = cfg or {}
        self.setWindowTitle("从 HF 仓库下一份模型")
        self.setModal(True)
        self.setMinimumWidth(720)
        self._ask = None
        self._pull = None
        self._done_path = ""

        v = QVBoxLayout(self)
        v.setContentsMargins(tokens.SPACE["xl"], tokens.SPACE["lg"],
                             tokens.SPACE["xl"], tokens.SPACE["lg"])
        v.setSpacing(tokens.SPACE["md"])

        head = QLabel("从 HF 仓库下一份模型")
        head.setObjectName("dlgTitle")
        v.addWidget(head)

        sub = QLabel(
            why or "壳不替你挑权重：填仓库名，下面会列出里面的权重文件和体积，"
                   "自己挑一份。下完落在模型目录里，模型下拉会自动出现这一份。")
        sub.setObjectName("muted")
        sub.setWordWrap(True)
        v.addWidget(sub)

        line = QHBoxLayout()
        line.setSpacing(tokens.SPACE["sm"])
        self.input = QLineEdit()
        self.input.setPlaceholderText("作者/仓库，例如 unsloth/Qwen3-8B-GGUF")
        self.input.returnPressed.connect(self._ask_repo)
        line.addWidget(self.input, 1)
        self.ask_btn = kit.button("查一下", "primary")
        self.ask_btn.clicked.connect(self._ask_repo)
        line.addWidget(self.ask_btn)
        v.addLayout(line)

        eg = QHBoxLayout()
        eg.setSpacing(tokens.SPACE["sm"])
        tip = QLabel("能抄的：")
        tip.setObjectName("muted")
        eg.addWidget(tip)
        for repo in hub.examples():
            b = kit.button(repo, "quiet")
            b.setToolTip("点一下填进上面的框，再点「查一下」")
            b.clicked.connect(lambda _=False, r=repo: self._use_example(r))
            eg.addWidget(b)
        eg.addStretch(1)
        v.addLayout(eg)

        self.say = QLabel("还没查。上面填一个仓库名，点「查一下」。")
        self.say.setObjectName("muted")
        self.say.setWordWrap(True)
        v.addWidget(self.say)

        self.scroll = QScrollArea()
        self.scroll.setObjectName("settingsScroll")
        self.scroll.setWidgetResizable(True)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.scroll.setMinimumHeight(180)
        self.inner = QWidget()
        self.box = QVBoxLayout(self.inner)
        self.box.setContentsMargins(0, 0, 0, 0)
        self.box.setSpacing(tokens.SPACE["sm"])
        self.scroll.setWidget(self.inner)
        v.addWidget(self.scroll, 1)

        self.bar = kit.Progress(0)
        self.bar.setVisible(False)
        v.addWidget(self.bar)

        foot = QHBoxLayout()
        foot.setSpacing(tokens.SPACE["sm"])
        self.open_btn = kit.button("打开模型目录", "quiet")
        self.open_btn.setToolTip("下完的文件在这儿；也可以自己把 gguf 拖进去")
        self.open_btn.clicked.connect(self._open_dir)
        foot.addWidget(self.open_btn)
        foot.addStretch(1)
        self.close_btn = kit.button("关闭", "ghost")
        self.close_btn.clicked.connect(self.reject)
        foot.addWidget(self.close_btn)
        v.addLayout(foot)

    # ---------- 查 ----------

    def _use_example(self, repo: str) -> None:
        self.input.setText(repo)
        self.input.setFocus()

    def _ask_repo(self) -> None:
        if self._ask is not None and self._ask.isRunning():
            self.say.setText("上一条还在问，等它回来。")
            return
        repo = hub.clean_repo(self.input.text())
        if not repo:
            self.say.setText("仓库名写成 `作者/仓库` 这样，比如 `unsloth/Qwen3-8B-GGUF`。")
            return
        self.input.setText(repo)
        self.ask_btn.setEnabled(False)
        self.say.setText(f"正在问 {repo}…（镜像先、官方兜底，最坏几十秒）")
        self._clear_rows()
        self._ask = _Ask(repo, self)
        self._ask.got.connect(self._on_asked)
        self._ask.start()

    def _on_asked(self, rows, err: str) -> None:
        self.ask_btn.setEnabled(True)
        if err:
            self.say.setText(err)
            return
        rows = list(rows or ())
        self.say.setText(f"查到 {len(rows)} 份权重。挑一份下——体积是仓库给的真值。")
        for r in rows:
            self.box.addWidget(self._row(r))
        self.box.addStretch(1)

    def _clear_rows(self) -> None:
        while self.box.count():
            it = self.box.takeAt(0)
            w = it.widget()
            if w is not None:
                w.setParent(None)
                w.deleteLater()

    def _row(self, r: dict) -> QWidget:
        row = QWidget()
        h = QHBoxLayout(row)
        h.setContentsMargins(0, 0, 0, 0)
        h.setSpacing(tokens.SPACE["sm"])
        name = QLabel(r.get("name") or "")
        name.setObjectName("engineVal")
        name.setToolTip(r.get("name") or "")
        h.addWidget(name, 1)
        size = QLabel(r.get("size_text") or "—")
        size.setObjectName("muted")
        size.setFixedWidth(90)
        size.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        h.addWidget(size)
        b = kit.button("下这份", "primary")
        b.setToolTip(f"下到 {hub.dest(r.get('name') or 'x.gguf', self.cfg)}")
        b.clicked.connect(lambda _=False, it=dict(r): self._pull_one(it))
        h.addWidget(b)
        return row

    def _pull_one(self, item: dict) -> None:
        if self._pull is not None and self._pull.isRunning():
            self.say.setText("上一份还在下，等它下完。")
            return
        repo = hub.clean_repo(self.input.text())
        self.bar.setVisible(True)
        self.bar.set_value(0.0)
        self.say.setText(f"开始下 {item.get('name')}（{item.get('size_text')}）："
                         "镜像先、官方兜底，下完按 sha256 校验。")
        self._pull = _Pull(repo, item.get("name") or "", item.get("size") or 0,
                           item.get("sha256") or "", self)
        self._pull.tick.connect(self._on_tick)
        self._pull.done.connect(self._on_done)
        self._pull.start()

    def _on_tick(self, done: int, total: int, speed: float) -> None:
        self.bar.set_value((done / total) if total else 0.0)
        pct = int(done * 100 / total) if total else 0
        bits = [f"{pct}%"]
        if total:
            bits.append(f"{hub._fmt_size(done)} / {hub._fmt_size(total)}")
        if speed:
            bits.append(f"{hub._fmt_size(speed)}/s")
        self.say.setText(" · ".join(bits))

    def _on_done(self, ok: bool, detail: str) -> None:
        self.bar.setVisible(False)
        if not ok:
            self.say.setText(f"没下成：{detail}")
            return
        item_file = ""
        if self._pull is not None:
            item_file = self._pull.file
        p = str(hub.dest(item_file, self.cfg))
        self._done_path = p
        self.say.setText(f"下好了：{p}（{detail}）。回到引擎卡点「启动」就会认它。")

    # ---------- 杂 ----------

    def _open_dir(self):
        """打开模型目录：没有就当场建（下第一份之前人可能想先看一眼在哪）。

        与 #50 同口径：算目录 → 试建（失败说出原因）→ 再开。不吞异常、也不假装
        打开了——「点了没反应」正是 #50 那条被投诉的毛病。
        """
        import os

        base = hub.dest("x.gguf", self.cfg).parent          # <models>/llm
        root = base.parent                                   # <models>
        try:
            root.mkdir(parents=True, exist_ok=True)
        except OSError as e:
            self.say.setText(f"模型目录建不出来：{root}（{e}）")
            return False
        try:
            os.startfile(str(root))                          # noqa: S606 用户自己点开一个目录
        except OSError as e:
            self.say.setText(f"模型目录在这儿，但系统打不开：{root}（{e}）")
            return False
        return True

    def shutdown(self) -> None:
        """关页/退出时把两条线程叫住（外壳的 `_close_children` 会来叫）。

        `stop` 一置，线程里的心跳与收尾都不再往界面上抛——窗已经没了，抛给谁看。
        """
        for th in (self._ask, self._pull):
            if not isinstance(th, QThread) or not th.isRunning():
                continue
            th.stop = True
            th.requestInterruption()
            th.wait(1200)


__all__ = ["ModelPullDialog"]
