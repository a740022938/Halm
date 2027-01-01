"""观测页（S7o-18）：这台客户端最近跑得怎么样，一页看完。

**它跟「性能监视窗」不是一回事。** 那颗窗是此刻的体温（CPU / 显存 / 每秒 token），
关掉就没了；这一页是**账**：最近几轮各花了多少、哪一步慢、哪个地方出过错。

数据三处，都在 `var/log/` 下，由 `core/runtime/observe.py` 一轮一行写着：

    metrics.jsonl   一轮一行：步数 / 工具 / 失败 / token / 耗时 / 模型 / 错因
    errors.jsonl    内部故障一处一行，带 `HALM-E-…` 稳定码
    trace/<sid>.jsonl  事件流水，工具步耗时就藏在这里面

**为什么值得有这一页**：这三个文件以前只有 `grep` 能看。用户问「刚才怎么那么慢」
「上次那个错码是什么」，界面上没有任何出口——数据在盘上，人却得开终端。

**这一页只读**：不删账、不清日志、不改任何配置；要清盘去「设置 · 存储」。

页面结构：

    ┌ 标题：观测 ──────────────── 自动刷新 · 刷新 ┐
    │ 四张数卡：跑过几轮 / 平均耗时 / 工具失败率 / 累计 token │
    ├ 左：最近几轮（一行一轮，新的在上）                    │
    │ 右：「出错的地方」（错误码可一键翻全链路）              │
    │     「慢在哪」（从最近一份轨迹里挑最慢的几步）          │
    └ 脚注：三个文件在哪 ┘

数据从 `load()` / `slow()` 拿（默认走 `ui.shell.adapter`），测试里喂假数据即可跑。
"""
from __future__ import annotations

import time

from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import (
    QDialog, QHBoxLayout, QLabel, QPlainTextEdit, QScrollArea, QVBoxLayout,
    QWidget,
)

from core import tokens
from ui.widgets import kit

# 列宽：跟表头共用一份，改一处两边一起动
COL_W = {"when": 88, "model": 130, "steps": 44, "tools": 108,
         "elapsed": 66, "token": 82, "verdict": 62}

AUTO_MS = 3000          # 自动刷新间隔：账本就是几百行，三秒扫一遍不心疼


def _default_load() -> dict:
    from ui.shell.adapter import KERNELS
    return {"summary": KERNELS.summary(), "metrics": KERNELS.metrics(20),
            "errors": KERNELS.errors(12)}


def _default_slow(limit: int = 6) -> list:
    from ui.shell.adapter import KERNELS
    return KERNELS.slow(int(limit))


def _when(ts) -> str:
    try:
        return time.strftime("%m-%d %H:%M", time.localtime(float(ts)))
    except (TypeError, ValueError):     # silent-ok: 时间戳坏了就显示短横，账本身还能看
        return "—"


def _num(n) -> str:
    try:
        return f"{int(n or 0):,}"
    except (TypeError, ValueError):     # silent-ok: 同上，坏值不该让整页崩
        return "—"


def _secs(v) -> str:
    try:
        v = float(v or 0.0)
    except (TypeError, ValueError):     # silent-ok: 同上
        return "—"
    return f"{v:.1f}s" if v < 10 else f"{v:.0f}s"


def _fit(text, n: int) -> str:
    s = " ".join(str(text or "").split())
    return s if len(s) <= n else s[:n - 1] + "…"


def _cell(text: str, width: int, name: str = "cardDesc", right: bool = False):
    lb = QLabel(text)
    lb.setObjectName(name)
    lb.setFixedWidth(width)
    if right:
        lb.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
    return lb


class TurnRow(QWidget):
    """一轮的账：时间 / 模型 / 步数 / 工具 / 耗时 / token / 成或错。

    出错的那一轮在下面多一行红字——一行里塞不下错因，而「哪一轮错了、
    错在什么话上」正是这一页要回答的事。
    """

    def __init__(self, row: dict, parent=None):
        super().__init__(parent)
        self.setObjectName("kitPlain")
        self.data = row
        v = QVBoxLayout(self)
        v.setContentsMargins(0, 2, 0, 2)
        v.setSpacing(1)

        line = QHBoxLayout()
        line.setContentsMargins(0, 0, 0, 0)
        line.setSpacing(tokens.SPACE["sm"])
        line.addWidget(_cell(_when(row.get("ts")), COL_W["when"], "muted"))
        line.addWidget(_cell(_fit(row.get("model") or "—", 16), COL_W["model"]))
        line.addWidget(_cell(str(row.get("steps") or 0), COL_W["steps"], right=True))
        calls = int(row.get("tool_calls") or 0)
        fails = int(row.get("tool_fails") or 0)
        line.addWidget(_cell(f"{calls} 次" + (f" · 败 {fails}" if fails else ""),
                             COL_W["tools"], right=True))
        line.addWidget(_cell(_secs(row.get("elapsed")), COL_W["elapsed"], right=True))
        line.addWidget(_cell(_num(int(row.get("prompt") or 0)
                                  + int(row.get("completion") or 0)),
                             COL_W["token"], right=True))
        bad = bool(row.get("error"))
        chip = kit.Chip("出错" if bad else "跑完", "danger" if bad else "read")
        chip.setFixedWidth(COL_W["verdict"])
        line.addWidget(chip)
        line.addStretch(1)
        v.addLayout(line)

        if bad:
            why = QLabel(_fit(row.get("error"), 120))
            why.setObjectName("notice")
            why.setWordWrap(True)
            v.addWidget(why)


class ErrRow(QWidget):
    """错误账一行：码 / 出处 / 时间 / 详情 +「翻」。

    码是这一页唯一的「可点」入口：点它把全链路翻出来（哪条会话哪一轮、
    当天日志里哪几行），省得人去终端 grep。
    """

    def __init__(self, row: dict, on_find=None, parent=None):
        super().__init__(parent)
        self.setObjectName("kitPlain")
        self.data = row
        v = QVBoxLayout(self)
        v.setContentsMargins(0, 2, 0, 2)
        v.setSpacing(1)

        head = QHBoxLayout()
        head.setContentsMargins(0, 0, 0, 0)
        head.setSpacing(tokens.SPACE["sm"])
        code = QLabel(str(row.get("code") or "—"))
        code.setObjectName("cardZh")
        code.setTextInteractionFlags(Qt.TextSelectableByMouse)
        code.setToolTip("点「翻」看这个码的全链路")
        head.addWidget(code)
        head.addStretch(1)
        head.addWidget(_cell(_when(row.get("ts")), 74, "muted", right=True))
        if on_find:
            btn = kit.icon_button("翻", "按这个码翻全链路：哪条会话哪一轮、当天日志哪几行")
            btn.clicked.connect(lambda: on_find(str(row.get("code") or "")))
            head.addWidget(btn)
        v.addLayout(head)

        why = QLabel(f"{_fit(row.get('where'), 40)} · {_fit(row.get('detail'), 90)}")
        why.setObjectName("cardDesc")
        why.setWordWrap(True)
        v.addWidget(why)


class SlowRow(QWidget):
    """慢动作一行：工具名 + 耗时 + 成/败。只问「哪几步最慢」，不问为什么慢。"""

    def __init__(self, row: dict, parent=None):
        super().__init__(parent)
        self.setObjectName("kitPlain")
        self.data = row
        h = QHBoxLayout(self)
        h.setContentsMargins(0, 2, 0, 2)
        h.setSpacing(tokens.SPACE["sm"])
        name = QLabel(_fit(row.get("name") or "—", 26))
        name.setObjectName("cardZh")
        h.addWidget(name, 1)
        h.addWidget(_cell(_secs(row.get("elapsed")), 56, right=True))
        if row.get("ok"):
            h.addWidget(kit.Chip("成", "read"))
        else:
            h.addWidget(kit.Chip("败", "danger"))


def _clear(box: QVBoxLayout) -> None:
    """清空一个「只装行」的布局，末尾那条 stretch 留着。"""
    while box.count() > 1:
        item = box.takeAt(0)
        w = item.widget()
        if w is not None:
            w.setParent(None)
            w.deleteLater()


class FindDialog(QDialog):
    """按码翻全链路：码的出处、哪几条命中、当天日志原文。"""

    def __init__(self, found: dict, parent=None):
        super().__init__(parent)
        self.setWindowTitle("按码翻全链路")
        self.setModal(True)
        self.setMinimumWidth(680)
        self.found = found

        v = QVBoxLayout(self)
        v.setContentsMargins(tokens.SPACE["xl"], tokens.SPACE["lg"],
                             tokens.SPACE["xl"], tokens.SPACE["lg"])
        v.setSpacing(tokens.SPACE["md"])

        head = QLabel(str(found.get("code") or "—"))
        head.setObjectName("dlgTitle")
        head.setTextInteractionFlags(Qt.TextSelectableByMouse)
        v.addWidget(head)

        sub = QLabel("出处：" + (str(found.get("where") or "—")
                               if found.get("known") else "不认识的码（不是本程序发的）"))
        sub.setObjectName("muted")
        v.addWidget(sub)

        hits = found.get("hits") or []
        card = kit.Card("出过几次", "")
        if hits:
            for h in hits[:8]:
                line = QLabel(
                    f"{_when(h.get('ts'))} · {_fit(h.get('sid') or '—', 18)}"
                    f" · {_fit(h.get('turn_id') or '—', 12)}")
                line.setObjectName("cardDesc")
                card.add(line)
                why = QLabel(_fit(h.get("detail"), 160))
                why.setObjectName("muted")
                why.setWordWrap(True)
                card.add(why)
        else:
            card.add(QLabel("这几次开机没记到它（可能只在盘上）。"))
        v.addWidget(card)

        lines = found.get("lines") or []
        card2 = kit.Card("当天日志里的原文", found.get("why") or "")
        box = QPlainTextEdit()
        box.setReadOnly(True)
        box.setPlainText("\n".join(lines) if lines else "当天日志里没有这个码的原文。")
        box.setFixedHeight(180)
        card2.add(box)
        v.addWidget(card2)

        foot = QHBoxLayout()
        foot.addStretch(1)
        close = kit.button("关闭", "ghost")
        close.clicked.connect(self.accept)
        foot.addWidget(close)
        v.addLayout(foot)


class ObservePage(QWidget):
    """观测页本体。`load()` / `slow()` 可注入，测试里喂假账不用真跑轮次。"""

    def __init__(self, load=None, slow=None, parent=None):
        super().__init__(parent)
        self._load = load or _default_load
        self._slow = slow or _default_slow
        self._data: dict = {}
        self._sig = None

        v = QVBoxLayout(self)
        v.setContentsMargins(tokens.SPACE["lg"], tokens.SPACE["md"],
                             tokens.SPACE["lg"], tokens.SPACE["md"])
        v.setSpacing(tokens.SPACE["md"])

        # —— 标题行 ——
        head = QHBoxLayout()
        head.setSpacing(tokens.SPACE["sm"])
        title = QLabel("观测")
        title.setObjectName("dlgTitle")
        head.addWidget(title)
        self.scope = QLabel("")
        self.scope.setObjectName("muted")
        head.addWidget(self.scope)
        head.addStretch(1)
        self.live = kit.button("自动刷新", "tab")
        self.live.setCheckable(True)
        self.live.setChecked(True)
        self.live.setToolTip(f"每 {AUTO_MS // 1000} 秒重读一次账；轮次收口时才多一行")
        head.addWidget(self.live)
        self.refresh_btn = kit.button("刷新", "ghost")
        self.refresh_btn.clicked.connect(self.reload)
        head.addWidget(self.refresh_btn)
        v.addLayout(head)

        self.warn = QLabel("")
        self.warn.setObjectName("capWarn")
        self.warn.setVisible(False)
        v.addWidget(self.warn)

        # —— 四张数卡 ——
        self._stats = {}
        row = QHBoxLayout()
        row.setSpacing(tokens.SPACE["md"])
        for key, cap in (("turns", "跑过的轮次"), ("avg", "平均每轮耗时"),
                         ("fail", "工具失败率"), ("token", "累计 token")):
            card = kit.StatCard("-", cap)
            self._stats[key] = card
            row.addWidget(card, 1)
        v.addLayout(row)

        # —— 两栏 ——
        body = QHBoxLayout()
        body.setSpacing(tokens.SPACE["md"])

        left = QVBoxLayout()
        left.setSpacing(tokens.SPACE["sm"])
        self.turns_card = kit.Card(
            "最近几轮", "一行一轮，新的在上面。耗时是这一轮的整段时间，"
                     "token 是提问加回答的合计。")
        self._turns_head = self._header()
        self.turns_card.add(self._turns_head)
        self.turns_card.add_divider()
        self._turns_scroll = QScrollArea()
        self._turns_scroll.setWidgetResizable(True)
        self._turns_scroll.setFrameShape(QScrollArea.NoFrame)
        self._turns_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self._turns_host = QWidget()
        self._turns_host.setObjectName("kitPlain")
        self._turns = QVBoxLayout(self._turns_host)
        self._turns.setContentsMargins(0, 0, 0, 0)
        self._turns.setSpacing(tokens.SPACE["sm"])
        self._turns.addStretch(1)
        self._turns_scroll.setWidget(self._turns_host)
        self.turns_card.add(self._turns_scroll)
        left.addWidget(self.turns_card, 1)
        body.addLayout(left, 1)

        right = QVBoxLayout()
        right.setSpacing(tokens.SPACE["sm"])
        self.err_card = kit.Card("出错的地方", "内部故障才记账；工具失败也在里面。"
                                            "点「翻」看它出在哪条会话哪一轮、日志原文。")
        self._err_scroll = self._vscroll()
        self._errs = self._err_scroll._box
        self.err_card.add(self._err_scroll)
        right.addWidget(self.err_card, 1)

        self.slow_card = kit.Card("慢在哪", "从最近一份轨迹里挑最慢的几步；"
                                         "轨迹只留最近的那份会话，换会话就换账。")
        self._slow_scroll = self._vscroll(150)
        self._slows = self._slow_scroll._box
        self.slow_card.add(self._slow_scroll)
        right.addWidget(self.slow_card)

        wrap = QWidget()
        wrap.setObjectName("kitPlain")
        wrap.setFixedWidth(320)
        wrap.setLayout(right)
        body.addWidget(wrap)
        v.addLayout(body, 1)

        self.foot = QLabel("")
        self.foot.setObjectName("muted")
        self.foot.setWordWrap(True)
        v.addWidget(self.foot)

        self._timer = QTimer(self)
        self._timer.setInterval(AUTO_MS)
        self._timer.timeout.connect(self._auto)

    # ---------- 小拼装 ----------

    def _header(self) -> QWidget:
        bar = QWidget()
        bar.setObjectName("kitPlain")
        h = QHBoxLayout(bar)
        h.setContentsMargins(0, 0, 0, 0)
        h.setSpacing(tokens.SPACE["sm"])
        h.addWidget(_cell("时间", COL_W["when"], "groupTitle"))
        h.addWidget(_cell("模型", COL_W["model"], "groupTitle"))
        h.addWidget(_cell("步", COL_W["steps"], "groupTitle", right=True))
        h.addWidget(_cell("工具", COL_W["tools"], "groupTitle", right=True))
        h.addWidget(_cell("耗时", COL_W["elapsed"], "groupTitle", right=True))
        h.addWidget(_cell("token", COL_W["token"], "groupTitle", right=True))
        h.addWidget(_cell("结果", COL_W["verdict"], "groupTitle"))
        h.addStretch(1)
        return bar

    def _vscroll(self, height: int = 0) -> QScrollArea:
        sc = QScrollArea()
        sc.setWidgetResizable(True)
        sc.setFrameShape(QScrollArea.NoFrame)
        sc.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        if height:
            sc.setFixedHeight(height)
        host = QWidget()
        host.setObjectName("kitPlain")
        box = QVBoxLayout(host)
        box.setContentsMargins(0, 0, 0, 0)
        box.setSpacing(tokens.SPACE["sm"])
        box.addStretch(1)
        sc.setWidget(host)
        sc._host = host
        sc._box = box
        return sc

    # ---------- 数据 ----------

    def reload(self) -> None:
        try:
            data = self._load() or {}
        except Exception as e:                    # noqa: BLE001
            data = {}
            self.warn.setText(f"账读不出来：{type(e).__name__}: {e}")
            self.warn.setVisible(True)
        try:
            slow = list(self._slow() or [])
        except Exception as e:                    # noqa: BLE001
            slow = []
            self.warn.setText(f"轨迹读不出来：{type(e).__name__}: {e}")
            self.warn.setVisible(True)
        self._data = data
        self._sig = self._signature(data, slow)
        self._paint(data, slow)

    @staticmethod
    def _signature(data: dict, slow: list):
        """只看「账有没有变」，没变就不重画——三秒一次全量重建会把滚动位置顶掉。"""
        m = data.get("metrics") or []
        e = data.get("errors") or []
        newest = m[-1].get("ts") if m else 0
        return (len(m), newest, len(e), len(slow))

    def _auto(self) -> None:
        if not self.isVisible():
            return
        try:
            data = self._load() or {}
            slow = list(self._slow() or [])
        except Exception:                         # noqa: BLE001  silent-ok: 后台刷新出错就等下一跳，别弹窗打断
            return
        if self._signature(data, slow) != self._sig:
            self._data = data
            self._sig = self._signature(data, slow)
            self._paint(data, slow)

    # ---------- 画 ----------

    def _paint(self, data: dict, slow: list) -> None:
        s = data.get("summary") or {}
        rows = list(data.get("metrics") or [])
        errs = list(data.get("errors") or [])

        turns = int(s.get("turns") or 0)
        calls = int(s.get("tool_calls") or 0)
        fails = int(s.get("tool_fails") or 0)
        self._stats["turns"].set_value(str(turns))
        self._stats["turns"].cap.setText(
            f"进程内记账；盘上累计 {int(s.get('written') or 0)} 轮")
        self._stats["avg"].set_value(_secs(s.get("avg_elapsed")))
        self._stats["avg"].cap.setText("一轮从开跑到收口的整段时间")
        self._stats["fail"].set_value(
            f"{fails / calls * 100:.0f}%" if calls else "—")
        self._stats["fail"].cap.setText(
            f"{fails} 次失败 / 共 {calls} 次调用" if calls else "这几次开机还没调过工具")
        self._stats["token"].set_value(_num(int(s.get("prompt") or 0)
                                           + int(s.get("completion") or 0)))
        self._stats["token"].cap.setText("提问 + 回答，按服务端报的用量")

        # 折线：最近 20 轮的耗时趋势（归一化到 0~1，只让人看出「在变快还是变慢」）
        spans = [float(r.get("elapsed") or 0) for r in rows]
        top = max(spans) if spans else 0.0
        if top > 0:
            self._stats["avg"].set_spark([x / top for x in spans])
        else:
            self._stats["avg"].set_spark([])

        self.scope.setText(
            f"这几次开机：{turns} 轮 · 出错 {int(s.get('errors') or 0)} 处" if turns
            else "这几次开机还没跑完一轮")
        self.foot.setText(
            "账在 %s 下：metrics.jsonl（一轮一行）、errors.jsonl（故障一处一行）、"
            "trace\\<会话>.jsonl（事件流水）。这里只读，清盘去「设置 · 存储」。"
            % self._log_dir_text())

        _clear(self._turns)
        if not rows:
            self._turns.insertWidget(0, kit.EmptyState(
                "还没有跑完一轮",
                "跑完一轮这里就多一行；正在跑的那轮要收口才记账。", glyph="▤"))
        else:
            for r in reversed(rows):
                self._turns.insertWidget(self._turns.count() - 1, TurnRow(r))

        _clear(self._errs)
        if not errs:
            self._errs.insertWidget(0, kit.EmptyState(
                "没有出错记录", "工具失败与内部故障都会落到这里。", glyph="✓"))
        else:
            for r in reversed(errs):
                self._errs.insertWidget(self._errs.count() - 1, ErrRow(r, self.find))

        _clear(self._slows)
        if not slow:
            self._slows.insertWidget(0, kit.EmptyState(
                "还没有轨迹", "跑过一轮才有；轨迹只留最近一份会话。", glyph="◷"))
        else:
            for r in slow:
                self._slows.insertWidget(self._slows.count() - 1, SlowRow(r))

    @staticmethod
    def _log_dir_text() -> str:
        try:
            from ui.shell.adapter import KERNELS
            return str(KERNELS.log_root())
        except Exception:                 # noqa: BLE001  silent-ok: 只是脚注里那行路径，读不到就退成代词
            return "var\\log"

    # ---------- 翻码 ----------

    def find(self, code: str) -> None:
        try:
            from ui.shell.adapter import KERNELS
            found = KERNELS.find(code)
        except Exception as e:                    # noqa: BLE001
            self.warn.setText(f"翻不出来：{type(e).__name__}: {e}")
            self.warn.setVisible(True)
            return
        kit.exec_modal(FindDialog(found, self))   # 查找框内容多，先量完再显示，别闪窄条（#49）

    # ---------- 显隐 ----------

    def showEvent(self, ev) -> None:
        super().showEvent(ev)
        if self._sig is None:
            self.reload()
        self._sync_timer()

    def hideEvent(self, ev) -> None:
        super().hideEvent(ev)
        self._sync_timer()

    def _sync_timer(self) -> None:
        """只在「窗口开着 + 勾了自动刷新」时才转：关掉就停，不白扫盘。"""
        want = self.isVisible() and self.live.isChecked()
        if want and not self._timer.isActive():
            self._timer.start()
        elif not want and self._timer.isActive():
            self._timer.stop()


def show_observe(host):
    """开观测窗（S7n-3 从 main_window 搬来）：非模态、常驻复用，要能一边跑一边看。

    每次抬起来都重读一遍账（窗口隐藏期间可能又跑了好几轮），但页面是同一个实例，
    滚动位置、翻过的码都还在。
    """
    win = getattr(host, "observe_win", None)
    if win is None:
        win = open_observe(host)
        host.observe_win = win              # 留住引用：隐藏后再开复用同一实例
    page = getattr(win, "_page", None)
    if page is not None:
        page.reload()
    win.show()
    win.raise_()
    win.activateWindow()
    return win


def open_observe(parent, load=None, slow=None):
    """弹观测窗。非模态：要能边说边看，一边跑一边盯。

    关掉只是隐藏（由调用方留住实例再 show 回来），账不重建。
    """
    win = QDialog(parent)
    win.setObjectName("observeWindow")
    win.setWindowTitle("Halm · 观测")
    win.setModal(False)
    win.resize(1040, 700)
    v = QVBoxLayout(win)
    v.setContentsMargins(0, 0, 0, 0)
    page = ObservePage(load, slow, win)
    v.addWidget(page)
    win._page = page                     # 别让页面被回收，测试也要摸
    return win
