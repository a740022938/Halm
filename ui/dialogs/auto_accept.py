"""确认验收标准：它做完了按什么验，得在这儿定清楚。

这一屏原来是一个 `QInputDialog.getMultiLineText`：一句「这条命令在本轮专用目录跑通
才算完成」，底下默认 `python -m pytest -q`。三个问题：

1. 人看不到**它打算怎么做**，却要为这份计划定验收——先看计划再定判据才说得通；
2. 只能填一条命令，可 core 的判据本来有三类（测试跑通 / 命令退出码 / 产物存在），
   模型想验「README.en.md 得存在且非空」也只能挤成一条 shell 命令；
3. 填错了不拦：空命令、写着玩的命令，都得等它跑一轮挂掉才发现。

现在：左边把计划摊开，右边一条一条列判据，类型可选、可加减；空着的行直接让人
按不下去。取消就是停掉这条任务（跟原文案一致），不是悄悄用默认值跑。
"""
from __future__ import annotations

from PySide6.QtWidgets import (
    QComboBox, QDialog, QHBoxLayout, QLabel, QLineEdit, QVBoxLayout, QWidget,
)

from core import tokens
from ui.widgets import kit

# kind → (下拉里显示的名字, 输入框 placeholder)
KINDS = (
    ("tests", "测试跑通", "python -m pytest -q tests/"),
    ("exit_code", "命令退出码", "python -m compileall -q ."),
    ("file", "产物存在", "产出\\README.en.md"),
    # 数值判据（#62）：一格填「文件 键 最小 最大」，只给一头就只判那一头。
    ("json_range", "数值区间", "output.json summary.anomalies 90 110"),
)
KIND_LABEL = {k: label for k, label, _ in KINDS}
KIND_PLACEHOLDER = {k: ph for k, _, ph in KINDS}
DEFAULT_CMD = "python -m pytest -q"


def _row_value(acc: dict) -> str:
    """把一条判据还原成行里那一格的字（预填用）。"""
    kind = acc.get("kind")
    if kind == "file":
        return str(acc.get("path") or "")
    if kind in ("exit_code", "tests"):
        return str(acc.get("cmd") or "")
    if kind == "json_range":
        bits = [str(acc.get("path") or ""), str(acc.get("key") or "")]
        if acc.get("min") is not None:
            bits.append(f"{acc['min']}")
        if acc.get("max") is not None:
            bits.append(f"{acc['max']}")
        return " ".join(bits)
    return ""


class AcceptRow(QWidget):
    """一条判据：类型 + 输入（+ 测试类的可选「必须含字样」）。"""

    def __init__(self, kind: str = "tests", value: str = "", expect: str = "",
                 on_change=None, on_remove=None, parent=None):
        super().__init__(parent)
        self.setObjectName("kitPlain")
        self._on_change = on_change

        v = QVBoxLayout(self)
        v.setContentsMargins(0, 0, 0, 0)
        v.setSpacing(tokens.SPACE["xs"])

        top = QHBoxLayout()
        top.setSpacing(tokens.SPACE["sm"])
        self.kind = QComboBox()
        for k, label, _ in KINDS:
            self.kind.addItem(label, k)
        self.kind.setCurrentIndex(
            [k for k, _, _ in KINDS].index(kind) if kind in KIND_LABEL else 0)
        self.kind.setFixedWidth(96)
        self.kind.currentIndexChanged.connect(self._kind_changed)
        top.addWidget(self.kind)

        self.value = QLineEdit(value)
        self.value.textChanged.connect(self._changed)
        top.addWidget(self.value, 1)

        self.del_btn = kit.icon_button("×", "去掉这条判据")
        self.del_btn.clicked.connect(lambda: on_remove and on_remove(self))
        top.addWidget(self.del_btn)
        v.addLayout(top)

        self.expect = QLineEdit(expect)
        self.expect.textChanged.connect(self._changed)
        self.expect.setPlaceholderText("输出里必须含（可不填），如 passed")
        v.addWidget(self.expect)

        self._kind_changed()

    def _kind_changed(self) -> None:
        kind = self.kind.currentData()
        self.value.setPlaceholderText(KIND_PLACEHOLDER.get(kind, ""))
        # 只有「测试跑通」才看输出字样；命令只看退出码，文件只看存在非空。
        self.expect.setVisible(kind == "tests")
        self._changed()

    def _changed(self) -> None:
        if self._on_change:
            self._on_change()

    def filled(self) -> bool:
        txt = self.value.text().strip()
        if self.kind.currentData() == "json_range":
            # 「文件 键」两截是最少的；只写文件名等于没给判据。
            return len(txt.split()) >= 2
        return bool(txt)

    def data(self) -> dict:
        kind = self.kind.currentData()
        base = {"kind": kind, "note": "用户确认的验收判据", "timeout": 120}
        if kind == "file":
            base["path"] = self.value.text().strip()
            return base
        if kind == "json_range":
            # 解析规则只放在 core（draft.parse_lines），这里不另写一套。
            from core.autonomous import draft as auto_draft
            got = auto_draft.parse_lines("json: " + self.value.text().strip())
            first = (got["acceptance"] or [None])[0]
            if not first:
                # 写得不全：原样交上去，让 critic.validate 在确认后把问题点出来，
                # 不在界面端悄悄丢掉用户填的字。
                base["path"] = self.value.text().strip()
                base["key"] = ""
                return base
            first["note"] = base["note"]
            first["timeout"] = base["timeout"]
            return first
        base["cmd"] = self.value.text().strip()
        expect = self.expect.text().strip()
        if kind == "tests" and expect:
            base["expect"] = expect
        return base


class AcceptanceDialog(QDialog):
    def __init__(self, task: dict, parent=None):
        super().__init__(parent)
        self.setWindowTitle("确认验收标准")
        self.setModal(True)
        self.setMinimumWidth(640)
        self.rows: list[AcceptRow] = []

        v = QVBoxLayout(self)
        v.setContentsMargins(tokens.SPACE["xl"], tokens.SPACE["lg"],
                             tokens.SPACE["xl"], tokens.SPACE["lg"])
        v.setSpacing(tokens.SPACE["md"])

        head = QLabel("确认验收标准")
        head.setObjectName("dlgTitle")
        v.addWidget(head)

        sub = QLabel("它做完了，要按下面这些判据验过才算完；验不过就回炉，"
                     "回炉也照这一套，不放宽。")
        sub.setObjectName("muted")
        sub.setWordWrap(True)
        v.addWidget(sub)

        plan = (task or {}).get("plan") or []
        if plan:
            card = kit.Card("它打算这么做")
            for i, step in enumerate(plan[:6], 1):
                text = QLabel(f"{i} · {step.get('text', '')}")
                text.setObjectName("cardDesc")
                text.setWordWrap(True)
                card.add(text)
            if len(plan) > 6:
                more = QLabel(f"… 还有 {len(plan) - 6} 步，在右侧「计划」面板里看全")
                more.setObjectName("muted")
                card.add(more)
            v.addWidget(card)

        judge = kit.Card("验收判据")
        self.holder = QWidget()
        self.holder.setObjectName("kitPlain")
        self.col = QVBoxLayout(self.holder)
        self.col.setContentsMargins(0, 0, 0, 0)
        self.col.setSpacing(tokens.SPACE["sm"])
        judge.add(self.holder)
        self.add_btn = kit.button("＋ 再加一条", "quiet")
        self.add_btn.setFixedWidth(112)      # 固定宽：竖排里否则会被拉成一整行横条
        self.add_btn.clicked.connect(lambda: self.add_row())
        judge.add(self.add_btn)
        v.addWidget(judge)

        tip = QLabel("命令都在本轮专用目录里跑，单条超时 120 秒；"
                     "文件类判据按「存在且非空」算过，路径相对本轮目录；"
                     "数值区间判据读产物 json 里的一个数，判它落不落在区间内。")
        tip.setObjectName("muted")
        tip.setWordWrap(True)
        v.addWidget(tip)

        foot = QHBoxLayout()
        foot.setSpacing(tokens.SPACE["sm"])
        self.warn = QLabel("")
        self.warn.setObjectName("capWarn")
        foot.addWidget(self.warn)
        foot.addStretch(1)
        self.cancel_btn = kit.button("取消并停下", "ghost")
        self.cancel_btn.setToolTip("不确认就等于不跑：这条任务会停在等待状态")
        self.cancel_btn.clicked.connect(self.reject)
        foot.addWidget(self.cancel_btn)
        self.ok_btn = kit.button("就这样跑", "primary")
        self.ok_btn.clicked.connect(self._ok)
        foot.addWidget(self.ok_btn)
        v.addLayout(foot)

        # 规划轮给的草稿（#61）直接摊进来：有草稿就照草稿列，没有才给默认那条，
        # 别让人对着空表从零写——但每条都能改、能删，最终拍板仍归用户。
        seeded = 0
        for acc in (task.get("acceptance") or []):
            if not isinstance(acc, dict) or acc.get("kind") not in KIND_LABEL:
                continue
            self.add_row(kind=acc["kind"], value=_row_value(acc),
                         expect=str(acc.get("expect") or ""))
            seeded += 1
        if not seeded:
            self.add_row(kind="tests", value=DEFAULT_CMD)
        self._sync()

    # ---------- 行的增删 ----------

    def add_row(self, kind: str = "tests", value: str = "", expect: str = "") -> None:
        row = AcceptRow(kind, value, expect, self._sync, self._remove)
        self.rows.append(row)
        self.col.addWidget(row)

    def _remove(self, row: AcceptRow) -> None:
        if len(self.rows) <= 1:
            return                      # 至少留一条：全删光等于没有验收标准
        self.rows.remove(row)
        self.col.removeWidget(row)
        row.setParent(None)
        row.deleteLater()
        self._sync()

    def _sync(self) -> None:
        """空行 / 全空 → 按不下去，并把原因写在按钮左边。"""
        blanks = [i for i, r in enumerate(self.rows, 1) if not r.filled()]
        if blanks:
            self.warn.setText(f"第 {blanks[0]} 条还空着")
            self.ok_btn.setEnabled(False)
        else:
            self.warn.setText("")
            self.ok_btn.setEnabled(True)
        self.add_btn.setEnabled(len(self.rows) < 6)

    def _ok(self) -> None:
        if self.acceptance():
            self.accept()

    def acceptance(self) -> list[dict]:
        return [r.data() for r in self.rows if r.filled()]


def ask_acceptance(task: dict, parent=None) -> list[dict] | None:
    """返回判据列表；取消返回 None（调用方按「停掉这条任务」处理）。"""
    dlg = AcceptanceDialog(task, parent)
    if kit.exec_modal(dlg) != QDialog.Accepted:
        return None
    return dlg.acceptance()
