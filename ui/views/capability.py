"""能力页（S7o-14）：这台客户端现在能干什么，一页看完。

**它不是「设置 · 工具」的复刻。** 那一页是配置：按组列工具、每行一个开关。
这一页是**清点**：8 个能力域各有多少工具、哪些要放行、插件接了几个。
所以这里一个开关都没有——只读，开关的事在设置里改，页脚写清楚去路。

页面结构（三栏，跟主窗口一个规矩）：

    ┌ 四张统计卡：工具 / 能力域 / 执行类 / 插件 ┐
    │ 左 176：能力域列表（label + 工具数）        │
    │ 中  ：选中域的工具（名字 / 权限 / 一句话）  │
    │ 右 240：接入状态（权限档 / 危险开关 / 这个域的权限点） │

数据只从 `load()` 拿：默认走 `ui.shell.adapter` 那层的 `capability_catalog()`。
页面自己不 import core.tools —— 好让它在测试里被喂一份假数据直接跑。
"""
from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QFrame, QHBoxLayout, QLabel, QLineEdit, QListWidget, QListWidgetItem,
    QScrollArea, QSizePolicy, QVBoxLayout, QWidget,
)

from core import tokens
from ui.widgets import kit

MODE_TEXT = {"read": "只读", "write": "可写", "exec": "执行"}
MODE_TONE = {"read": "read", "write": "write", "exec": "exec"}


def _default_load() -> dict:
    from ui.shell.adapter import KERNELS
    return KERNELS.capability_catalog()


class ToolRow(QFrame):
    """一行工具：名字 + 权限胶囊 +（右）所属组，下面一句话说明。

    不画风险条：那一竖条是配置页的「开/关」语义，这里没有开关，
    画上去会让人以为能点。权限只用胶囊说——它本来就在 tokens 的语义色里。
    """

    def __init__(self, item: dict, parent=None):
        super().__init__(parent)
        self.setObjectName("toolCard")
        v = QVBoxLayout(self)
        v.setContentsMargins(tokens.SPACE["md"], tokens.SPACE["sm"],
                             tokens.SPACE["md"], tokens.SPACE["sm"])
        v.setSpacing(3)

        head = QHBoxLayout()
        head.setContentsMargins(0, 0, 0, 0)
        head.setSpacing(6)
        name = QLabel(item.get("name", ""))
        name.setObjectName("cardZh")
        head.addWidget(name)
        head.addWidget(kit.Chip(MODE_TEXT.get(item.get("mode"), item.get("mode", "")),
                                MODE_TONE.get(item.get("mode"), "muted")))
        head.addStretch(1)
        group = QLabel(item.get("group", ""))
        group.setObjectName("cardEn")
        head.addWidget(group)
        v.addLayout(head)

        desc = QLabel(item.get("desc", ""))
        desc.setObjectName("cardDesc")
        desc.setWordWrap(True)
        v.addWidget(desc)


class DomainItem(QWidget):
    """能力域列表的一行：中文名 + 工具数。数字右对齐，扫一眼就知道哪堆最大。"""

    def __init__(self, label: str, count: int, parent=None):
        super().__init__(parent)
        self.setObjectName("kitPlain")
        h = QHBoxLayout(self)
        h.setContentsMargins(2, 0, 4, 0)
        h.setSpacing(6)
        self.name = QLabel(label)
        self.name.setObjectName("capDomainName")
        h.addWidget(self.name)
        h.addStretch(1)
        self.num = QLabel(str(count))
        self.num.setObjectName("capDomainNum")
        h.addWidget(self.num)


class KV(QWidget):
    """右栏一行：小标题在上、值在下。

    不用 `FormRow`：那一行的标签列固定 132px，右栏只有 232，值就剩不到一行字，
    「未放行（配置 → enable_shell）」会被折成两截叠在一起。窄栏里上下排才对。
    """

    def __init__(self, label: str, value: str = "-", parent=None):
        super().__init__(parent)
        self.setObjectName("kitPlain")
        v = QVBoxLayout(self)
        v.setContentsMargins(0, 0, 0, 0)
        v.setSpacing(1)
        self.key = QLabel(label)
        self.key.setObjectName("groupTitle")
        v.addWidget(self.key)
        self.val = QLabel(value)
        self.val.setObjectName("muted")
        self.val.setWordWrap(True)
        v.addWidget(self.val)

    def setText(self, text: str) -> None:            # noqa: N802
        self.val.setText(text)


class CapabilityPage(QWidget):
    """能力页本体。`load()` 可以注入，测试里喂假目录不用真装工具。"""

    def __init__(self, load=None, parent=None):
        super().__init__(parent)
        self._load = load or _default_load
        self._data: dict = {}
        self._domain = ""
        self._q = ""

        v = QVBoxLayout(self)
        v.setContentsMargins(tokens.SPACE["lg"], tokens.SPACE["md"],
                             tokens.SPACE["lg"], tokens.SPACE["md"])
        v.setSpacing(tokens.SPACE["md"])

        # —— 四张统计卡 ——
        self._stats = {}
        row = QHBoxLayout()
        row.setSpacing(tokens.SPACE["md"])
        for key, cap in (("tools", "工具"), ("domains", "能力域"),
                         ("exec", "需放行执行"), ("plugins", "插件工具")):
            card = kit.StatCard("-", cap)
            self._stats[key] = card
            row.addWidget(card, 1)
        v.addLayout(row)

        self.warn = QLabel("")
        self.warn.setObjectName("capWarn")
        self.warn.setVisible(False)
        v.addWidget(self.warn)

        # —— 三栏 ——
        body = QHBoxLayout()
        body.setSpacing(tokens.SPACE["md"])

        self.nav = QListWidget()
        self.nav.setObjectName("groupNav")
        self.nav.setFixedWidth(168)
        self.nav.setFocusPolicy(Qt.NoFocus)
        self.nav.currentRowChanged.connect(self._on_domain)
        body.addWidget(self.nav)

        mid = QVBoxLayout()
        mid.setSpacing(tokens.SPACE["sm"])
        self.search = QLineEdit()
        self.search.setPlaceholderText("筛工具名或说明…")
        self.search.setClearButtonEnabled(True)
        self.search.textChanged.connect(self._on_search)
        mid.addWidget(self.search)

        # 域头：中栏第一行先说清「你现在看的这堆是什么」。
        # 只靠左栏那一行高亮，滚到第三个工具时人就忘了自己点的是哪个域。
        self.head = QVBoxLayout()
        self.head.setContentsMargins(0, 0, 0, 0)
        self.head.setSpacing(1)
        self.head_name = QLabel("")
        self.head_name.setObjectName("panelTitle")
        self.head_note = QLabel("")
        self.head_note.setObjectName("muted")
        self.head_note.setWordWrap(True)
        self.head.addWidget(self.head_name)
        self.head.addWidget(self.head_note)
        mid.addLayout(self.head)

        self.scroll = QScrollArea()
        self.scroll.setObjectName("settingsScroll")
        self.scroll.setWidgetResizable(True)
        self.scroll.setFrameShape(QScrollArea.NoFrame)
        self.holder = QWidget()
        self.holder.setObjectName("capHolder")
        self.hv = QVBoxLayout(self.holder)
        self.hv.setContentsMargins(0, 0, 0, 0)
        self.hv.setSpacing(tokens.SPACE["sm"])
        self.hv.addStretch(1)
        self.scroll.setWidget(self.holder)
        mid.addWidget(self.scroll, 1)

        self.foot = QLabel("开关在「设置 · 工具」里改；这一页只清点，不动手。")
        self.foot.setObjectName("muted")
        mid.addWidget(self.foot)
        body.addLayout(mid, 1)

        side = QVBoxLayout()
        side.setSpacing(tokens.SPACE["sm"])
        self.card_in = kit.Card("接入状态")
        self._why = {}
        for key, label in (("perm", "权限档"), ("shell", "危险开关"),
                           ("by_mode", "读 / 写 / 执行"), ("mcp", "插件工具")):
            row = KV(label)
            self.card_in.add(row)
            self._why[key] = row
        side.addWidget(self.card_in)

        self.card_caps = kit.Card("这个域用到")
        self.caps_line = QLabel("")
        self.caps_line.setWordWrap(True)
        self.card_caps.add(self.caps_line)
        self.card_caps.note.setText("域声明的权限点：域里的每个工具都得落在它里面。")
        side.addWidget(self.card_caps)
        side.addStretch(1)

        wrap = QWidget()
        wrap.setObjectName("kitPlain")
        wrap.setFixedWidth(232)
        wrap.setLayout(side)
        body.addWidget(wrap)

        v.addLayout(body, 1)

    # ---------- 数据 ----------

    def reload(self) -> None:
        try:
            self._data = self._load() or {}
        except Exception as e:                       # noqa: BLE001
            self._data = {}
            self.warn.setText(f"能力清单读不出来：{type(e).__name__}: {e}")
            self.warn.setVisible(True)
        self._paint()

    def _paint(self) -> None:
        d = self._data
        doms = d.get("domains") or []
        by = d.get("by_mode") or {}
        self._stats["tools"].set_value(str(d.get("total", 0)))
        self._stats["domains"].set_value(str(len(doms)))
        self._stats["exec"].set_value(str(by.get("exec", 0)))
        self._stats["plugins"].set_value(str(d.get("plugins", 0)))

        perm = d.get("perm") or {}
        self._why["perm"].setText(str(perm.get("label") or "未配置"))
        self._why["shell"].setText("已放行" if d.get("shell") else "未放行（配置 → enable_shell）")
        self._why["by_mode"].setText(
            f"{by.get('read', 0)} / {by.get('write', 0)} / {by.get('exec', 0)}")
        self._why["mcp"].setText(f"{d.get('plugins', 0)} 个（MCP 插件）")

        errs = d.get("errors") or []
        if errs:
            self.warn.setText(f"{len(errs)} 处域声明有问题：" + "；".join(errs[:3]))
            self.warn.setVisible(True)

        keep = self._domain
        self.nav.blockSignals(True)
        self.nav.clear()
        for dm in doms:
            it = QListWidgetItem()
            it.setData(Qt.UserRole, dm["name"])
            self.nav.addItem(it)
            self.nav.setItemWidget(it, DomainItem(dm["label"], dm["count"]))
        self.nav.blockSignals(False)

        idx = 0
        for i, dm in enumerate(doms):
            if dm["name"] == keep:
                idx = i
        if doms:
            self.nav.setCurrentRow(idx)
            self._domain = doms[idx]["name"]
        self._paint_tools()

    def _domains(self) -> list:
        return self._data.get("domains") or []

    def _current(self) -> dict:
        for dm in self._domains():
            if dm["name"] == self._domain:
                return dm
        ds = self._domains()
        return ds[0] if ds else {}

    def _on_domain(self, row: int) -> None:
        ds = self._domains()
        if 0 <= row < len(ds):
            self._domain = ds[row]["name"]
            self._paint_tools()

    def _on_search(self, text: str) -> None:
        self._q = (text or "").strip().lower()
        self._paint_tools()

    # ---------- 中栏 ----------

    def _clear_tools(self) -> None:
        while self.hv.count() > 1:
            item = self.hv.takeAt(0)
            w = item.widget()
            if w is not None:
                w.setParent(None)
                w.deleteLater()

    def _matches(self) -> list:
        """搜索时跨域找，不搜索时只看当前域。

        搜的是「我记得有个叫 xxx 的工具，在哪个域来着」——这时候还限制在当前域
        就是跟人较劲。所以搜索态直接把全域摊平，每条前面标出它属于哪个域。
        """
        q = self._q
        ds = self._domains()
        if not q:
            return [(self._current().get("label", ""), t) for t in self._current().get("tools", [])]
        out = []
        for dm in ds:
            for t in dm.get("tools", []):
                blob = f"{t.get('name','')} {t.get('desc','')}".lower()
                if q in blob:
                    out.append((dm["label"], t))
        return out

    def _paint_tools(self) -> None:
        self._clear_tools()
        dm = self._current()
        caps = dm.get("caps") or []
        self.caps_line.setText(" · ".join(caps) if caps else "（这个域没声明权限点）")

        rows = self._matches()
        if self._q:
            self.head_name.setText(f"{len(rows)} 个工具")
            self.head_note.setText(f"全域搜索「{self._q}」")
        else:
            self.head_name.setText(dm.get("label") or "")
            self.head_note.setText(f"{dm.get('count', 0)} 个工具 · {dm.get('desc') or ''}")

        if not rows:
            box = kit.EmptyState("没找到", "换个词试试，或者左边换个域。")
            self.hv.insertWidget(0, box)
            return
        last = None
        for label, t in rows:
            if self._q and label != last:
                head = QLabel(label)
                head.setObjectName("groupTitle")
                self.hv.insertWidget(self.hv.count() - 1, head)
                last = label
            self.hv.insertWidget(self.hv.count() - 1, ToolRow(t))


def show_capability(host):
    """开能力页（S7n-3 从 main_window 搬来）。每次现装一份数据：工具开关在设置里
    刚改过，这一页就该是新的。

    做成模态：它是一份清点表，看完就关，不留在后台占一块屏幕。
    对话框要跟着主窗口走，所以引用得留在宿主上（`_cap_dlg`）。
    """
    dlg = open_capability(host)
    host._cap_dlg = dlg
    kit.exec_modal(dlg)      # 能力页内容多，先量完尺寸再显示，别闪窄条（#49）
    return dlg


def open_capability(parent, load=None):
    """弹能力页。窗口是模态的：它是一份「清点表」，看完就关，不留在后台。"""
    from PySide6.QtWidgets import QDialog

    dlg = QDialog(parent)
    dlg.setObjectName("capDialog")
    dlg.setWindowTitle("能力")
    dlg.resize(1000, 700)
    v = QVBoxLayout(dlg)
    v.setContentsMargins(0, 0, 0, 0)
    page = CapabilityPage(load, dlg)
    v.addWidget(page)
    page.reload()
    dlg._page = page                      # 别让页面被回收，测试也要摸
    return dlg
