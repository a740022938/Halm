"""左侧导航栏：会话历史列表 + 底部入口。

列表内容是数据驱动的——主窗口给什么就显示什么（store.list_meta 的产物）。
点一项切换会话，右键能删。
"""
import time

from PySide6.QtCore import QSize, Qt, QTimer, Signal
from PySide6.QtWidgets import (
    QFrame, QLabel, QLineEdit, QListWidget, QListWidgetItem, QMenu, QSizePolicy,
    QWidget, QVBoxLayout,
)

from ui.widgets import kit

ROW_H = 46          # 两行条目：13px 标题 + 11px 副行 + 上下内距


def fmt_time(ts: float) -> str:
    if not ts:
        return ""
    t = time.localtime(ts)
    now = time.localtime()
    if (t.tm_year, t.tm_yday) == (now.tm_year, now.tm_yday):
        return time.strftime("%H:%M", t)
    if t.tm_year == now.tm_year:
        return time.strftime("%m-%d %H:%M", t)
    return time.strftime("%Y-%m-%d", t)


class SessionRow(QWidget):
    """会话条目：第一行标题，第二行时间 · 条数。

    **为什么是 item widget 而不是两行文本。** 列表项本身只认一行字
    （换行会把「长标题截断」变成「条目里长出一截」），所以第二行得自己画。
    代价是这层会挡住列表的鼠标事件，于是整层设成「鼠标穿透」：
    点选、悬停、右键菜单照旧落在列表上，这一层只负责长得好看。
    """

    def __init__(self, title: str, sub: str, parent=None):
        super().__init__(parent)
        self.setObjectName("sessionRow")
        self.setAttribute(Qt.WA_TransparentForMouseEvents, True)
        self._full = title
        v = QVBoxLayout(self)
        v.setContentsMargins(10, 5, 8, 5)
        v.setSpacing(1)
        self.title = QLabel(title)
        self.title.setObjectName("sessTitle")
        self.title.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)
        self.sub = QLabel(sub)
        self.sub.setObjectName("sessSub")
        v.addWidget(self.title)
        v.addWidget(self.sub)

    def resizeEvent(self, e):
        super().resizeEvent(e)
        fm = self.title.fontMetrics()
        self.title.setText(fm.elidedText(self._full, Qt.ElideRight, max(20, self.title.width())))

    def set_selected(self, on: bool) -> None:
        self.title.setProperty("sel", "on" if on else "off")
        self.title.style().unpolish(self.title)
        self.title.style().polish(self.title)


class Sidebar(QFrame):
    new_session = Signal()
    settings = Signal()
    mcp_manage = Signal()
    capability = Signal()
    observe = Signal()
    browser = Signal()
    imagegen = Signal()
    videogen = Signal()
    downloads = Signal()
    session_selected = Signal(str)
    session_delete = Signal(str)
    session_export = Signal(str)
    search_changed = Signal(str)
    autonomous_new = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("sidebar")
        self.setMinimumWidth(186)
        self._guard = False

        v = QVBoxLayout(self)
        v.setContentsMargins(12, 12, 12, 12)
        v.setSpacing(8)

        # 字标：这一栏是「我在用哪个程序」的第一眼落点。版本号不写在这儿——
        # 一升级就过时，而且它属于「关于」，不属于导航。
        brand = kit.Band()
        word = QLabel("HALM")
        word.setObjectName("brandWord")
        brand.add(word)
        brand.stretch()
        self.conn_dot = QLabel("本机")
        self.conn_dot.setObjectName("sideBadge")
        brand.add(self.conn_dot)
        v.addWidget(brand)

        # 分组标题 + 条数：标题回答「这是什么」，条数回答「值不值得滚」。
        row = kit.Band()
        head = QLabel("会话")
        head.setObjectName("sideTitle")
        row.add(head)
        row.stretch()
        self.count = QLabel("")
        self.count.setObjectName("sideBadge")
        row.add(self.count)
        v.addWidget(row)

        # 搜历史：会话一多，列表就成了滚动条游戏。输入即搜（220ms 停手才真查，
        # 边打边查会把老会话文件翻十几遍），清空即还原。
        self.search = QLineEdit()
        self.search.setObjectName("sideSearch")
        self.search.setPlaceholderText("搜历史对话…")
        self.search.setClearButtonEnabled(True)
        self.search.textChanged.connect(self._on_search_typed)
        v.addWidget(self.search)

        self._search_timer = QTimer(self)
        self._search_timer.setSingleShot(True)
        self._search_timer.setInterval(220)
        self._search_timer.timeout.connect(
            lambda: self.search_changed.emit(self.search.text().strip()))

        self.list = QListWidget()
        self.list.setObjectName("sessionList")
        self.list.setFrameShape(QListWidget.NoFrame)
        self.list.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.list.setTextElideMode(Qt.ElideRight)   # 长标题末尾省略，不横向滚动
        self.list.setWordWrap(False)
        self.list.currentItemChanged.connect(self._on_current_changed)
        self.list.setContextMenuPolicy(Qt.CustomContextMenu)
        self.list.customContextMenuRequested.connect(self._on_menu)
        v.addWidget(self.list, 1)

        self.hint = QLabel("还没有历史会话")
        self.hint.setObjectName("sideEmptyText")
        self.hint.setWordWrap(True)
        self.hint.setAlignment(Qt.AlignCenter)
        # 空态跟列表占同一个 stretch 位：谁显示谁吃掉这整块地方。
        # 以前 hint 挂在列表底下，于是空列表时那句话被顶到窗口最下面——
        # 读起来像状态栏，不像「这儿还没有东西」。
        self.empty = QWidget()
        self.empty.setObjectName("sideEmpty")
        el = QVBoxLayout(self.empty)
        el.setContentsMargins(6, 0, 6, 0)
        el.addStretch(1)
        el.addWidget(self.hint)
        el.addStretch(1)
        v.addWidget(self.empty, 1)
        self.empty.hide()

        v.addWidget(kit.Divider())
        self.add_btn = kit.button("＋ 新会话", "ghost")
        self.add_btn.setObjectName("sideNew")
        self.add_btn.setToolTip("开一个新会话（Ctrl+N）")
        self.add_btn.clicked.connect(lambda: self.new_session.emit())
        v.addWidget(self.add_btn)

        # 底部那一行入口：它们都是「低频，但必须一眼找得到」。
        # 竖着摞的时候，最下面那颗永远贴着窗口边缘，像被挤出去的。
        # 13m 起 7 颗了：一行铺开每颗只有 26px，两字标题 12 号就会被裁字，
        # 所以分两行——上行「指挥这台机」，下行「壳里的工具 + 设置」。
        row1 = kit.Band(spacing=6)
        self.auto_btn = kit.button("自治", "tab")
        self.auto_btn.setToolTip("开一个独立长任务会话：自动规划→动手→客观验收→不过回炉，"
                                 "直到验收通过或触护栏停下")
        self.auto_btn.clicked.connect(lambda: self.autonomous_new.emit())
        self.cap_btn = kit.button("能力", "tab")
        self.cap_btn.setToolTip("这台客户端现在能干什么：8 个能力域、各域工具、哪些要放行")
        self.cap_btn.clicked.connect(lambda: self.capability.emit())
        self.obs_btn = kit.button("观测", "tab")
        self.obs_btn.setToolTip("最近几轮各花了多少、哪一步慢、哪个地方出过错码；"
                                "码可一键翻全链路")
        self.obs_btn.clicked.connect(lambda: self.observe.emit())
        for b in (self.auto_btn, self.cap_btn, self.obs_btn):
            b.setMinimumHeight(28)
            b.setMinimumWidth(0)
            row1.add(b, 1)
        v.addWidget(row1)

        row2 = kit.Band(spacing=6)
        self.browse_btn = kit.button("浏览", "tab")
        self.browse_btn.setToolTip("打开壳里的浏览器：地址栏指挥它，也能自己在那窗口里点\n"
                                   "（第一次用要在 设置 · 浏览器 里装一次，约 660MB）")
        self.browse_btn.clicked.connect(lambda: self.browser.emit())
        self.gen_btn = kit.button("出图", "tab")
        self.gen_btn.setToolTip("自己定尺寸/步数/种子出图（和 AI 出图共用同一条链路、同一张卡，\n"
                                "谁在出图另一边就排队）")
        self.gen_btn.clicked.connect(lambda: self.imagegen.emit())
        self.vid_btn = kit.button("出视频", "tab")
        self.vid_btn.setToolTip("自己定尺寸/帧数/种子出片（能看进度、能中途停；\n"
                                "和 AI 出视频、出图共用同一张卡，谁在动另一边就排队）")
        self.vid_btn.clicked.connect(lambda: self.videogen.emit())
        for b in (self.browse_btn, self.gen_btn, self.vid_btn):
            b.setMinimumHeight(28)
            b.setMinimumWidth(0)
            row2.add(b, 1)
        v.addWidget(row2)

        row3 = kit.Band(spacing=6)
        self.mcp_btn = kit.button("插件", "tab")
        self.mcp_btn.setToolTip("MCP：打开设置里那一页，接/卸/探工具/配权限（壳自带的那几台也在里面）")
        self.mcp_btn.clicked.connect(lambda: self.mcp_manage.emit())
        self.dl_btn = kit.button("下载", "tab")
        self.dl_btn.setToolTip("下载队列：贴链接就能下，能看进度、暂停/继续/取消，\n"
                               "也有下过什么的历史（底层还是壳里那个下载器）")
        self.dl_btn.clicked.connect(lambda: self.downloads.emit())
        self.set_btn = kit.button("设置", "tab")
        self.set_btn.clicked.connect(lambda: self.settings.emit())
        for b in (self.mcp_btn, self.dl_btn, self.set_btn):
            b.setMinimumHeight(28)
            b.setMinimumWidth(0)
            row3.add(b, 1)
        v.addWidget(row3)

    # ---------- 数据 ----------

    def set_sessions(self, metas: list, current_id: str = "") -> None:
        self._guard = True
        self.list.clear()
        for m in metas:
            it = QListWidgetItem(m["title"])
            it.setData(Qt.UserRole, m["id"])
            # 标题取的是第一句提问（「动手吧！」这种啥都看不出），
            # 第二行给时间和条数，悬停再补「最后干成了什么」
            tip = f"{fmt_time(m['updated'])} · {m['count']} 条消息"
            if m.get("gist"):
                tip += f"\n结果：{m['gist']}"
            it.setToolTip(tip)
            it.setSizeHint(QSize(0, ROW_H))
            self.list.addItem(it)
            self.list.setItemWidget(
                it, SessionRow(m["title"], f"{fmt_time(m['updated'])} · {m['count']} 条",
                               self.list))
            if m["id"] == current_id:
                self.list.setCurrentItem(it)
        self._guard = False
        self._sync_empty("" if metas else "还没有历史会话")
        self._set_count(len(metas))
        self._paint_sel()

    def _set_count(self, n: int) -> None:
        """条数：0 时不显示，免得「0」比空列表还刺眼。"""
        self.count.setText(f"{n}" if n else "")

    def _sync_empty(self, text: str) -> None:
        """列表空了就换成居中的一句说明（没有命中 / 还没有会话）。"""
        self.hint.setText(text)
        self.empty.setVisible(bool(text))
        self.list.setVisible(not text)

    def current_id(self) -> str:
        it = self.list.currentItem()
        return it.data(Qt.UserRole) if it else ""

    def search_text(self) -> str:
        return self.search.text().strip()

    def set_search_results(self, hits: list, query: str = "", current_id: str = "") -> None:
        """搜索结果顶到列表里：标题一行，悬停能看见命中的原话。

        搜索框里的字由主窗口管（它才是查 store 的那个），这里只负责显示。
        """
        self._guard = True
        self.list.clear()
        for h in hits:
            it = QListWidgetItem(h["title"])
            it.setData(Qt.UserRole, h["id"])
            tip = [f"{fmt_time(h['updated'])} · {h['count']} 条消息"]
            if h.get("gist"):
                tip.append(f"结果：{h['gist']}")
            for hit in (h.get("hits") or [])[:2]:
                who = "你" if hit.get("role") == "user" else "它"
                tip.append(f"{who}：{hit.get('text') or ''}")
            if h.get("loose"):
                tip.append("（模糊匹配：原句没有原样命中，只对上了几个词片）")
            it.setToolTip("\n".join(tip))
            it.setSizeHint(QSize(0, ROW_H))
            self.list.addItem(it)
            self.list.setItemWidget(
                it, SessionRow(h["title"], f"{fmt_time(h['updated'])} · {h['count']} 条",
                               self.list))
            if h["id"] == current_id:
                self.list.setCurrentItem(it)
        self._guard = False
        self._sync_empty("" if hits else f"没找到「{query}」")
        self._set_count(len(hits))
        self._paint_sel()

    def _paint_sel(self) -> None:
        """把「选中」这件事画到条目上：列表自己那层底色管不了里面的字色。"""
        cur = self.list.currentItem()
        for i in range(self.list.count()):
            it = self.list.item(i)
            row = self.list.itemWidget(it)
            if isinstance(row, SessionRow):
                row.set_selected(it is cur)

    # ---------- 交互 ----------

    def _on_search_typed(self, text: str) -> None:
        if not text.strip():                 # 清空：立刻还原，不让人等那 220ms
            self._search_timer.stop()
            self.search_changed.emit("")
            return
        self._search_timer.start()

    def _on_current_changed(self, cur, _prev) -> None:
        if self._guard or cur is None:
            return
        self._paint_sel()
        self.session_selected.emit(cur.data(Qt.UserRole))

    def _on_menu(self, pos) -> None:
        it = self.list.itemAt(pos)
        if it is None:
            return
        sid = it.data(Qt.UserRole)
        menu = QMenu(self)
        act_export = menu.addAction("导出为 .md")
        menu.addSeparator()
        act_del = menu.addAction("删除这个会话")
        act = menu.exec(self.list.viewport().mapToGlobal(pos))
        if act is act_export:
            self.session_export.emit(sid)
        elif act is act_del:
            self.session_delete.emit(sid)
