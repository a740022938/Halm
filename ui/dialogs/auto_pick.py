"""未完成自治任务：选一条继续、删一条、或者开新的。

原来是两级系统框：先 `QInputDialog.getItem` 从一串拼接字符串里选（「标题 · 状态 ·
第 3 轮」挤成一行），选中了再 `QMessageBox.question` 问「接着恢复，还是直接删掉？」。
两个框都不显示「上次改到什么时候」「回炉过几次」「产物还在不在」，而这些正是决定
要不要接着跑的依据。

现在一个框把事做完：

- 一行一条任务：标题 + 元信息（状态 / 轮次 / 回炉 / 最后更新），右边「继续」「删除」；
- 「删除」要按两下（第一下变成「确认删除」，3 秒不按自动退回），不弹二级框；
- 删完列表就地刷新，人不用退出去再进来；
- 底部「＋ 新建自治任务」留着，跟「继续旧的」并列，不是藏在取消里。

恢复一条之后还有一道「现场核对」：`ResumeCheckDialog` 把产物在/缺、轮次、回炉
摆成表格，再让人按「接着推进」。
"""
from __future__ import annotations

import time

from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import (
    QDialog, QFrame, QGridLayout, QHBoxLayout, QLabel, QScrollArea,
    QVBoxLayout, QWidget,
)

from core import tokens
from ui.dialogs.confirm import ask_confirm
from ui.widgets import kit

STATE_TEXT = {
    "idle": "待启动", "planning": "规划中", "awaiting": "等你确认验收标准",
    "running": "执行中", "checking": "验收中", "rework": "回炉修复",
    "done": "验收通过", "blocked": "已拦截", "stopped": "已停止",
    "failed": "异常终止",
}


def _when(ts: float) -> str:
    if not ts:
        return ""
    try:
        return time.strftime("%m-%d %H:%M", time.localtime(float(ts)))
    except (TypeError, ValueError, OSError):   # silent-ok: 账里的时间坏了就这一行不显示，不能为它挡住整个列表
        return ""


class TaskRow(QFrame):
    """一条未完成任务。继续 / 删除（两下确认）。"""

    ARM_MS = 3000

    def __init__(self, meta: dict, on_resume, on_delete, parent=None):
        super().__init__(parent)
        self.setObjectName("toolCard")
        self.tid = meta["id"]
        self._on_delete = on_delete
        self._armed = False

        h = QHBoxLayout(self)
        h.setContentsMargins(tokens.SPACE["lg"], tokens.SPACE["md"],
                             tokens.SPACE["lg"], tokens.SPACE["md"])
        h.setSpacing(tokens.SPACE["md"])

        left = QVBoxLayout()
        left.setSpacing(2)
        title = QLabel(meta.get("title") or "未命名任务")
        title.setObjectName("cardZh")
        left.addWidget(title)

        bits = [STATE_TEXT.get(meta.get("state", ""), meta.get("state", ""))]
        if meta.get("round"):
            bits.append(f"第 {meta['round']} 轮")
        if meta.get("rework"):
            bits.append(f"回炉 {meta['rework']} 次")
        when = _when(meta.get("updated") or 0)
        if when:
            bits.append(f"最后动于 {when}")
        meta_lbl = QLabel(" · ".join(bits))
        meta_lbl.setObjectName("cardDesc")
        left.addWidget(meta_lbl)
        if (meta.get("goal") or "") and meta["goal"] != meta.get("title"):
            goal = QLabel(meta["goal"][:60] + ("…" if len(meta["goal"]) > 60 else ""))
            goal.setObjectName("cardEn")
            left.addWidget(goal)
        h.addLayout(left, 1)

        self.resume_btn = kit.button("继续", "ghost")
        self.resume_btn.clicked.connect(lambda: on_resume(self.tid))
        h.addWidget(self.resume_btn, 0, Qt.AlignVCenter)

        self.del_btn = kit.button("删除", "danger")
        self.del_btn.setFixedWidth(84)
        self.del_btn.clicked.connect(self._del)
        h.addWidget(self.del_btn, 0, Qt.AlignVCenter)

        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.timeout.connect(self._disarm)

    def _del(self) -> None:
        if not self._armed:
            self._armed = True
            self.del_btn.setText("确认删除")
            self._timer.start(self.ARM_MS)
            return
        self._timer.stop()
        self._on_delete(self.tid)

    def _disarm(self) -> None:
        self._armed = False
        self.del_btn.setText("删除")


class TaskPickDialog(QDialog):
    """未完成任务选择框。

    `loader()` 每次要列表时调它（删完就地刷新，不缓存）；`on_delete(tid)`
    由调用方真去删，删完对话框自己重新拉一次。
    """

    def __init__(self, loader, on_delete=None, parent=None):
        super().__init__(parent)
        self.setWindowTitle("未完成的自治任务")
        self.setModal(True)
        self.setMinimumWidth(680)
        self._loader = loader
        self._on_delete = on_delete
        self.action = ""          # new / resume / delete
        self.tid = ""

        v = QVBoxLayout(self)
        v.setContentsMargins(tokens.SPACE["xl"], tokens.SPACE["lg"],
                             tokens.SPACE["xl"], tokens.SPACE["lg"])
        v.setSpacing(tokens.SPACE["md"])

        head = QLabel("未完成的自治任务")
        head.setObjectName("dlgTitle")
        v.addWidget(head)

        sub = QLabel("上次没跑完的还在这儿。挑一条接着跑，或者开个新目标。")
        sub.setObjectName("muted")
        sub.setWordWrap(True)
        v.addWidget(sub)

        self.scroll = QScrollArea()
        self.scroll.setObjectName("settingsScroll")
        self.scroll.setWidgetResizable(True)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        v.addWidget(self.scroll, 1)

        foot = QHBoxLayout()
        foot.setSpacing(tokens.SPACE["sm"])
        tip = QLabel("删除只清任务账；已产出的文件留在各自工作目录里。")
        tip.setObjectName("muted")
        foot.addWidget(tip)
        foot.addStretch(1)
        self.cancel_btn = kit.button("取消", "ghost")
        self.cancel_btn.clicked.connect(self.reject)
        foot.addWidget(self.cancel_btn)
        self.new_btn = kit.button("＋ 新建自治任务", "primary")
        self.new_btn.clicked.connect(self._new)
        foot.addWidget(self.new_btn)
        v.addLayout(foot)

        self.reload()

    # ---------- 列表 ----------

    def reload(self) -> None:
        metas = []
        try:
            metas = self._loader() or []
        except Exception:                     # noqa: BLE001
            metas = []
        host = QWidget()
        host.setObjectName("cardHolder")
        col = QVBoxLayout(host)
        col.setContentsMargins(0, 0, 0, 0)
        col.setSpacing(tokens.SPACE["sm"])
        for meta in metas:
            col.addWidget(TaskRow(meta, self._resume, self._delete))
        if not metas:
            col.addWidget(kit.EmptyState("没有未完成的任务", "底下「新建」开一个新的。"))
        col.addStretch(1)
        self.scroll.setWidget(host)
        self.rows = metas
        self._fit(host)

    def _fit(self, host: QWidget) -> None:
        """窗口高度跟着条数走：两条别空出半屏，八条也别把窗口撑出屏幕。

        固定 460 高在只有一条任务时下半屏全是底色，看着像列表没加载完；
        所以按内容算滚动区高度（超过 5 条才出滚动条），再让对话框自己收。
        """
        want = host.sizeHint().height() + tokens.SPACE["sm"]
        self.scroll.setFixedHeight(max(88, min(want, 392)))
        self.adjustSize()

    def _resume(self, tid: str) -> None:
        self.action = "resume"
        self.tid = tid
        self.accept()

    def _delete(self, tid: str) -> None:
        meta = next((m for m in self.rows if m["id"] == tid), {})
        if not ask_confirm(
                "删除这条自治任务账？",
                f"{meta.get('title') or tid}\n{tid}",
                ok_text="删除", danger=True,
                note="只删任务账（不能撤销）；已产出的文件不动。",
                parent=self):
            return
        if self._on_delete:
            self._on_delete(tid)
        self.action = "delete"
        self.tid = tid
        self.reload()

    def _new(self) -> None:
        self.action = "new"
        self.tid = ""
        self.accept()


class ResumeCheckDialog(QDialog):
    """恢复前的现场核对：产物在不在、跑到第几轮、回炉过几次。

    这些数字原来塞在 `QMessageBox` 的一整段文本里，一段话里混着标题、状态、
    产物清单和问题，读的人得自己找重点。现在拆成一张小表格。
    """

    def __init__(self, task: dict, check: dict, parent=None):
        super().__init__(parent)
        self.setWindowTitle("恢复自治任务")
        self.setModal(True)
        self.setMinimumWidth(520)

        present = (check or {}).get("present") or []
        missing = (check or {}).get("missing") or []

        v = QVBoxLayout(self)
        v.setContentsMargins(tokens.SPACE["xl"], tokens.SPACE["lg"],
                             tokens.SPACE["xl"], tokens.SPACE["lg"])
        v.setSpacing(tokens.SPACE["md"])

        head = QLabel("接着推进这条任务？")
        head.setObjectName("dlgTitle")
        v.addWidget(head)

        title = QLabel(task.get("title") or "自治任务")
        title.setObjectName("cardZh")
        v.addWidget(title)

        grid = QGridLayout()
        grid.setHorizontalSpacing(tokens.SPACE["lg"])
        grid.setVerticalSpacing(tokens.SPACE["sm"])
        rows = [
            ("状态", f"{STATE_TEXT.get(task.get('state', ''), task.get('state', ''))}"
                     f" · 第 {task.get('round', 0)} 轮 · 回炉 {task.get('rework', 0)} 次"),
            ("产物", f"{len(present)} 个在 · {len(missing)} 个缺"),
        ]
        for i, (k, val) in enumerate(rows):
            key = QLabel(k)
            key.setObjectName("kitRowLabel")
            key.setFixedWidth(56)
            grid.addWidget(key, i, 0, Qt.AlignTop)
            value = QLabel(val)
            value.setObjectName("kitRowLabel")
            grid.addWidget(value, i, 1)
        v.addLayout(grid)

        if missing:
            miss_box = QVBoxLayout()
            miss_box.setSpacing(2)
            for m in missing[:5]:
                line = QLabel(f"· 缺 {m.get('path', '')}"
                              f"（{m.get('reason', '不清楚')}）")
                line.setObjectName("cardWhy")
                line.setWordWrap(True)
                miss_box.addWidget(line)
            if len(missing) > 5:
                more = QLabel(f"… 还有 {len(missing) - 5} 个")
                more.setObjectName("muted")
                miss_box.addWidget(more)
            fix = QLabel("缺的产物会在下一轮里重新产出；不修也能接着跑，验收会再对一次。")
            fix.setObjectName("muted")
            fix.setWordWrap(True)
            miss_box.addSpacing(tokens.SPACE["sm"])
            miss_box.addWidget(fix)
            v.addLayout(miss_box)

        note = QLabel("不会重发初始目标：从上次断点接着走。")
        note.setObjectName("muted")
        v.addWidget(note)

        foot = QHBoxLayout()
        foot.setSpacing(tokens.SPACE["sm"])
        foot.addStretch(1)
        self.later_btn = kit.button("先挂起", "ghost")
        self.later_btn.clicked.connect(self.reject)
        foot.addWidget(self.later_btn)
        self.go_btn = kit.button("接着推进", "primary")
        self.go_btn.clicked.connect(self.accept)
        foot.addWidget(self.go_btn)
        v.addLayout(foot)

        self.go_btn.setFocus()


def pick_task(loader, on_delete=None, parent=None) -> tuple[str, str]:
    """返回 (动作, tid)；动作是 resume / delete / new，取消返回 ("", "")。"""
    dlg = TaskPickDialog(loader, on_delete, parent)
    if kit.exec_modal(dlg) != QDialog.Accepted:
        return "", ""
    return dlg.action, dlg.tid


def confirm_resume(task: dict, check: dict, parent=None) -> bool:
    """恢复前核对，返回是否推进。"""
    dlg = ResumeCheckDialog(task, check, parent)
    return kit.exec_modal(dlg) == QDialog.Accepted
