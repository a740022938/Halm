"""插头管理：加/删/改、探测工具、逐个配权限。

“插头”就是原来的 MCP server——一个能自己长出工具的外挂进程。
改叫插头是因为界面上的问题只有一个：「这东西插上去，Agent 多了几只手」。
工具箱是插头，浏览器是插头，以后写的任何 stdio server 也是插头。

同一份界面能用两种方式挂出来：
- `McpDialog(cfg)`             独立对话框（侧栏那个按钮走这条）
- `McpDialog(cfg, embed=True)` 设置里的「插头」页签（保存交给设置统一管）

以前加一台得手改 config.json（命令、参数、工具权限三层嵌套），错一个引号
整块失效。现在把同一份数据摆成界面：左边清单，右边详情，权限表点着改。
"""
import os

from PySide6.QtCore import Qt, QThread, Signal
from PySide6.QtWidgets import (
    QAbstractItemView, QCheckBox, QComboBox, QDialog, QDialogButtonBox, QFrame,
    QFileDialog, QHBoxLayout, QHeaderView, QLabel, QLineEdit,
    QListWidget, QListWidgetItem, QMenu, QMessageBox, QPlainTextEdit,
    QPushButton, QScrollArea, QSpinBox, QTableWidget, QTableWidgetItem,
    QVBoxLayout, QWidget,
)

from core import dlengine, mcpcfg
from core.infra import config
from ui.widgets import kit

ROLE = Qt.UserRole

# 「＋ 添加」里那几样常备插头。
# 只填机器上真实存在的东西，填错的留给探测去报错——猜路径比留空更坑。
# 路径一律写占位符：`{py}` 壳的解释器、`{shell}` 仓库根。写死 D:\Halm
# 的话仓库一搬家、换台机器，这四台全废，而且界面上看不出是哪儿不对。
# 工具箱那个解释器是它自己的 venv，本来就住在仓库外，照实写。
PRESETS = {
    "media": {
        "label": "多媒体工具箱",
        "hint": "配音 / 音乐 / 图片超清 / 视频超分…工具箱加新页这边自动多一个工具",
        "name": "media",
        "spec": {
            "command": r"E:\AI\工具箱Pro\venv\Scripts\python.exe",
            "args": ["{shell}/mcp/media_server.py"],
            "cwd": r"E:\AI\工具箱Pro",
            "owner": "user",
            "enabled": True,
            "mode": "write",
            "timeout": 3600,
            # 工具箱装在不在，界面那盏灯直接说，不用等探测失败才知道
            "deps": [{"kind": "app", "label": "工具箱Pro",
                      "path": r"E:\AI\工具箱Pro"}],
            "desc": "多媒体工具箱：配音、音乐、图片超清、视频超分压缩抠像、批量，共 10 个工具",
        },
    },
    "browser": {
        "label": "浏览器",
        "hint": "开网页 / 读正文 / 点按钮 / 填表单 / 截图 / 下载上传",
        "name": "browser",
        "spec": {
            "command": "{py}",
            "args": ["{shell}/mcp/browser_server.py", "--port", "9222"],
            "owner": "shell",
            "enabled": True,
            "mode": "read",
            "timeout": 150,
            # 读页面不用批，动手的（点/填/下载/上传）单独提到标准，跑 JS 给执行
            "tool_modes": {"click": "write", "fill": "write", "back": "write",
                           "js": "exec", "note_site": "write",
                           "switch_tab": "write", "close_tab": "write",
                           "download": "write", "upload": "write"},
            "desc": "浏览器自动化（本机 Edge，独立 profile）",
        },
    },
    "freedl": {
        "label": "FreeDL 下载器",
        "hint": "搜模型 / 解析链接 / 下视频和模型 / 看进度 / 停续取消",
        "name": "freedl",
        # 它自己就是个本地 HTTP 服务，插头只是转发 —— 所以 FreeDL 不开也能接，
        # 真要用的时候插头会把它拉起来。插头是后装的（壳里不带 FreeDL），但它跑在壳的 venv 上。
        "spec": {
            "command": "{py}",
            "args": ["{shell}/mcp/freedl_server.py"],
            "owner": "user",
            "enabled": True,
            "mode": "read",                   # 默认只读：搜、解析、看队列随便看
            # 动手的三样单独提到标准；不抢显卡，但会改磁盘
            "tool_modes": {"add_download": "write", "job_action": "write",
                           "open_folder": "write"},
            "timeout": 900,                   # add_download 带 wait 时会一直等到下完
            # 插头本身永远连得上（它只转发），真正要看的是下载器进程在不在。
            # 端口不写死：跟着 FreeDL 自己的 app/config.json 走，那边改端口这盏灯自己跟过去。
            "deps": [{"kind": "service", "label": "下载器",
                      "url": "http://127.0.0.1:{port}/api/ping",
                      "port_of": os.path.expanduser("~/FreeDL/app/config.json")}],
            "desc": "FreeDL 下载器：搜模型、解析链接、下载、看进度、停续取消、查历史，共 8 个工具",
        },
    },
    "disk": {
        "label": "磁盘清理",
        "hint": "扫一遍看哪儿胖 / 按编号清到回收站 / 打开报告",
        "name": "disk",
        # 扫描只读不动写；clean 才动盘，而且只认上次扫出来的编号
        "spec": {
            "command": "{py}",
            "args": ["{shell}/mcp/disk_server.py"],
            "owner": "shell",
            "enabled": True,
            "mode": "read",
            "tool_modes": {"clean": "write", "open_folder": "write"},
            "timeout": 300,                   # deep 模式要扫各盘一级目录，给宽点
            "desc": "磁盘清理：扫一遍出清单（4 档判定）、按编号清到回收站、打开报告目录，共 3 个工具",
        },
    },
}


class ProbeWorker(QThread):
    """连一次 server 问工具清单。连不上不算错，界面照用。

    顺手看一眼依赖（`deps`）：有些插头只是转发层，插头进程永远连得上，
    但背后真干活的服务、或者它的解释器那套工具箱，可能早就不在了——
    这一行小字就是给那种情况看的。
    """
    done = Signal(str, list, str, list)      # 名字、工具、错误、依赖灯

    def __init__(self, name: str, spec: dict, parent=None):
        super().__init__(parent)
        self.name = name
        self.spec = spec

    def run(self) -> None:
        tools, err = mcpcfg.discover(self.name, self.spec, config.DATA_DIR / "logs")
        deps = mcpcfg.probe_deps(self.spec)
        self.done.emit(self.name, tools, err, deps)


class _KernelWorker(QThread):
    """内核检测/升级放到后台：查 GitHub 镜像可能要好几秒，不能卡界面。"""
    done = Signal(dict)

    def __init__(self, mode: str, parent=None):
        super().__init__(parent)
        self.mode = mode

    def run(self) -> None:
        if self.mode == "upgrade":
            ok, why = dlengine.upgrade()
            # 刚替换完的文件可能还被旧进程句柄占着，读不到就先用查到的版本号顶上
            cur = dlengine.local_version() or dlengine.latest_version(force=True)
            self.done.emit({"mode": "upgrade", "ok": ok, "why": why, "cur": cur})
            return
        res = dlengine.check(force_net=True)
        res["mode"] = "check"
        self.done.emit(res)


class McpDialog(QDialog):
    """插件管理面板。

    `scope` 决定这一份面板管哪一摊，数据层都是同一份 cfg，只是显示不同：
      - "all"     设置里那一页（MCP）：三堆都列——内置能力 / 我装的 / 示例
      - "third"   只列「我装的」和「示例」（老的分页用法，还留着给独立弹窗）
      - "builtin" 只列随壳发行的那几台，只能停用/调权限，不能卸

    三种 scope 共用同一份清单逻辑，区别只是「列哪几堆」+ 顶行那句话。
    2027-01-02 之前是两页（第三方插件应用 / 内置能力），分成两页的理由是
    怕用户把 browser 这类核心能力当成可选增强、以为卸了就清净——现在靠
    **分组标题 + 只读字段 + 按钮变「停用这台」** 三处一起说清这件事，
    一个入口比两个入口更不容易改错地方。
    """

    def __init__(self, cfg: dict, parent=None, embed: bool = False, on_switch=None,
                 scope: str = "all"):
        super().__init__(parent)
        self.embed = embed
        self.scope = scope if scope in ("all", "third", "builtin") else "all"
        self.setWindowTitle({"builtin": "内置能力",
                             "third": "MCP · 第三方"}.get(self.scope, "MCP"))
        if embed:
            # 塞进设置页签里用：它不是窗口，别自带标题栏和边距
            self.setWindowFlags(Qt.Widget)
            self.setContentsMargins(0, 0, 0, 0)
        else:
            # 两张卡上下摞：上半截滚、下半截权限表要占地方，所以最小高度比老版高
            self.setMinimumSize(880, 620)
            self.resize(960, 780)
        self.cfg = cfg                        # 直接改调用方这份（上层会 save + 重连）
        self.servers = mcpcfg.servers_of(self.cfg)
        self.mcp_changed = False
        self._before = repr(sorted((n, mcpcfg.clean(s)) for n, s in self.servers.items()))
        self._cur = ""                        # 正在编辑哪台
        self._probe = None
        self._kernel_worker = None
        self._kernel_state = {}
        self._dirty_guard = False

        root = QVBoxLayout(self)
        # 页边跟设置里另外三页对齐（模型 12 / 工具 12 / 存储 12）：原来 9（不进设置时
        # 还是 0），切到这页时整片内容会往左上缩一截，像换了个程序。
        root.setContentsMargins(12, 12, 12, 12)
        root.setSpacing(12)
        self._on_switch = on_switch
        self._engine = None

        # --- 顶行：这一页管什么 + 引擎入口 ---
        # 启动器原来摆在这一页最上面（第八十四刀挂上来的）；S7o-5 搬去「引擎中心」了。
        # 理由是两件事不是一摊：插件是「Agent 多一双手」，启动器是「把外面的服务叫起来」。
        # 挤在一页时，上半截是进程开关、下半截是工具权限，两头都不像完整的一页。
        head = QHBoxLayout()
        head.setSpacing(8)
        if self.scope == "builtin":
            tip_text = ("内置能力 = 随壳发行的那几台工具进程（跑壳自带 venv，跟着仓库走）。"
                        "不能卸：不要了可以「停用」，它的工具立刻不再交给 Agent；"
                        "命令/参数锁着，改坏了点「重置为出厂」。")
        elif self.scope == "third":
            tip_text = ("MCP · 第三方 = 你自己接的外挂进程，一台 = 一组工具。"
                        "装上一个，Agent 就多一双手。改完点保存写回 config.json；"
                        "真改动了会自动重连，没改就不重连。")
        else:
            tip_text = ("MCP = Agent 的工具插头，一台外挂进程 = 一组工具。"
                        "「内置能力」随壳发行（跑壳自带 venv，能停用、不能卸，命令锁着，改坏点「重置为出厂」）；"
                        "「我装的」和「示例」随你增删改。改完点保存写回 config.json，真改动了才会重连。")
        tip = QLabel(tip_text)
        tip.setObjectName("muted")
        tip.setWordWrap(True)
        head.addWidget(tip, 1)
        self.engine_btn = kit.button("引擎与启动器", "ghost", self)
        self.engine_btn.setToolTip("本机模型 / 外部服务怎么叫起来的地方（原来看在这一页最上面）")
        self.engine_btn.clicked.connect(self.open_engine)
        self.engine_btn.setVisible(self.scope != "builtin")
        head.addWidget(self.engine_btn, 0, Qt.AlignTop)
        root.addLayout(head)

        body = QHBoxLayout()
        body.setSpacing(12)
        root.addLayout(body, 1)

        # --- 左：清单 ---
        left = QVBoxLayout()
        left.setSpacing(8)
        # 左栏标题跟着 scope 走：合并页（all）里三堆都摆着，写「已装的」会漏掉壳自带那几台
        left_title = QLabel({"builtin": "内置的", "third": "已装的"}.get(self.scope, "全部"))
        left_title.setObjectName("sideTitle")
        left.addWidget(left_title)
        self.list = QListWidget()
        self.list.setObjectName("mcpList")
        self.list.setMinimumWidth(210)
        self.list.currentItemChanged.connect(self._on_pick)
        left.addWidget(self.list, 1)
        brow = QHBoxLayout()
        brow.setSpacing(8)
        self.add_btn = None
        if self.scope != "builtin":
            # 内置能力不给「添加」：它们跟着仓库发行，在这儿加一台就成了「这台机器的私有配置」
            add = kit.button("＋ 添加 MCP", "ghost")
            add.setToolTip("从常备的开始，或者装一个空的自己填")
            # 带菜单的按钮点了只会弹菜单（clicked 不触发），所以空白那项也放进菜单里
            add.setMenu(self._add_menu(add))
            self.add_btn = add
            brow.addWidget(add, 1)
        rm = kit.button("－ 卸载", "ghost")
        rm.setToolTip("卸载后它的工具立刻从工具列表里消失")
        rm.clicked.connect(self._del)
        self.rm = rm                             # 内置那台这按钮是「停用/启用」，文字跟着选中变
        brow.addWidget(rm, 1)
        left.addLayout(brow)
        left_w = QWidget()
        left_w.setObjectName("kitPlain")
        left_w.setLayout(left)
        self.left_w = left_w
        body.addWidget(left_w)

        # --- 右：两张卡（这台怎么跑 / 工具权限），右边整列装不下时只滚上半截 ---
        self.right_host = QWidget()
        self.right_host.setObjectName("kitPlain")
        rv = QVBoxLayout(self.right_host)
        rv.setContentsMargins(0, 0, 0, 0)
        rv.setSpacing(12)

        self.name = QLineEdit()
        self.name.setPlaceholderText("如 media（它的工具会叫 mcp__media__*）")
        self.cmd = QLineEdit()
        self.cmd.setPlaceholderText("启动 server 的程序，如 ...\\python.exe 或 {py}")
        cmd_btn = kit.button("浏览", "quiet")
        cmd_btn.clicked.connect(lambda: self._pick_file(self.cmd))
        self.cmd_btn = cmd_btn
        cmdrow = QHBoxLayout()
        cmdrow.setContentsMargins(0, 0, 0, 0)
        cmdrow.setSpacing(8)
        cmdrow.addWidget(self.cmd, 1)
        cmdrow.addWidget(cmd_btn)
        cmdwrap = QWidget()
        cmdwrap.setObjectName("kitPlain")
        cmdwrap.setLayout(cmdrow)

        self.args = QPlainTextEdit()
        self.args.setPlaceholderText("一行一个参数，如\n{shell}/mcp/browser_server.py\n--port\n9222")
        self.args.setFixedHeight(78)          # 脚本 + 两三个开关（browser 预设就是三行），再多是空着占地方

        self.cwd = QLineEdit()
        self.cwd.setPlaceholderText("可选：server 的工作目录")
        cwd_btn = kit.button("浏览", "quiet")
        cwd_btn.clicked.connect(lambda: self._pick_dir(self.cwd))
        self.cwd_btn = cwd_btn
        cwdrow = QHBoxLayout()
        cwdrow.setContentsMargins(0, 0, 0, 0)
        cwdrow.setSpacing(8)
        cwdrow.addWidget(self.cwd, 1)
        cwdrow.addWidget(cwd_btn)
        cwdwrap = QWidget()
        cwdwrap.setObjectName("kitPlain")
        cwdwrap.setLayout(cwdrow)

        self.mode = QComboBox()
        for m in mcpcfg.MODES:
            self.mode.addItem(mcpcfg.MODE_LABELS[m], m)
        self.mode.setToolTip("这台 server 的工具默认给哪一档。个别工具在下面的表里单独调")
        self.timeout = QSpinBox()
        self.timeout.setRange(1, 3600)
        self.timeout.setValue(120)            # 空表单时别显示「1 秒」，那是下限不是默认
        self.timeout.setSuffix(" 秒")
        self.enabled = QCheckBox("启用（不勾就整台不加载）")
        self.desc = QLineEdit()
        self.desc.setPlaceholderText("一句话说明它是干什么的，会显示在工具列表里")

        self.run_card = kit.Card(
            "这台怎么跑",
            "名字就是工具前缀：它的工具会叫 mcp__<名字>__工具名——改名等于换一套工具。")
        self.run_card.add_row("名字", self.name)
        self.run_card.add_row("命令", cmdwrap)
        self.run_card.add_row("参数", self.args)
        self.run_card.add_row("工作目录", cwdwrap)
        self.run_card.add_row("默认权限", self.mode)
        self.run_card.add_row("超时", self.timeout)
        self.run_card.add_row("说明", self.desc)
        enable_band = kit.Band()
        enable_band.add(self.enabled)
        enable_band.stretch()
        self.run_card.add_row("", enable_band)

        # 谁提供的、能不能改：壳自带那台的命令/参数/工作目录是随壳发行的事实
        # （跟着仓库走），不给改；真想改就是自己装一台。
        self.owner_hint = QLabel("")
        self.owner_hint.setObjectName("muted")
        self.owner_hint.setWordWrap(True)
        self.factory_btn = kit.button("重置为出厂", "quiet")
        self.factory_btn.setToolTip("把命令/参数/工作目录恢复成随壳发行的样子（不动你的权限、超时、说明）")
        self.factory_btn.clicked.connect(self._reset_factory)
        owner_band = kit.Band()
        owner_band.add(self.factory_btn)
        owner_band.add(self.owner_hint, 1)
        self.run_card.add(owner_band)

        self.run_holder = QWidget()
        self.run_holder.setObjectName("mcpScrollBody")
        rh = QVBoxLayout(self.run_holder)
        rh.setContentsMargins(0, 0, 4, 0)      # 右边留一条：滚动条别压在卡片边上
        rh.addWidget(self.run_card)
        rh.addStretch(1)
        self.run_scroll = QScrollArea()
        self.run_scroll.setObjectName("mcpScroll")
        self.run_scroll.setWidgetResizable(True)
        self.run_scroll.setFrameShape(QFrame.NoFrame)
        self.run_scroll.setWidget(self.run_holder)
        self.run_scroll.setMinimumHeight(240)
        rv.addWidget(self.run_scroll, 1)

        self.table = QTableWidget(0, 3)
        self.table.setHorizontalHeaderLabels(["工具", "权限", "说明"])
        self.table.verticalHeader().setVisible(False)
        self.table.verticalHeader().setDefaultSectionSize(26)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.setShowGrid(False)
        h = self.table.horizontalHeader()
        h.setSectionResizeMode(0, QHeaderView.Interactive)
        h.setSectionResizeMode(1, QHeaderView.Interactive)
        h.setSectionResizeMode(2, QHeaderView.Stretch)
        self.table.setColumnWidth(0, 150)
        # 权限列：按钮铺满格子，给到刚好放下「标准」就行，别占说明的地
        self.table.setColumnWidth(1, 92)
        h.setMinimumSectionSize(60)
        self.tool_card = kit.Card(
            "工具权限",
            "和默认档一样的不单独记。点格子换档：只读 → 标准 → 执行；改完保存才生效。")
        self.tool_card.body.addWidget(self.table, 1)

        self.probe_btn = kit.button("探测工具", "ghost")
        self.probe_btn.setToolTip("真的启动一次，问它提供哪些工具——权限表按真实清单填")
        self.probe_btn.clicked.connect(self._start_probe)
        self.probe_hint = QLabel("")
        self.probe_hint.setObjectName("muted")
        self.probe_hint.setWordWrap(True)
        self.deps_hint = QLabel("")
        self.deps_hint.setObjectName("muted")
        self.deps_hint.setToolTip("这台插件靠什么活着：装了哪个 app（看路径在不在）、背后哪个服务（看端口通不通）")
        prow = kit.Band()
        prow.add(self.probe_btn)
        prow.add(self.probe_hint, 1)
        prow.add(self.deps_hint)
        self.tool_card.add(prow)

        # 内核这一行只有内置下载器有：它的能力靠 engines/freedl/tools/yt-dlp.exe 撑。
        # 这正是「插头分层」里 engine 那层的头一个真实住户，所以放在插头详情里，
        # 而不是另起一个引擎页——现在只有一个引擎，多一个页面只是多一个空壳。
        self.kernel_box = QWidget()
        self.kernel_box.setObjectName("kitPlain")
        krow = QHBoxLayout(self.kernel_box)
        krow.setContentsMargins(0, 0, 0, 0)
        krow.setSpacing(8)
        self.kernel_hint = QLabel("")
        self.kernel_hint.setObjectName("muted")
        self.kernel_hint.setWordWrap(True)
        self.kernel_btn = kit.button("检测升级", "quiet")
        self.kernel_btn.setToolTip("查本机内核版本和最新版；有新版按钮才变「升级内核」。"
                                   "升级会打断正在跑的下载任务")
        self.kernel_btn.clicked.connect(self._kernel_click)
        klab = QLabel("内核")
        klab.setObjectName("sideTitle")
        krow.addWidget(klab)
        krow.addWidget(self.kernel_hint, 1)
        krow.addWidget(self.kernel_btn)
        self.kernel_box.setVisible(False)
        self.tool_card.add(self.kernel_box)

        rv.addWidget(self.tool_card)
        body.addWidget(self.right_host, 1)

        # --- 空态：一台都没有时别摆一张空表单 ---
        # 空表单最坑：看着像「这台插件什么都没填」，用户会去填一台不存在的。
        self.empty_host = QWidget()
        self.empty_host.setObjectName("kitPlain")
        ev = QVBoxLayout(self.empty_host)
        ev.setContentsMargins(0, 0, 0, 0)
        ev.setSpacing(12)
        # 空态里那颗「＋ 添加插件」直接放进虚线框：它跟「还没装任何插件」是一句话的
        # 两半。挂在框外面过（S7o-5 的第一版），结果按钮飘在虚线下方 57px 的空白里，
        # 看着像另一个功能——Band 的纵向策略会被拉伸，按钮自己居中在那一格里。
        if self.scope != "builtin":
            # 合并页也用它：空清单时这是唯一的动作，别只留给「第三方」那一摊
            self.empty_add = kit.button("＋ 添加 MCP", "primary")
            self.empty_add.clicked.connect(lambda: self._pop_add_menu(self.empty_add))
        else:
            self.empty_add = None
        if self.scope == "builtin":
            self.empty = kit.EmptyState("内置能力一台都没加载",
                                        "它们随壳发行。去 config.json 的 mcp.servers 看一眼，"
                                        "或者在主窗口底栏看是不是被整体停用了。", glyph="⚙")
        else:
            self.empty = kit.EmptyState(
                "还没接任何 MCP",
                "接一台外挂进程，Agent 就多一双手：工具箱、浏览器、"
                "任何 stdio server 都算。接完探测一次，才知道它有哪些工具、各要什么权限。",
                glyph="⚙", action=self.empty_add)
        ev.addStretch(1)
        ev.addWidget(self.empty)
        ev.addStretch(1)
        self.empty_host.setVisible(False)
        body.addWidget(self.empty_host, 1)

        if not embed:
            bb = QDialogButtonBox(QDialogButtonBox.Save | QDialogButtonBox.Cancel)
            save_btn = bb.button(QDialogButtonBox.Save)
            save_btn.setText("保存")
            save_btn.setProperty("kitVariant", "primary")
            cancel_btn = bb.button(QDialogButtonBox.Cancel)
            cancel_btn.setText("取消")
            cancel_btn.setProperty("kitVariant", "ghost")
            bb.accepted.connect(self._save)
            bb.rejected.connect(self.reject)
            root.addWidget(bb)

        self._refresh_list()

    # ---------- 引擎入口 / 空态 ----------

    def _add_menu(self, parent) -> QMenu:
        """「添加插件」那份菜单。左栏那颗和空态那颗共用一份构造，别各写一遍。"""
        menu = QMenu(parent)
        for key, pre in PRESETS.items():
            act = menu.addAction(f"{pre['label']}　·　{pre['hint']}")
            act.triggered.connect(lambda _=False, k=key: self._add_preset(k))
        menu.addSeparator()
        menu.addAction("空白 MCP（自己填命令）").triggered.connect(self._add)
        return menu

    def _pop_add_menu(self, anchor) -> None:
        menu = self._add_menu(anchor)
        menu.exec(anchor.mapToGlobal(anchor.rect().bottomLeft()))

    def open_engine(self) -> None:
        """开「引擎与启动器」。不模态：起完引擎还得回来点探测。

        S7o-5 把启动器从这一页搬出去以后，它在这儿只是「开一页」的入口；
        探活线程归那扇窗自己管，关它的时候它会 shutdown。
        """
        if self._engine is not None and self._engine.isVisible():
            self._engine.raise_()
            self._engine.activateWindow()
            return
        from ui.dialogs.engine_center import EngineCenter
        self._engine = EngineCenter(self.cfg, self, on_switch=self._on_switch)
        self._engine.show()

    def _sync_empty(self) -> None:
        """一台都没有时收成提示卡：空表单看着像「这台插件什么都没填」。

        左栏也一起收掉——清单空着还占着三分之一屏，是一块没人看的黑框；
        空态里那颗「添加插件」就是这时候唯一的动作。
        """
        has = bool(self.names())
        self.left_w.setVisible(has)
        self.right_host.setVisible(has)
        self.empty_host.setVisible(not has)

    # ---------- 清单 ----------

    def _owner(self, name: str) -> str:
        """谁提供的。配置里没写的按形状现判一次（迁移会补上，这里兜底）。"""
        spec = self.servers.get(name) or {}
        o = str(spec.get("owner") or "").strip()
        if o in mcpcfg.OWNERS:
            return o
        return "shell" if mcpcfg.looks_builtin(name, spec) else "user"

    def _groups(self) -> list:
        """分堆：内置能力 / 我装的 / 示例，再按 `scope` 挑出这一份要显示的那几堆。

        分组不是装饰：内置那堆跟着仓库走、只能停用不能拔，跟「我装的」混在一起
        看，用户会以为把 browser 卸了世界就清净了——其实下次开机它还在（出厂表里写着）；
        而「第三方插件应用」这个名字下摆着壳自带，语义就串了，两摊各归各的页。
        """
        shell, user, sample = [], [], []
        for name in sorted(self.servers):
            spec = self.servers[name] or {}
            if spec.get("sample"):
                sample.append(name)
            elif self._owner(name) == "shell":
                shell.append(name)
            else:
                user.append(name)
        out = []
        groups = (("内置能力", shell), ("我装的", user), ("示例", sample))
        for title, names in groups:
            if not names:
                continue
            if title == "内置能力" and self.scope == "third":
                continue
            if title != "内置能力" and self.scope == "builtin":
                continue
            out.append((title, names))
        return out

    def names(self) -> list:
        """清单里真有的插头名（分组标题不算）。外面要数台数走这条，别去数行。"""
        out = []
        for r in range(self.list.count()):
            n = self.list.item(r).data(ROLE)
            if n:
                out.append(n)
        return out

    def _row_of(self, name: str) -> int:
        for r in range(self.list.count()):
            if self.list.item(r).data(ROLE) == name:
                return r
        return -1

    def _item(self, name: str) -> QListWidgetItem:
        return self.list.item(self._row_of(name))

    def _refresh_list(self, select: str = "") -> None:
        self.list.blockSignals(True)
        self.list.clear()
        for title, names in self._groups():
            head = QListWidgetItem(f"{title}　{len(names)} 台")
            head.setFlags(Qt.NoItemFlags)        # 选不中：它不是一台插头
            head.setForeground(Qt.gray)
            self.list.addItem(head)
            for name in names:
                spec = self.servers.get(name) or {}
                self.list.addItem(self._row_item(name, spec))
        self.list.blockSignals(False)
        # 选中必须在信号恢复之后：setCurrentRow 要触发 _on_pick 才会载入右边详情。
        # 没指定就选第一台——打开页面右边空着，等于让人先自己点一下。
        if select:
            r = self._row_of(select)
            if r >= 0:
                self.list.setCurrentRow(r)
        elif self.list.count() and self.list.currentRow() < 0:
            self._pick_first()
        self._sync_empty()

    def _pick_first(self) -> None:
        for r in range(self.list.count()):
            if self.list.item(r).data(ROLE):
                self.list.setCurrentRow(r)
                return

    def _row_item(self, name: str, spec: dict) -> QListWidgetItem:
        # 开头那个点是「插着没插着」：实心 = 启用，空心 = 停用
        dot = "○" if spec.get("enabled", True) is False else "●"
        sub = mcpcfg.summary(spec)
        if str(spec.get("command") or "").strip() == "{py}":
            # 占位符本身对人没意义：{py} 就是「壳自己带的那个解释器」
            sub = sub.replace("{py}", "壳 python", 1)
        it = QListWidgetItem(f"{dot} {name}\n{sub}")
        it.setData(ROLE, name)
        # 悬停能看见它跑在哪儿：内置环境 / 某个 venv 的环境 / 外部解释器
        who = "示例" if spec.get("sample") else mcpcfg.OWNER_LABELS.get(self._owner(name), "")
        it.setToolTip(f"{who} · 跑在 {mcpcfg.host_of(spec)}")
        if spec.get("sample"):
            # 示例垫底淡着：能删，但不该抢眼。颜色在 QSS 里会被 ::item 的 color 盖掉，
            # 所以再斜一下——斜体 QSS 不管，一定看得出来
            it.setForeground(Qt.gray)
            f = it.font()
            f.setItalic(True)
            it.setFont(f)
        return it

    def _sync_item(self, name: str) -> None:
        """改完一台，左边那行的小字（命令 / 权限）跟着变。"""
        r = self._row_of(name)
        if r < 0:
            return
        # 只换文字、不换对象：换对象会把选中和滚动位置一起丢
        fresh = self._row_item(name, self.servers.get(name) or {})
        it = self.list.item(r)
        it.setText(fresh.text())
        it.setToolTip(fresh.toolTip())

    def _on_pick(self, cur, _prev) -> None:
        if cur is None:
            return
        name = cur.data(ROLE)
        if not name:
            return                                # 分组标题
        if name == self._cur:
            return
        self._stash()                          # 先把上一台的改动收进内存
        self._load(name)

    def _load(self, name: str) -> None:
        spec = self.servers.get(name) or mcpcfg.default()
        self._cur = name
        self._dirty_guard = True
        shell = self._owner(name) == "shell"
        self.name.setText(name)
        self.cmd.setText(str(spec.get("command") or ""))
        self.args.setPlainText("\n".join(str(a) for a in (spec.get("args") or [])))
        self.cwd.setText(str(spec.get("cwd") or ""))
        self.desc.setText(str(spec.get("desc") or ""))
        for box in (self.name, self.cmd, self.cwd, self.desc):
            # 长文本 QLineEdit 会滚到末尾，一打开就只看见后半截，回行首
            box.setCursorPosition(0)
        # 壳自带那台的路径类字段锁死：改了就成「这台机器»的配置，仓库换个位置就废。
        # 名字也是——工具前缀 mcp__<name>__* 是外面的调用方认着的，改名等于换一套工具。
        for w in (self.name, self.cmd, self.args, self.cwd):
            w.setReadOnly(shell)
        # 锁着的字段旁边留一个能点的「浏览」等于骗人点：直接收起来
        self.cmd_btn.setEnabled(not shell)
        self.cmd_btn.setVisible(not shell)
        self.cwd_btn.setEnabled(not shell)
        self.cwd_btn.setVisible(not shell)
        self.factory_btn.setVisible(shell)
        self.owner_hint.setText(self._owner_text(name, shell))
        self.enabled.setChecked(spec.get("enabled", True) is not False)
        i = self.mode.findData(spec.get("mode") or "read")
        self.mode.setCurrentIndex(max(0, i))
        try:
            self.timeout.setValue(int(float(spec.get("timeout") or 120)))
        except (TypeError, ValueError):
            self.timeout.setValue(120)
        self._fill_table(mcpcfg.tool_modes_table(spec, None))
        self.probe_hint.setText("（还没探测；探测一次才知道它有哪些工具）")
        self._set_deps([])                     # 上一台的灯别留在这一台上：探活要等探测
        self._label_rm()
        self._kernel_reset(name)
        self._dirty_guard = False

    # ---------- 内核（内置下载器的 yt-dlp.exe） ----------

    def _kernel_reset(self, name: str) -> None:
        """换到别的插头时把内核那一行收起来；回到下载器才重新亮。"""
        self._kernel_state = {}
        show = name == "freedl"
        self.kernel_box.setVisible(show)
        if not show:
            return
        self.kernel_hint.setText(dlengine.summary())
        self.kernel_btn.setText("检测升级")
        self._kernel_btn_skin("tiny")
        self.kernel_btn.setEnabled(True)

    def _kernel_btn_skin(self, name: str) -> None:
        """这颗按钮两套皮：寻常是灰色小按钮，查出新版就换成主色——
        一眼看得出「这里有事要做」，不是又一颗可以随便点的按钮。"""
        if self.kernel_btn.objectName() == name:
            return
        self.kernel_btn.setObjectName(name)
        self.kernel_btn.style().unpolish(self.kernel_btn)
        self.kernel_btn.style().polish(self.kernel_btn)

    def _kernel_click(self) -> None:
        """第一下只检测；查出新版后按钮才变成「升级内核」，再点才真下载替换。"""
        if self._kernel_worker is not None and self._kernel_worker.isRunning():
            return
        mode = "upgrade" if self._kernel_state.get("mode") == "upgrade" else "check"
        self._kernel_state = {"mode": mode,
                              "install": bool(self._kernel_state.get("install"))}
        self.kernel_btn.setEnabled(False)
        self.kernel_btn.setText("检测中…" if mode == "check" else
                                "安装中…" if self._kernel_state["install"] else "升级中…")
        self.kernel_hint.setText(self.kernel_hint.text() + "（正在连网查…）")
        w = _KernelWorker(mode, self)
        w.done.connect(self._kernel_done)
        w.start()
        self._kernel_worker = w

    def _kernel_done(self, res: dict) -> None:
        self.kernel_btn.setEnabled(True)
        mode = res.get("mode") or "check"
        if mode == "upgrade":
            if res.get("ok"):
                cur = res.get("cur") or "新版"
                was_install = bool(self._kernel_state.get("install"))
                self._kernel_state = {}
                self.kernel_hint.setText(
                    f"内核已{'装好' if was_install else '升到'} {cur}；"
                    "关掉设置时会自动重连，新内核才用得上")
                self.kernel_btn.setText("再检测")
                self._kernel_btn_skin("tiny")
                self.mcp_changed = True
            else:
                self._kernel_state = {}
                self.kernel_hint.setText(res.get("why") or "升级失败")
                self.kernel_btn.setText("再试一次")
                self._kernel_btn_skin("tiny")
            return
        cur = res.get("cur") or ""
        new = res.get("new") or ""
        if res.get("can_upgrade"):
            self._kernel_state = {"mode": "upgrade",
                                  "install": bool(res.get("install"))}
            if res.get("install"):
                self.kernel_hint.setText(f"本机还没有内核 · 可装 {new}")
                self.kernel_btn.setText("安装内核")
            else:
                self.kernel_hint.setText(f"当前 {cur} · 可升到 {new}")
                self.kernel_btn.setText("升级内核")
            self._kernel_btn_skin("primary")
        else:
            self._kernel_state = {}
            why = res.get("why") or ""
            self.kernel_hint.setText(f"当前 {cur}" + (f" · {why}" if why else ""))
            self.kernel_btn.setText("再检测")
            self._kernel_btn_skin("tiny")

    def _owner_text(self, name: str, shell: bool) -> str:
        if not shell:
            return "我装的：命令、参数随你改；不要了就卸掉"
        return ("内置能力：跟着仓库走，命令/参数/名字都锁着（重置为出厂可恢复）；"
                "不想要就停用，别卸——它在你机器上重新开机也还在")

    def _label_rm(self) -> None:
        """右下那个按钮对壳自带是开关，对我装的是拔掉。"""
        name = self._cur
        if name and self._owner(name) == "shell":
            on = (self.servers.get(name) or {}).get("enabled", True) is not False
            self.rm.setText("停用这台" if on else "启用这台")
            self.rm.setToolTip("停用后它的工具立刻从工具列表里消失；配置留着，随时点回来")
        else:
            self.rm.setText("－ 卸载")
            self.rm.setToolTip("卸载后它的工具立刻从工具列表里消失")

    def _edit_spec(self) -> dict:
        """按界面当前内容拼出 spec（不写盘、不改 servers）。"""
        spec = dict(self.servers.get(self._cur) or {})
        if self._owner(self._cur) == "shell":
            # 壳自带的命令/参数/工作目录是随壳发行的事实：界面上是只读的，
            # 但真正保命的是这一句——写回时原样留着占位符，绝不把 {shell} 落成 D:\Halm
            spec["command"] = str(spec.get("command") or "")
            spec["args"] = list(spec.get("args") or [])
        else:
            spec["command"] = self.cmd.text().strip()
            spec["args"] = [ln.strip() for ln in self.args.toPlainText().splitlines()
                            if ln.strip()]
            spec["cwd"] = self.cwd.text().strip()
        spec["desc"] = self.desc.text().strip()
        spec["enabled"] = self.enabled.isChecked()
        spec["mode"] = self.mode.currentData()
        spec["timeout"] = self.timeout.value()
        rows = []
        for r in range(self.table.rowCount()):
            w = self.table.item(r, 0)
            c = self.table.cellWidget(r, 1)
            if w is None or c is None:
                continue
            rows.append((w.text(), c.property("mode") or "read", ""))
        mcpcfg.apply_tool_modes(spec, rows)
        return spec

    def _stash(self) -> None:
        """把界面上的改动收进内存字典（不校验，切走也能保住）。"""
        if not self._cur or self._cur not in self.servers:
            return
        self.servers[self._cur] = self._edit_spec()
        self._sync_item(self._cur)

    # ---------- 权限表 ----------

    def _fill_table(self, rows) -> None:
        self.table.setRowCount(0)
        for name, mode, note in rows:
            r = self.table.rowCount()
            self.table.insertRow(r)
            self.table.setItem(r, 0, QTableWidgetItem(name))
            self.table.setCellWidget(r, 1, self._mode_button(mode))
            item = QTableWidgetItem(note or "")
            item.setToolTip(note or "")
            self.table.setItem(r, 2, item)
        if not rows:
            self.table.insertRow(0)
            it = QTableWidgetItem("（这台还没配工具级权限——点上面的「探测工具」按真实清单填）")
            it.setForeground(Qt.gray)
            self.table.setItem(0, 0, it)
            self.table.setSpan(0, 0, 1, 3)

    def _mode_button(self, mode: str) -> QPushButton:
        """一格权限：点一下在 只读 → 标准 → 执行 之间循环。
        表格里塞 QComboBox 会在窄列里把「标准」折成两行，按钮没这毛病。"""
        mode = mode if mode in mcpcfg.MODES else "read"
        btn = QPushButton(mcpcfg.MODE_LABELS[mode])
        btn.setObjectName("modeBtn")
        btn.setProperty("mode", mode)
        btn.setCursor(Qt.PointingHandCursor)
        btn.setToolTip("点一下换一档：只读 → 标准 → 执行 → 只读")
        btn.clicked.connect(lambda _=False, b=btn: self._cycle_mode(b))
        return btn

    @staticmethod
    def _cycle_mode(btn: QPushButton) -> None:
        cur = btn.property("mode") or "read"
        nxt = mcpcfg.MODES[(mcpcfg.MODES.index(cur) + 1) % len(mcpcfg.MODES)] \
            if cur in mcpcfg.MODES else "read"
        btn.setProperty("mode", nxt)
        btn.setText(mcpcfg.MODE_LABELS[nxt])
        btn.style().unpolish(btn)             # 让按档位写的样式重新生效
        btn.style().polish(btn)

    # ---------- 探测 ----------

    def _start_probe(self) -> None:
        if self._probe and self._probe.isRunning():
            return
        spec = self._edit_spec()
        name = self.name.text().strip() or self._cur or "probe"
        err = mcpcfg.validate(name, spec)
        if err:
            QMessageBox.warning(self, "还差点东西", err)
            return
        self._stash()
        self.probe_btn.setEnabled(False)
        self.probe_hint.setText("正在启动…")
        self._probe = ProbeWorker(name, spec, self)
        self._probe.done.connect(self._on_probe)
        self._probe.start()

    def _on_probe(self, name: str, tools: list, err: str, deps=()) -> None:
        # 探测是后台线程，回来时用户可能已经切到别的插头了——别把别人的表冲了。
        # 判据不能只看 _cur：改完名字还没保存时，界面上的名字和 _cur 本来就不一样，
        # 那台正是用户在看的那台，结果得填进去。
        if name not in (self._cur, self.name.text().strip()):
            return
        self.probe_btn.setEnabled(True)
        self._set_deps(deps)
        if err:
            self.probe_hint.setText(f"连不上：{err[:120]}")
            return
        self.probe_hint.setText(f"连上了，{len(tools)} 个工具")
        spec = self.servers.get(self._cur) or {}
        keep = {n: m for n, m, *_ in mcpcfg.tool_modes_table(spec, None)}
        rows = mcpcfg.tool_modes_table(spec, tools)
        # 已配过的权限优先保留（探测不该把人的设置冲掉）
        rows = [(n, keep.get(n, m), note) for n, m, note in rows]
        self._fill_table(rows)

    def _set_deps(self, rows) -> None:
        """一台插头靠什么活着：`[(label, ok, 说明)]`。没配依赖的这台一直是空的。

        路径类的缺了、服务没起，都只在这里说清，不拦挂载：工具照旧进表，
        等真调用再报错，比让人对着一个「探测失败」猜原因强。
        """
        rows = list(rows or [])
        self.deps_hint.setText("")
        if not rows:
            self.deps_hint.setObjectName("muted")
            self._polish(self.deps_hint)
            return
        bits, allok = [], True
        for label, ok, text in rows:
            allok = allok and bool(ok)
            bits.append(f"{label} {'在线' if ok else (text or '不在')}")
        self.deps_hint.setText("● " + " · ".join(bits))
        self.deps_hint.setObjectName("healthOn" if allok else "healthOff")
        self._polish(self.deps_hint)

    @staticmethod
    def _polish(w) -> None:
        w.style().unpolish(w)                 # 按 objectName 写的样式要重新算一遍
        w.style().polish(w)

    # ---------- 增删保存 ----------

    def _reset_factory(self) -> None:
        """壳自带那台：把命令/参数恢复成随壳发行的样子（占位符写法）。

        只动出厂表里那几样（命令、参数、owner、sample），权限/超时/说明是用户的选择，不碰。
        """
        name = self._cur
        fac = mcpcfg.factory(name)
        if not name or not fac:
            return
        spec = dict(self.servers.get(name) or {})
        spec.update(fac)
        if "cwd" not in fac:
            spec.pop("cwd", None)             # 出厂没有工作目录：别留一条过期路径
        self.servers[name] = spec
        self.mcp_changed = True
        self._load(name)
        self._sync_item(name)
        self.probe_hint.setText("（已恢复出厂路径，探测一次确认能起来）")

    def _add(self) -> None:
        self._stash()
        name = mcpcfg.new_name(self.servers)
        self.servers[name] = mcpcfg.default()
        self.mcp_changed = True
        self._refresh_list(select=name)
        self._cur = ""
        self._load(name)
        self.name.setFocus()
        self.name.selectAll()

    def _add_preset(self, key: str) -> None:
        """插一个常备插头：命令/参数/超时/权限都填好，插上就顺手探一次。"""
        pre = PRESETS.get(key)
        if not pre:
            return
        self._stash()
        name = pre["name"]
        if name in self.servers:
            # 已经插着就别覆盖——用户可能在那儿调过权限
            self._refresh_list(select=name)
            QMessageBox.information(self, "已经插着了",
                                    f"「{name}」已经在清单里，直接编辑就行。")
            return
        spec = mcpcfg.default()
        spec.update(pre["spec"])
        self.servers[name] = spec
        self.mcp_changed = True
        self._cur = ""
        self._refresh_list(select=name)
        self._load(name)
        self._start_probe()                   # 真探一次，权限表按真实清单铺开

    def _del(self) -> None:
        it = self.list.currentItem()
        if it is None:
            return
        name = it.data(ROLE)
        if not name:
            return                                # 分组标题
        if self._owner(name) == "shell":
            # 壳自带只能停用：出厂表里写着它，删掉下次开机自己回来，
            # 那种「删了又回来」比不给删更让人困惑。
            self._stash()
            spec = dict(self.servers.get(name) or {})
            spec["enabled"] = spec.get("enabled", True) is False
            self.servers[name] = spec
            self.mcp_changed = True
            if self._cur == name:
                self._load(name)
            self._sync_item(name)
            self._label_rm()
            self.probe_hint.setText("（停用了：工具已经不在列表里，重新点「启用这台」就回来）"
                                    if spec["enabled"] is False else "（又启用了）")
            return
        ok = QMessageBox.question(self, "删掉这台？",
                                  f"「{name}」会从配置里移除，它的工具也不再出现。")
        if ok != QMessageBox.Yes:
            return
        self.servers.pop(name, None)
        self._cur = ""
        self.mcp_changed = True
        self._refresh_list()
        if self.names():
            self._pick_first()                # 触发 _on_pick，顺手载入下一台
        else:
            self.table.setRowCount(0)
            self.name.clear()
            self.cmd.clear()
            self.args.clear()
            self.cwd.clear()
            self.desc.clear()

    def flush(self) -> bool:
        """收摊：把界面上的改动校验完写回 cfg。没通过就弹窗并留在原地。

        独立对话框和设置页签共用这一条——设置页的「保存」会先调它，
        通不过就不许关窗，免得用户以为存上了其实写的是半截配置。
        """
        self._stash()
        # 引擎那扇窗的探活线程还在跑就被析构的话，Qt 会直接把进程带走
        self._engine_shutdown()
        # 改名要单独处理：键变了，还得防重名
        new = self.name.text().strip()
        if self._cur and self._owner(self._cur) == "shell":
            new = self._cur                    # 壳自带的名字锁着：工具前缀 mcp__<name>__* 是外面认着的
        if self._cur and new and new != self._cur:
            if new in self.servers:
                self.name.setFocus()
                self.name.selectAll()
                QMessageBox.warning(self, "名字撞了", f"已经有一个叫「{new}」的插件了")
                return False
            spec = self.servers.pop(self._cur)
            self.servers[new] = spec
            self._cur = new
            self.mcp_changed = True
        for name, spec in list(self.servers.items()):
            err = mcpcfg.validate(name, spec)
            if err:
                QMessageBox.warning(self, f"「{name}」还差点东西", err)
                self._refresh_list(select=name)
                self._load(name)
                return False
        self.cfg.setdefault("mcp", {})["servers"] = {
            n: mcpcfg.clean(s) for n, s in self.servers.items()}
        # 真改过才重连：只是打开看一眼、点保存，不该白拉一遍进程
        after = repr(sorted((n, s) for n, s in self.cfg["mcp"]["servers"].items()))
        self.mcp_changed = self.mcp_changed or after != self._before
        return True

    def _save(self) -> None:
        """独立对话框的「保存」：过了就关窗。"""
        if self.flush():
            self.accept()

    def closeEvent(self, e) -> None:          # noqa: N802
        """关窗（不管存没存）都先让探活线程收工。"""
        self._engine_shutdown()
        super().closeEvent(e)

    def _engine_shutdown(self) -> None:
        """把「引擎与启动器」那扇窗连它的探活线程一起收掉。没开过就没事。"""
        if self._engine is not None:
            self._engine.shutdown()
            self._engine.close()
            self._engine = None

    # ---------- 小工具 ----------

    def _pick_file(self, target: QLineEdit) -> None:
        p, _ = QFileDialog.getOpenFileName(self, "选一个程序", target.text() or "")
        if p:
            target.setText(p)

    def _pick_dir(self, target: QLineEdit) -> None:
        p = QFileDialog.getExistingDirectory(self, "选目录", target.text() or "")
        if p:
            target.setText(p)
