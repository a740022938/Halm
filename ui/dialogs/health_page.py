"""设置里那一页「体检」：把跑回归才看得到的环境自检搬到壳里（待修 #57）。

作者原话（2027-01-02）：「这套自检只在跑回归时才露脸，作者平时在壳里看不到。人想
『我现在这套链路到底通不通』时，还得回来敲命令。」

所以这一页极简，只有一颗按钮和一块结果区——**判据一行不写在这里**，全调
`core.health.run()`；回归脚本调的是同一个函数（`tests/regress.ps1` 里那句
`-m core.health --json`）。两份规则的毛病，从根上掐掉。

两条边界写在脸上：
1. 只**读**：不起引擎、不碰代理、不问模型要 token，所以点完几秒就有结果，点几次都没代价；
2. 「看不出来」单独一档：没查到 ≠ 坏了，别让人去修一个没坏的东西。
"""
from __future__ import annotations

from PySide6.QtCore import QThread, Signal
from PySide6.QtWidgets import QLabel, QPlainTextEdit, QVBoxLayout, QWidget

from core import health
from ui.widgets import kit


class _Run(QThread):
    done = Signal(dict)

    def run(self) -> None:                     # noqa: D401
        try:
            self.done.emit(health.run())
        except Exception as e:                 # noqa: BLE001
            self.done.emit({"ok": False, "items": [
                {"id": "boom", "name": "体检本身", "state": health.BAD,
                 "detail": f"跑不起来（{type(e).__name__}: {e}）", "next": "看日志里的栈"}]})


class HealthPanel(QWidget):
    """设置里那一页：体检按钮 + 逐条结果。"""

    def __init__(self, cfg: dict | None = None, on_changed=None, parent=None):
        super().__init__(parent)
        self.cfg = cfg or {}
        self._on_changed = on_changed
        self._runner = None
        self.last: dict = {}

        lay = QVBoxLayout(self)
        lay.setContentsMargins(12, 12, 12, 12)
        lay.setSpacing(12)

        card = kit.Card("体检", note="只读：不拉引擎、不碰代理、不问模型要 token——"
                                    "点几次都没代价；跑回归用的是同一套判据")
        row = kit.plain(False, spacing=8)
        self.btn = kit.button("体检一下", "primary", self)
        self.btn.clicked.connect(self.run_now)
        row.box.addWidget(self.btn)
        row.box.addStretch(1)
        card.add(row)

        self.say = QLabel("还没体检过")
        self.say.setObjectName("kitCardNote")
        self.say.setWordWrap(True)
        card.add(self.say)

        self.rows = QPlainTextEdit()
        self.rows.setReadOnly(True)
        self.rows.setMinimumHeight(220)
        self.rows.setPlaceholderText("点「体检一下」：代理 / 前台 / 模型端点 / 运行环境 / 正文索引，一条一条看")
        card.add(self.rows)

        lay.addWidget(card, 1)

    # ---------- 动作 ----------
    def run_now(self) -> None:
        if self._runner is not None and self._runner.isRunning():
            return
        self.btn.setEnabled(False)
        self.btn.setText("正在体检…")
        self.say.setText("正在看这台机器的现状（只读，几秒）")
        self._runner = _Run(self)
        self._runner.done.connect(self._shown)
        self._runner.start()

    def _shown(self, rep: dict) -> None:
        self.last = rep or {}
        self.btn.setEnabled(True)
        self.btn.setText("再体检一次")
        items = self.last.get("items") or []
        bad = [i for i in items if i.get("state") == health.BAD]
        unknown = [i for i in items if i.get("state") == health.UNKNOWN]
        if not bad and not unknown:
            self.say.setText(f"五项都通（{len(items)} 项）· 看完这一行就可以关了")
        elif bad:
            names = "、".join(i.get("name", "") for i in bad)
            self.say.setText(f"有 {len(bad)} 项不通：{names} —— 每项下面都写了下一步"
                             + (f"；另有 {len(unknown)} 项看不出来" if unknown else ""))
        else:
            names = "、".join(i.get("name", "") for i in unknown)
            self.say.setText(f"没查出硬伤，但有 {len(unknown)} 项看不出来：{names}"
                             "（看不出来 ≠ 坏了，看下面的下一步）")

        lines = []
        for it in items:
            mark = {health.OK: "通", health.BAD: "不通",
                    health.UNKNOWN: "看不出来"}.get(it.get("state"), it.get("state", ""))
            lines.append(f"[{mark}] {it.get('name', '')}：{it.get('detail', '')}")
            if it.get("next"):
                lines.append(f"       → {it.get('next')}")
            lines.append("")
        self.rows.setPlainText("\n".join(lines).rstrip())


__all__ = ["HealthPanel"]
