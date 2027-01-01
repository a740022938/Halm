"""设置对话框：服务商切换 / 新建 / 删除 + 各自参数 + 工作目录 + 危险开关。

服务商是数据驱动的——providers 里有几项，下拉就有几项；
新建走预设模板（地址、常用模型、认不认 thinking 都填好），不用手改配置文件。
"""
import copy
import json
import os
import urllib.request
from pathlib import Path

from PySide6.QtCore import Qt, QThread, QTimer, Signal
from PySide6.QtWidgets import (
    QApplication, QCheckBox, QComboBox, QDialog, QDialogButtonBox,
    QDoubleSpinBox, QFileDialog, QFrame, QHBoxLayout, QLabel, QLineEdit,
    QMessageBox, QPlainTextEdit, QProgressDialog, QPushButton, QScrollArea,
    QSpinBox, QTabWidget, QVBoxLayout, QWidget,
)

from core import discover, tokens
from core.infra import config
from core.client import LLMClient
from ui.dialogs.mcp_manage import McpDialog
from ui.dialogs.new_provider import NewProviderDialog
from ui.views.storage import StoragePanel
from ui.dialogs.browser_page import BrowserPanel
from ui.dialogs.update_page import UpdatePanel
from ui.views.tool_settings import ToolSettingsPanel
from ui.widgets import kit


def _is_download_dir(p) -> bool:
    """data\\downloads 是内部例外目录（浏览器下完东西得读得到），
    不该摆进界面让用户以为是自己加的。"""
    try:
        return Path(str(p)).resolve() == (config.DATA_DIR / "downloads").resolve()
    except (OSError, ValueError):
        return False


# 正在跑的探针。QThread 还活着的时候对象被回收，进程会直接崩，
# 所以拿一个模块级集合钉住，跑完（finished）再放手。
_PROBING = set()

# 这些不是密钥，是占位符。存着它们等于没配 Key，可界面上看着「填了」，
# 最容易骗人——deepseek 那条被写成 sk-local 就是这么来的。
PLACEHOLDER_KEYS = {"sk-local", "sk-test", "sk-dummy", "local", "ollama",
                    "none", "null", "changeme", "test"}


class _Probe(QThread):
    """后台敲一下 /models。

    放主线程的话，地址不可达（防火墙丢包、模型还在加载）时整个窗口要僵到超时（10 秒），
    Windows 上直接显示「未响应」——只是问一句通不通，不该把界面钉住。
    """

    done = Signal(bool, object)          # (连通?, 模型名列表 或 错误话)

    def __init__(self, url: str, key: str, parent=None):
        super().__init__(parent)
        self._url = url
        self._key = key

    def run(self) -> None:                                  # noqa: D401
        try:
            req = urllib.request.Request(
                self._url, headers={"Authorization": f"Bearer {self._key}"})
            # 本机端点直连绕代理；外部端点走默认代理。
            from core import httpopener  # noqa: E402
            with httpopener.open(self._url, req, 10) as r:
                data = json.loads(r.read().decode("utf-8", "replace"))
            self.done.emit(True, [m.get("id", "?") for m in (data.get("data") or [])])
        except Exception as e:                              # noqa: BLE001
            self.done.emit(False, str(e) or type(e).__name__)


def _collect_models(combo: QComboBox, current: str) -> list:
    """候选模型 = 当前填的 + 下拉里列过的，去重保序（当前那个排第一）。

    下拉里显示的是短名（llama.cpp 的 id 是整条 gguf 路径），
    所以真值要问 itemData，不能拿显示文字当模型名存下来。
    """
    out = []
    for m in [current] + [combo.itemData(i) or combo.itemText(i)
                          for i in range(combo.count())]:
        m = (m or "").strip()
        if m and m not in out:
            out.append(m)
    return out[:40]


class SettingsDialog(QDialog):
    def __init__(self, cfg: dict, parent=None, on_tool_toggle=None,
                 on_tool_bulk=None):
        super().__init__(parent)
        self.setWindowTitle("设置")
        self.setMinimumWidth(820)
        self.setMinimumHeight(600)
        self.cfg = copy.deepcopy(cfg)
        self._loading = False
        # 打开之前不碰网络：构造对话框时会 _load_provider 一次，
        # 那会儿还没显示，没必要为了填一行灰字就去连服务端（测试里更不该起线程）
        self._auto_ok = False
        self._on_tool_toggle = on_tool_toggle
        self._on_tool_bulk = on_tool_bulk

        self.tabs = QTabWidget(self)
        # --- 模型页：一页塞 20 多项，摊成一条竖线就是「WinForms 属性面板」。
        #     按「连接 / 推理 / 行为 / 目录 / 通知」分成五张卡，整页可滚：
        #     窗口小就滚，不把卡片挤扁；卡片自己不滚，滚的是这一页。
        page_model = QScrollArea()
        page_model.setObjectName("settingsScroll")
        page_model.setWidgetResizable(True)
        page_model.setFrameShape(QFrame.NoFrame)
        page_model.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        flow = kit.plain(spacing=tokens.SPACE["md"])
        fv = flow.box
        fv.setContentsMargins(tokens.SPACE["md"], tokens.SPACE["md"],
                              tokens.SPACE["md"], tokens.SPACE["md"])
        card_conn = kit.Card("连接", note="换服务商只动这一块；模型名、窗口、能力都按模型各记一份")
        card_think = kit.Card("推理", note="窗口与余量按模型记，切到别的模型会换成它自己的")
        card_run = kit.Card("行为", note="两个步数不是一回事：一个管单次对话，一个管自治的每一轮")
        card_dir = kit.Card("目录", note="读、写、列目录都只认这里列出来的目录")
        card_notify = kit.Card("通知与语音")
        for cd in (card_conn, card_think, card_run, card_dir, card_notify):
            fv.addWidget(cd)
        fv.addStretch(1)
        page_model.setWidget(flow)

        # --- 服务商 ---
        self.combo = QComboBox()
        self._fill_combo(self.cfg.get("provider"))
        self.combo.currentIndexChanged.connect(self._on_provider_changed)

        add = QPushButton("＋")
        add.setObjectName("tiny")
        add.setFixedWidth(30)
        add.setToolTip("新建一个服务商（OpenAI / Ollama / 自定义…）")
        add.clicked.connect(self._new_provider)

        rm = QPushButton("－")
        rm.setObjectName("tiny")
        rm.setFixedWidth(30)
        rm.setToolTip("删掉当前这个服务商")
        rm.clicked.connect(self._del_provider)

        prow = kit.plain(False, spacing=tokens.SPACE["sm"])
        prow.box.addWidget(self.combo, 1)
        prow.box.addWidget(add)
        prow.box.addWidget(rm)
        pwrap = prow
        card_conn.add_row("服务商", pwrap)

        self.base = QLineEdit()
        self.model = QComboBox()
        self.model.setEditable(True)          # 既能选，也能直接敲一个新模型名
        self.model.setInsertPolicy(QComboBox.NoInsert)
        self.model.setToolTip("这家下面常用的模型。可以直接输入新的模型名，保存后进候选列表")
        self.model.currentTextChanged.connect(self._on_model_text)
        # 幽灵键（体检 P2-2）：逐字符写 cfg 会留下 q / qw / qwe 三个假模型名。
        # 所以「落账」改挂在这两个信号上——编辑框敲完（失焦/回车）或真选了一项，
        # 才算换过模型；敲字过程只做预览填充，一个字都不写。
        le = self.model.lineEdit()
        if le is not None:
            le.editingFinished.connect(self._commit_model_edits)
        self.model.activated.connect(lambda _i: self._commit_model_edits())
        self.key = QLineEdit()
        self.key.setEchoMode(QLineEdit.Password)
        self.key.setPlaceholderText("留空 = 沿用已存的 Key，或读环境变量")
        self.key.setToolTip("这里空着不会删掉已存的 Key。想真删，点右边「清除已存」")
        # 清空 Key 只能这样明着来：输入框空着不等于「把密钥删掉」，
        # 以前保存时无条件拿输入框覆盖，切个服务商或点一下测试，Key 就静默没了
        self.key_clear = QPushButton("清除已存")
        self.key_clear.setObjectName("ghost")
        self.key_clear.setToolTip("只清这一家的 Key。点「保存」之后才落盘")
        self.key_clear.clicked.connect(self._clear_key)
        krow = kit.plain(False, spacing=tokens.SPACE["sm"])
        krow.box.addWidget(self.key, 1)
        krow.box.addWidget(self.key_clear)
        kwrap = krow

        self.temp = QDoubleSpinBox()
        self.temp.setRange(0.0, 2.0)
        self.temp.setSingleStep(0.1)

        self.timeout = QSpinBox()
        self.timeout.setRange(10, 1800)
        self.timeout.setSuffix(" 秒")

        card_conn.add_row("接口地址", self.base)
        card_conn.add_row("模型名", self.model)
        # 模型名下面这行灰字：只报「线上和本地差几个」，一个字节都不替人写。
        # 全自动对齐故意不做——本地引擎没起的时候服务端清单是空的，
        # 照着它对齐会把整份清单清空，那是灾难。
        self.models_hint = QLabel("")
        self.models_hint.setWordWrap(True)
        # 颜色交给 QSS 的 #muted：这儿以前硬写 #8b8b8b，换主题时它不会跟着变
        self.models_hint.setObjectName("muted")
        card_conn.add_hint(self.models_hint)
        card_conn.add_row("API Key", kwrap)
        # Key 下面这行灰字：说清这把 Key 到底从哪来的、能不能用。
        # 「无缘无故失效」十次里有八次是这里——存的是占位符，或者根本读的是环境变量。
        self.key_hint = QLabel("")
        self.key_hint.setWordWrap(True)
        self.key_hint.setObjectName("muted")
        card_conn.add_hint(self.key_hint)
        card_think.add_row("温度", self.temp)
        card_think.add_row("超时", self.timeout)

        # --- 能力：按模型记，不支持就别让它假装能 ---
        self.cap_tools = QCheckBox("支持工具调用（function calling）")
        self.cap_tools.setToolTip(
            "不支持就别勾。这类模型不会真的返回 tool_calls，却会用文字描述"
            "「我看了目录/我删了文件」，比报错更难查")
        self.cap_json = QCheckBox("支持 JSON 模式")
        self.cap_json.setToolTip("response_format=json_object；很多本地服务商不认")
        self.cap_vision = QCheckBox("能看图（vision）")
        self.cap_vision.setToolTip("能接收图片输入；纯文本模型塞图进去多半直接报错")
        self.cap_effort = QCheckBox("思考分档（reasoning_effort）")
        self.cap_effort.setToolTip(
            "这个模型认 reasoning_effort 才勾。勾了，底部那颗思考胶囊就多出"
            " 低 / 中 / 高 三档；不勾只有 关闭 / 自动 / 开——给不认的模型"
            "发这个字段会直接 400")

        capbox = kit.plain(spacing=tokens.SPACE["xs"])
        for w in (self.cap_tools, self.cap_json, self.cap_vision, self.cap_effort):
            capbox.box.addWidget(w)
        card_think.add_row("能力", capbox)

        self.cap_hint = QLabel("按模型记。不确定「支持工具调用」就点下面「探测」，让它自己证明一下。")
        self.cap_hint.setObjectName("muted")
        self.cap_hint.setWordWrap(True)
        card_think.add_hint(self.cap_hint)

        # --- 可访问目录：第一行是主目录，后面几行跟它一样能读写 ---
        roots = [str(self.cfg.get("work_dir") or "")]
        roots += [str(x) for x in (self.cfg.get("extra_roots") or [])
                  if not _is_download_dir(x)]
        self.roots = QPlainTextEdit("\n".join(r for r in roots if r))
        self.roots.setFixedHeight(92)
        self.roots.setPlaceholderText(
            "第一行：主目录（文件工具的相对路径按它算）\n"
            r"后面几行：额外放行，比如 C:\Users\你\Desktop")
        self.roots.setToolTip(
            "第一行就是工作目录：相对路径、run_shell 的当前目录都按它算。\n"
            "后面几行是额外放行，读、写、列目录都认。\n"
            "「完全」权限只管能不能做，不管能碰哪儿——读不到桌面，就在这里加一行")
        add_root = QPushButton("加目录…")
        add_root.setObjectName("ghost")
        add_root.setToolTip("往列表末尾追加一个目录（不覆盖已有的）")
        add_root.clicked.connect(self._pick_extra)
        set_main = QPushButton("换主目录…")
        set_main.setObjectName("ghost")
        set_main.setToolTip("把第一行（主目录）换成别的；后面的行不动")
        set_main.clicked.connect(self._pick_dir)
        rbtns = kit.plain(spacing=tokens.SPACE["xs"])
        rbtns.box.addWidget(add_root)
        rbtns.box.addWidget(set_main)
        rbtns.box.addStretch(1)
        rrow = kit.plain(False, spacing=tokens.SPACE["sm"])
        rrow.box.addWidget(self.roots, 1)
        rrow.box.addWidget(rbtns, 0)
        rwrap = rrow

        roots_hint = QLabel("第一行是主目录；加进来的目录读、写、列目录都认。"
                            "「完全」权限管能不能做，不管能碰哪儿。")
        roots_hint.setObjectName("muted")
        roots_hint.setWordWrap(True)

        self.max_steps = QSpinBox()
        self.max_steps.setRange(1, 999)
        self.max_steps.setValue(int(self.cfg.get("max_steps", 8)))
        self.max_steps.setToolTip(
            "单次任务最多走多少步工具循环。\n"
            "按模型各记一档，切到哪个模型就跟哪个走；1–999 随你填。")
        self.steps_hint = QLabel("")
        self.steps_hint.setObjectName("muted")
        self.steps_hint.setWordWrap(True)

        # 自治任务每轮的步数：跟上头那个不是一回事——那个管单次对话，
        # 这个管一条长程任务里每一轮能走多少步。以前只有一个 20 写死在
        # config.autonomous 里，界面上根本摸不到，跑个正经任务一轮就用光了。
        self.auto_steps = QSpinBox()
        self.auto_steps.setRange(1, 9999)
        _auto_n = int((self.cfg.get("autonomous") or {}).get("max_steps") or 0)
        self.auto_steps.setValue(_auto_n if _auto_n > 0 else 100)
        self.auto_steps.setToolTip(
            "自治任务每一轮最多走多少步工具循环。\n"
            "跑满就收一轮、记一次进度接着下一轮，不是任务结束。\n"
            "上面那个「最大步数」只管单次对话，管不到自治这条路。")
        self.auto_hint = QLabel("")
        self.auto_hint.setObjectName("muted")
        self.auto_hint.setWordWrap(True)
        self.auto_steps.valueChanged.connect(self._fill_auto_hint)

        self.shell = QCheckBox("允许 run_shell（在可访问目录里执行 PowerShell）")
        self.shell.setChecked(bool(self.cfg.get("enable_shell")))
        self.shell.setToolTip(
            "开了它，模型才看得见 run_shell 这个工具。\n"
            "标准档下每次执行都会问你；完全档直接跑")

        notify = self.cfg.get("notify") or {}
        self.notify_tray = QCheckBox("后台任务弹托盘气泡")
        self.notify_tray.setChecked(bool(notify.get("tray", True)))
        self.notify_sound = QCheckBox("后台任务提示音")
        self.notify_sound.setChecked(bool(notify.get("sound", True)))
        self.notify_sound.setToolTip("跑完 / 失败 / 盯出结论时响一声；不想被叮就关掉")

        self.speak_rate = QComboBox()
        for key, label in (("slow", "慢"), ("normal", "正常"), ("fast", "快")):
            self.speak_rate.addItem(label, key)
        _voice = self.cfg.get("voice") or {}
        self.speak_rate.setCurrentIndex(
            max(0, self.speak_rate.findData(_voice.get("rate", "normal"))))
        self.speak_rate.setToolTip("朗读回复时的语速；只影响桌面端朗读，不影响配音合成")

        ctx = self.cfg.get("context") or {}
        self.ctx_max = QSpinBox()
        self.ctx_max.setRange(8, 512)
        self.ctx_max.setSuffix(" K")
        self.ctx_max.setValue(int(ctx.get("max_tokens", 60000)) // 1000)
        self.ctx_max.setToolTip("模型窗口有多大就填多大：DeepSeek 64K，本地 Qwen 看你启动参数。\n"
                                "这个数按模型记，切到别的模型会换成它自己的")

        self.ctx_reserve = QSpinBox()
        self.ctx_reserve.setRange(1, 64)
        self.ctx_reserve.setSuffix(" K")
        self.ctx_reserve.setValue(int(ctx.get("reserve", 8000)) // 1000)
        self.ctx_reserve.setToolTip("留给模型写回复的余量，别把窗口塞满")

        self.ctx_hint = QLabel("")
        self.ctx_hint.setObjectName("muted")
        self.ctx_hint.setWordWrap(True)

        # --- 跨会话记忆：直接决定 system prompt 里放不放历史 ---
        #     按服务商分存，所以提示里写清现在给谁设；不然会以为改的是另一套
        self.mem_mode = QComboBox()
        for key in config.MEMORY_MODES:
            self.mem_mode.addItem(config.MEMORY_MODE_LABELS[key], key)
        idx = self.mem_mode.findData(config.memory_mode(self.cfg))
        self.mem_mode.setCurrentIndex(max(0, idx))
        self.mem_mode.setToolTip(
            "每次开工要不要把 data\\memory.md 的结论、以及最近几个会话的索引\n"
            "自动塞进上下文。关掉只是不自动带，recall / find_sessions 照样查得到。\n"
            "实测：8800 字的前缀冷启动 5.4 秒，之后每一步只补 4 个 token（约 90ms）——\n"
            "贵在前缀第一次建立，不是每轮都重付。所以「嫌慢」多半该关的是别的东西。")

        _mem_prov = ((self.cfg.get("providers") or {}).get(
            self.cfg.get("provider") or "local") or {})
        # 这段文案由 _fill_mem 跟着当前选中的服务商走。
        # 以前是在这里写死一次（用的是保存时的 provider），
        # 于是在下拉里切到别家，这行还停在「正在设置 DeepSeek」——看的人当场就懵。
        self.mem_hint = QLabel("")
        self.mem_hint.setObjectName("muted")
        self.mem_hint.setWordWrap(True)

        # --- 额外目录已并进上面的列表，这里只留最大步数往后 ---
        card_dir.add_row("可访问目录", rwrap)
        card_dir.add_hint(roots_hint)
        card_run.add_row("最大步数", self.max_steps)
        card_run.add_hint(self.steps_hint)
        card_run.add_row("自治每轮步数", self.auto_steps)
        card_run.add_hint(self.auto_hint)
        card_think.add_row("上下文窗口", self.ctx_max)
        card_think.add_row("预留回复", self.ctx_reserve)
        card_think.add_hint(self.ctx_hint)
        card_think.add_row("跨会话记忆", self.mem_mode)
        card_think.add_hint(self.mem_hint)
        card_run.add_row("执行命令", self.shell)
        card_notify.add_row("托盘气泡", self.notify_tray)
        card_notify.add_row("提示音", self.notify_sound)
        card_notify.add_row("朗读语速", self.speak_rate)

        # --- 模型页专属的动作：接管 / 探测 / 同步 / 测试 ---
        #     以前它们跟「保存/取消」一起挤在页尾，主次不分：一次都没保存过的人
        #     先去按「测试连接」，测的还是上一份配置。现在放进「连接」这张卡的头部，
        #     跟它们要动的那几个字段挨着，测试连接是这一页唯一的主按钮。
        self.test_btn = kit.button("测试连接", "primary")
        self.test_btn.clicked.connect(self._test)
        card_conn.head.addWidget(self.test_btn)

        self.takeover_btn = kit.button("一键接管", "ghost")
        self.takeover_btn.setToolTip(
            "拉这个服务商的模型清单、问服务端窗口、实测一次工具调用，\n"
            "然后把模型清单/窗口/能力一次填好——不用一个个手敲")
        self.takeover_btn.clicked.connect(self._takeover)
        card_conn.head.addWidget(self.takeover_btn)

        self.sync_btn = kit.button("同步列表", "ghost")
        self.sync_btn.setToolTip(
            "只问一件事：这个服务端此刻到底有哪些模型（一条 GET /models，\n"
            "不探窗口、不花工具额度）。\n"
            "对齐后，改名的、下线的就从候选里拿掉，新出的自动补上")
        self.sync_btn.clicked.connect(self._sync_models)
        card_conn.head.addWidget(self.sync_btn)

        self.probe_btn = kit.button("探测工具调用", "ghost")
        self.probe_btn.setToolTip(
            "给它一个必须调工具才能回答的问题，看它到底会不会返回 tool_calls。\n"
            "会花一次极小的请求额度")
        self.probe_btn.clicked.connect(self._probe)
        card_conn.head.addWidget(self.probe_btn)

        # --- 保存 / 取消：钉在页签下面，三页共用 ---
        btns = QDialogButtonBox(
            QDialogButtonBox.Ok | QDialogButtonBox.Cancel
        )
        btns.accepted.connect(self._ok)
        btns.rejected.connect(self.reject)
        btns.button(QDialogButtonBox.Ok).setText("保存")
        btns.button(QDialogButtonBox.Cancel).setText("取消")
        # 保存是这一屏的主操作：一屏只许一颗实心色，就是它。
        btns.button(QDialogButtonBox.Ok).setProperty("kitVariant", "primary")
        btns.button(QDialogButtonBox.Cancel).setProperty("kitVariant", "ghost")

        # --- 工具页：分类在左、卡片在右，拨一下立即生效 ---
        # 标题带上当前这档的名字：开关是按服务商分存的，不写清在给谁设
        # 就会出现「我在云端页关了一堆、其实改的是本地那套」的糊涂账。
        _prov = cfg.get("provider") or "local"
        _label = ((cfg.get("providers") or {}).get(_prov) or {}).get("label") or _prov
        self.tools_page = ToolSettingsPanel(
            on_toggle=on_tool_toggle, on_bulk=on_tool_bulk, provider_label=_label,
            on_builtin=self._open_builtin)
        # --- 第三方插件应用：一个插件 = 一个外挂进程 = 一组工具 ---
        # 它自己管增删改，保存时机交给下面那排按钮统一管（flush 不过就不许关）
        # 「启动器」S7o-5 搬去「引擎中心」了：那管的是外部进程，跟「我装了哪些插件」不是一摊。
        # 这页顶上留一颗「引擎与启动器」进来；它要的「切过去」只动上面那个服务商下拉，
        # 点「保存」才真换端点——不在对话框里背后替人切。
        # scope="third"：这页只装第三方（我装的 + 示例）。壳自带那几台是内置能力，
        # 入口在「工具」页——那不是插件，是壳的一部分。
        self.plug_page = McpDialog(cfg, self, embed=True,
                                   on_switch=self._launch_switch, scope="third")
        self.mcp_changed = False
        # --- 存储页：只回答「占了多少、能不能清」，清的是删会话后没人认领的附件 ---
        # 放在最后一页：它是低频维护，不该抢「模型」那页的位置。
        # S8-7 起这一页多了「重置」一块（两颗按钮、两段说明），600 高的窗口放不下了，
        # 跟「模型」页一个口径：整页可滚，卡片自己不滚。
        self.storage_page = StoragePanel()
        page_storage = QScrollArea()
        page_storage.setObjectName("settingsScroll")
        page_storage.setWidgetResizable(True)
        page_storage.setFrameShape(QFrame.NoFrame)
        page_storage.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        page_storage.setWidget(self.storage_page)
        # --- 浏览器页：按需装、随时卸。壳里不带那 400MB，开关就在这一页 ---
        self.browser_page = BrowserPanel()
        # --- 更新页：壳自己查新版、下新版、装新版（#54）。放最后：低频，别抢「模型」的位置 ---
        self.update_page = UpdatePanel(cfg, parent=self)
        self.tabs.addTab(page_model, "模型")
        self.tabs.addTab(self.tools_page, "工具")
        self.tabs.addTab(self.plug_page, "第三方插件应用")
        self.tabs.addTab(self.browser_page, "浏览器")
        self.tabs.addTab(page_storage, "存储")
        self.tabs.addTab(self.update_page, "更新")
        # 标题跟随当前页签：直达插件页时，窗口名别还停在「设置」
        self.tabs.currentChanged.connect(self._sync_title)
        self._sync_title()

        outer = QVBoxLayout(self)
        outer.setContentsMargins(12, 12, 12, 12)
        outer.setSpacing(8)
        outer.addWidget(self.tabs, 1)
        outer.addWidget(btns)

        self._load_provider()

    # ---------- 服务商 ----------

    def showEvent(self, ev) -> None:                    # noqa: N802  Qt 的命名
        """真显示出来之后，才去问服务端有哪些模型。

        藏着的对话框不该发网络请求——构造时本来就会 _load_provider 一次，
        那会儿连一行灰字都还没人看见。
        """
        super().showEvent(ev)
        if not self._auto_ok:
            self._auto_ok = True
            self._auto_check(self.combo.currentData() or "")

    def _sync_title(self, *_):
        """窗口标题随当前页签走：设置 · 模型 / 工具 / 第三方插件应用 / 存储。"""
        self.setWindowTitle(f"设置 · {self.tabs.tabText(self.tabs.currentIndex())}")

    def _open_builtin(self) -> None:
        """「工具」页上那个入口：内置能力另开一窗管（随壳发行那几台，不是插件）。

        跟插件页共用同一份活配置（`plug_page.cfg` 就是主窗口那份），
        所以这边停用/调权限，跟插件页改的东西一样，最后都走设置的「保存」写盘。
        """
        dlg = McpDialog(self.plug_page.cfg, self, scope="builtin")
        if kit.exec_modal(dlg) and getattr(dlg, "mcp_changed", False):
            self.mcp_changed = True
            self.tools_page.reload()        # 停用/启用会改工具清单，工具页跟着重铺

    def _launch_switch(self, name: str) -> bool:
        """启动器那块点「切过去」：只把上面的服务商下拉换过去。

        换完不自动保存——设置页一直的规矩是「点保存才生效」，
        在这儿偷偷存盘等于绕过了用户那一下确认。
        """
        idx = self.combo.findData(name)
        if idx < 0:
            return False
        self.combo.setCurrentIndex(idx)
        return True

    def _ok(self) -> None:
        """保存：先把插件页收摊（校验不过就留在原地），再关窗。"""
        if not self.plug_page.flush():
            return
        # 插件清单真动过才让主窗口重连，只翻一页点保存不该白拉一遍进程
        self.mcp_changed = getattr(self.plug_page, "mcp_changed", False)
        self.accept()

    def _fill_combo(self, select=None) -> None:
        """按 cfg.providers 重建下拉，尽量选回原来那个。"""
        self.combo.blockSignals(True)
        self.combo.clear()
        for name, p in (self.cfg.get("providers") or {}).items():
            self.combo.addItem(p.get("label") or name, name)
        idx = self.combo.findData(select)
        self.combo.setCurrentIndex(max(0, idx))
        self.combo.blockSignals(False)

    def _load_provider(self, skip_auto: bool = False) -> None:
        name = self.combo.currentData()
        self._loaded = name
        p = (self.cfg.get("providers") or {}).get(name) or {}
        self._loading = True
        self.base.setText(p.get("base_url", ""))
        self.model.clear()
        cur = str(p.get("model", ""))
        for m in [cur] + [x for x in (p.get("models") or []) if x != cur]:
            if m:
                self.model.addItem(config.short_model(m), m)
        self.model.setEditText(config.short_model(cur))
        self.key.setText(p.get("api_key", ""))
        self.temp.setValue(float(p.get("temperature", 0.6)))
        self.timeout.setValue(int(p.get("request_timeout", 600)))
        self._loading = False
        self._fill_ctx(name, cur)
        self._fill_caps(name, cur)
        self._fill_steps(name, cur)
        self._fill_key_hint(name, p)
        self._fill_mem(name)
        self._fill_auto_hint()
        if skip_auto:
            self._set_models_hint(f"线上 {len(p.get('models') or [])} 个模型，已按服务端对齐。")
        elif self._auto_ok:
            self._auto_check(name)
        else:
            self._set_models_hint("")

    def _fill_caps(self, name: str, model: str) -> None:
        caps = config.model_caps(self.cfg, name, model)
        self._loading = True
        self.cap_tools.setChecked(bool(caps.get("tools")))
        self.cap_json.setChecked(bool(caps.get("json")))
        self.cap_vision.setChecked(bool(caps.get("vision")))
        self.cap_effort.setChecked(bool(caps.get("effort")))
        self._loading = False

    def _model_value(self) -> str:
        """界面上现在指向哪个模型（全名）。

        选中下拉项时 itemData 里是服务端认的真名，编辑框里显示的是短名；
        用户自己敲了个新名字时 currentText 就不是那个短名了，按敲的算。
        """
        data = self.model.currentData()
        txt = self.model.currentText().strip()
        if data and txt == config.short_model(data):
            return data
        return txt

    def _fill_ctx(self, name: str, model: str) -> None:
        """把这个模型的窗口填到控件里；没记过就先按全局值显示。"""
        self._ctx_model = model
        rec = config.model_ctx(self.cfg, name, model)
        ctx = self.cfg.get("context") or {}
        mx = int(rec.get("max_tokens") or ctx.get("max_tokens") or 60000)
        rs = int(rec.get("reserve") or ctx.get("reserve") or 8000)
        self._loading = True
        self.ctx_max.setValue(max(8, min(512, mx // 1000)))
        self.ctx_reserve.setValue(max(1, min(64, rs // 1000)))
        self._loading = False
        short = config.short_model(model)
        if not model:
            self.ctx_hint.setText("")
        elif rec:
            self.ctx_hint.setText(f"{short}：已按 {mx // 1000}K 记着，改这里会更新这一档")
        else:
            self.ctx_hint.setText(f"{short}：还没记过窗口，暂用全局 {mx // 1000}K；"
                                  "改动会记到它名下")

    def _fill_auto_hint(self) -> None:
        """自治每轮步数那行灰字：说清它跟单次对话步数是两回事。

        另外把「三道总闸是 0 = 不判」明说出来——不然有人以为填了步数就有了
        全部保护，其实总时长、token 预算、总步数这三样现在压根不设闸。
        """
        n = self.auto_steps.value()
        self.auto_hint.setText(
            f"自治任务一轮跑满 {n} 步就收一轮、记进度接着下一轮，不是任务结束。"
            "总时长 / token 预算 / 总步数都是 0，等于不判，"
            "只有回炉、死循环、连续空回这三样兜底。")

    def _fill_steps(self, name: str, model: str) -> None:
        """把这个模型的步数填进控件；没单独记过就先按全局值显示。"""
        rec = config.model_steps(self.cfg, name, model)
        cur = int(self.cfg.get("max_steps", 8))
        self._loading = True
        self.max_steps.setValue(max(1, min(999, rec or cur)))
        self._loading = False
        short = config.short_model(model)
        if not model:
            self.steps_hint.setText("")
        elif rec:
            self.steps_hint.setText(f"{short}：已按 {rec} 步记着，改这里只影响这一档")
        else:
            self.steps_hint.setText(f"{short}：还没单独记过步数，先跟着全局 {cur} 步；"
                                    "改动会记到它名下")

    def _on_model_text(self, text: str) -> None:
        """模型名在变：先把「上一个模型的改动」记下来，再换成新那一档预览。

        幽灵键（体检 P2-2）的判据在这儿：如果新名字只是旧名字往后多敲了几个字符
        （`qwen` → `qwen4`），那旧名字是个**半截**，不落账——否则一敲到底会在
        cfg 里留下 `q`、`qw`、`qwe` 三个假模型名。剩下两种（下拉换项、整体换成
        另一个名字）照旧落账，切走前改的窗口不会丢。
        """
        if self._loading:
            return
        new = self._model_value()
        prev = getattr(self, "_ctx_model", "")
        if prev and prev != new and not new.startswith(prev):
            self._commit_model(prev)
        self._ctx_model = new
        self._fill_ctx(self.combo.currentData(), new)
        self._fill_caps(self.combo.currentData(), new)
        self._fill_steps(self.combo.currentData(), new)

    def _commit_model(self, prev: str) -> None:
        """把界面上现在的窗口/能力/步数记到 `prev` 这个模型名下。"""
        if not prev:
            return
        name = self.combo.currentData()
        config.set_model_ctx(self.cfg, name, prev,
                             self.ctx_max.value() * 1000,
                             self.ctx_reserve.value() * 1000)
        config.set_model_caps(self.cfg, name, prev, {
            "tools": self.cap_tools.isChecked(),
            "json": self.cap_json.isChecked(),
            "vision": self.cap_vision.isChecked(),
            "effort": self.cap_effort.isChecked(),
        })
        config.set_model_steps(self.cfg, name, prev, self.max_steps.value())

    def _commit_model_edits(self) -> None:
        """模型名敲定（失焦/回车）或从下拉里选了一项：这时把上一个模型名下
        刚改的窗口/能力/步数记进 cfg。敲字过程中的半截名字一个字都不写。
        """
        if self._loading:
            return
        new = self._model_value()
        prev = getattr(self, "_ctx_model", "")
        if prev and prev != new and not new.startswith(prev):
            self._commit_model(prev)
        self._ctx_model = new
        self._on_model_text(new)

    def _store_provider(self, name=None) -> None:
        """把界面上的字段写回 cfg。切服务商前后、保存前、测试前都走这一处。"""
        name = name or self.combo.currentData()
        if not name:
            return
        p = self.cfg.setdefault("providers", {}).setdefault(name, {})
        p["base_url"] = self.base.text().strip().rstrip("/")
        cur = self._model_value()
        p["model"] = cur
        p["models"] = _collect_models(self.model, cur)
        # Key 只在真的敲了东西时才覆盖。界面空着而配置里原有 Key 的，保持原样：
        # 空输入框不等于「把密钥删了」——以前这里无条件写空，切个服务商、
        # 点一下「测试连接」，Key 就静默没了，表现为「填好的 Key 过一阵自己失效」。
        # 真要删，走「清除已存」那个按钮（它先把 cfg 里的值清掉，这里再写空才对）。
        key_now = self.key.text().strip()
        if key_now:
            p["api_key"] = key_now
        elif not str(p.get("api_key") or "").strip():
            p["api_key"] = ""
        p["temperature"] = round(self.temp.value(), 2)
        p["request_timeout"] = self.timeout.value()
        # 窗口按模型各自记一档，切模型时才能自动套
        if cur:
            config.set_model_ctx(self.cfg, name, cur,
                                 self.ctx_max.value() * 1000,
                                 self.ctx_reserve.value() * 1000)
            config.set_model_caps(self.cfg, name, cur, {
                "tools": self.cap_tools.isChecked(),
                "json": self.cap_json.isChecked(),
                "vision": self.cap_vision.isChecked(),
                "effort": self.cap_effort.isChecked(),
            })
            # 步数也按模型记：一档一档分开，切模型才不会被别人的值顶掉
            config.set_model_steps(self.cfg, name, cur, self.max_steps.value())
        # 全局那份跟着当前这档走：新模型还没单独记过时，先沿用的就是它
        self.cfg["max_steps"] = self.max_steps.value()

    def _fill_mem(self, name: str) -> None:
        """跨会话记忆是按服务商分档的：切过来就换成这一家的，别拿上一家的显示。

        以前下拉只在构造时按保存的那个 provider 设一次，切过去不改——
        界面上看着是 DeepSeek 的档、保存却写进 local，两家的档就这么串了。
        """
        if not name:
            self.mem_hint.setText("")
            return
        mode = config.memory_mode(self.cfg, name)
        idx = self.mem_mode.findData(mode)
        self.mem_mode.setCurrentIndex(max(0, idx))
        p = (self.cfg.get("providers") or {}).get(name) or {}
        label = p.get("label") or name
        self.mem_hint.setText(
            f"正在设置「{label}」这一档：{config.MEMORY_MODE_LABELS.get(mode, mode)}。"
            "换服务商会换成它自己的档。")

    def _fill_key_hint(self, name: str, p: dict) -> None:
        """说清这把 Key 从哪来、能不能用。猜不出来就直说，别让人以为「配了」。"""
        if not name:                       # 一家服务商都没有时也会走到这儿
            self.key_hint.setText("")
            return
        key = str(p.get("api_key") or "").strip()
        env_name = f"{name.upper()}_API_KEY"
        env = os.environ.get(env_name, "")
        if key and key.lower() not in PLACEHOLDER_KEYS:
            self.key_hint.setText(f"用配置里这把（{len(key)} 位，{key[:6]}…）")
        elif env:
            self.key_hint.setText(
                f"配置里没存 Key，走环境变量 {env_name}（{len(env)} 位）")
        elif key:
            self.key_hint.setText(
                f"配置里存的是占位符「{key}」——云端不认，发请求多半 401。"
                "真 Key 要么填在上面，要么配环境变量。")
        else:
            self.key_hint.setText("这家没配 Key：云端会 401，本地服务通常不校验。")

    def _clear_key(self) -> None:
        """明着清掉这一家的 Key：先抹 cfg 里那份，再清输入框。

        顺序要紧——`_store_provider` 现在是「空不覆盖」的，
        不先把 cfg 里那份抹掉，下次保存还会把它当宝留着。
        """
        name = self.combo.currentData()
        if not name:
            return
        p = self.cfg.setdefault("providers", {}).setdefault(name, {})
        p["api_key"] = ""
        self.key.clear()
        self._fill_key_hint(name, p)

    def _on_provider_changed(self, _idx) -> None:
        if self._loading:
            return
        prev = getattr(self, "_loaded", None)
        if prev:
            self._store_provider(prev)
        self._load_provider()

    def _new_provider(self) -> None:
        names = set(self.cfg.get("providers") or {})
        dlg = NewProviderDialog(names, self)
        if not kit.exec_modal(dlg):
            return
        name = dlg.provider_name()
        self._store_provider()                       # 先把当前这家的编辑落下
        self.cfg.setdefault("providers", {})[name] = dlg.provider_data()
        self._fill_combo(name)
        self._load_provider()

    def _del_provider(self) -> None:
        name = self.combo.currentData()
        providers = self.cfg.get("providers") or {}
        if not name:
            return
        if len(providers) <= 1:
            QMessageBox.information(self, "至少留一个", "只剩一个服务商了，不能再删。")
            return
        label = providers.get(name, {}).get("label") or name
        ok = QMessageBox.question(
            self, "删掉服务商",
            f"确定删掉「{label}」？地址、Key 这些配置会一起消失。",
        )
        if ok != QMessageBox.Yes:
            return
        providers.pop(name, None)
        if self.cfg.get("provider") == name or not self.cfg.get("provider"):
            self.cfg["provider"] = next(iter(providers))
        self._fill_combo(self.cfg["provider"])
        self._load_provider()

    # ---------- 测试 ----------

    # ---------- 模型清单：自动看一眼，手动才对 ----------

    def _set_models_hint(self, text: str) -> None:
        try:
            self.models_hint.setText(text)
        except RuntimeError:               # silent-ok: 对话框已经关了，没有地方显示这行灰字
            pass

    def _auto_check(self, name: str) -> None:
        """打开这一页 / 换服务商时，后台静默问一句「线上还有哪些模型」。

        只用结果在模型名下面写一行灰字：差几个、要不要点同步。
        **绝不自动改清单**——本地引擎没起时服务端回的是空，
        照着空清单对齐等于把用户攒的模型全清掉，这种事不能自动做。
        """
        p = (self.cfg.get("providers") or {}).get(name) or {}
        base = str(p.get("base_url") or "").rstrip("/")
        if not base:
            self._set_models_hint("")
            return
        if getattr(self, "_auto_probe", None) is not None and self._auto_probe.isRunning():
            return                                    # 上一次还在问，别叠第二个
        self._set_models_hint("正在问服务端有哪些模型…")
        probe = _Probe(base + "/models", p.get("api_key") or "sk-local")
        _PROBING.add(probe)
        probe.done.connect(
            lambda ok, payload, n=name: self._on_auto_checked(ok, payload, n))
        probe.finished.connect(lambda pr=probe: _PROBING.discard(pr))
        self._auto_probe = probe
        probe.start()

    def _on_auto_checked(self, ok: bool, payload, name: str) -> None:
        if name != (self.combo.currentData() or ""):
            return                                    # 中途换人了，这条结果作废
        if not ok:
            self._set_models_hint(
                "⚠ 问不到服务端（没启动 / 地址不对 / 不是 OpenAI 兼容口）。"
                "下面这份清单可能已经有失效的模型。")
            return
        server = [str(n).strip() for n in (payload or []) if str(n).strip()]
        p = (self.cfg.get("providers") or {}).get(name) or {}
        local = [m for m in (p.get("models") or []) if m]
        new = [m for m in server if m not in local]
        gone = [m for m in local if m not in server]
        if not server:
            self._set_models_hint("服务端回了 200，但一个模型都没报。清单没动。")
        elif not new and not gone:
            self._set_models_hint(f"线上 {len(server)} 个模型，本地清单已对齐。")
        else:
            bits = []
            if new:
                bits.append(f"线上多 {len(new)} 个")
            if gone:
                bits.append(f"本地有 {len(gone)} 个已不在线上")
            self._set_models_hint("· ".join(bits) + " —— 点「同步列表」对齐（会先给你看）")

    def _sync_models(self) -> None:
        """只做一件事：问服务端「现在到底有哪些模型」，把本地候选对齐。

        跟「一键接管」分工——接管要探窗口、实测工具调用、花对话额度；
        这里就一条 GET /models，想刷清单点这个。
        """
        self._store_provider()
        name = self.combo.currentData()
        base = self.base.text().strip().rstrip("/")
        if not base:
            QMessageBox.information(self, "先填地址", "接口地址是空的，填完再同步。")
            return

        if getattr(self, "_sync_probe", None) is not None and self._sync_probe.isRunning():
            return                                    # 上一次还在问，别叠第二个
        self.sync_btn.setEnabled(False)
        self.sync_btn.setText("正在问服务端…")

        p = config.active({**self.cfg, "provider": name})
        url = str(p["base_url"]).rstrip("/") + "/models"
        probe = _Probe(url, p.get("api_key") or "sk-local")
        _PROBING.add(probe)
        probe.done.connect(
            lambda ok, payload, n=name, b=base: self._on_synced(ok, payload, n, b))
        probe.finished.connect(lambda pr=probe: _PROBING.discard(pr))
        self._sync_probe = probe
        probe.start()

    def _on_synced(self, ok: bool, payload, name: str, base: str) -> None:
        """后台问回来了：先还原按钮，再照实说结果。"""
        try:
            self.sync_btn.setEnabled(True)
            self.sync_btn.setText("同步列表")
        except RuntimeError:               # silent-ok: 对话框已经关了，按钮也没了
            return
        if not ok:
            QMessageBox.warning(
                self, "问不到模型清单",
                f"{base}\n\n{payload}\n\n"
                "常见原因：服务没起、地址少了 /v1、Key 不对；\n"
                "也有服务商压根不实现 /models。\n\n"
                "清单一个没动，还是你原来那份。")
            return

        server = []
        for n in payload or []:
            n = str(n or "").strip()
            if n and n not in server:
                server.append(n)
        server = server[:40]
        if not server:
            QMessageBox.information(
                self, "清单是空的",
                "服务端回了 200，但一个模型都没报。\n本地清单没动。")
            return

        p = (self.cfg.get("providers") or {}).get(name) or {}
        local = [m for m in (p.get("models") or []) if m]
        cur = self._model_value()
        new = [m for m in server if m not in local]
        gone = [m for m in local if m not in server and m != cur]
        cur_gone = bool(cur) and cur not in server

        if not new and not gone and not cur_gone and len(local) == len(server):
            QMessageBox.information(
                self, "已经是最新",
                f"{len(server)} 个模型全在线上，本地清单一个不缺、一个不多。")
            return

        lines = [base, f"服务端现在有 {len(server)} 个模型。", ""]
        if new:
            lines.append(f"线上多出 {len(new)} 个（会加进候选）：")
            lines += [f"  + {m}" for m in new[:10]]
            if len(new) > 10:
                lines.append(f"  … 还有 {len(new) - 10} 个")
        if gone:
            lines.append(f"本地这 {len(gone)} 个服务端已经没有（会从候选里拿掉）：")
            lines += [f"  - {m}" for m in gone[:10]]
            if len(gone) > 10:
                lines.append(f"  … 还有 {len(gone) - 10} 个")
        if cur_gone:
            lines += ["", f"⚠ 你现在用的「{cur}」不在服务端清单里，",
                      f"同步后会改用 {server[0]}。"]
        if any(("\\" in m or "/" in m) for m in server):
            lines += ["", "（llama.cpp 会把模型报成 gguf 文件路径，那是它本来的样子，"
                          "不是脏数据）"]
        lines += ["", "拿掉只是不出现在下拉里，它们的窗口/能力/步数记录都留着。",
                  "确认后还要点「保存」才真正生效。"]

        if QMessageBox.question(
                self, "同步模型列表",
                "\n".join(lines) + "\n\n这样对齐？") != QMessageBox.Yes:
            return

        p["models"] = list(server)
        if cur_gone or not cur:
            # 改名搬家：旧名下线、新名还没记过时，把这一档的窗口/能力/步数带过去。
            # 不然模型改个名字（llama.cpp 报整条 gguf 路径、上游换 alias），
            # 你调好的 65K、勾好的能力、999 步全丢，还得重设一遍。
            newm = server[0]
            if cur and cur != newm:
                old_ctx = config.model_ctx(self.cfg, name, cur)
                if old_ctx.get("max_tokens") and \
                        not config.model_ctx(self.cfg, name, newm).get("max_tokens"):
                    config.set_model_ctx(self.cfg, name, newm, old_ctx["max_tokens"],
                                         old_ctx.get("reserve", 8192))
                if config.model_steps(self.cfg, name, newm) == 0:
                    old_st = config.model_steps(self.cfg, name, cur)
                    if old_st:
                        config.set_model_steps(self.cfg, name, newm, old_st)
                raw_caps = (p.get("model_caps") or {})
                if cur in raw_caps and newm not in raw_caps:
                    config.set_model_caps(self.cfg, name, newm, dict(raw_caps[cur]))
            p["model"] = newm
        self._load_provider(skip_auto=True)
        QMessageBox.information(
            self, "同步完成",
            f"清单已对齐到服务端的 {len(server)} 个模型。\n"
            "别忘了点「保存」让它记住。")

    def _takeover(self) -> None:
        """一键接管：模型清单 + 窗口 + 能力，一次问清楚。"""
        self._store_provider()
        name = self.combo.currentData()
        base = self.base.text().strip().rstrip("/")
        if not base:
            QMessageBox.information(self, "先填地址", "接口地址是空的，填完再接管。")
            return
        key = self.key.text().strip()
        cur_model = self._model_value()

        ok = QMessageBox.question(
            self, "一键接管",
            f"服务商：{name}\n地址：{base}\n\n"
            "会做三件事：\n"
            "1. 拉模型清单（1 次请求）\n"
            "2. 问服务端窗口（llama.cpp / Ollama 能直接报，云端的按知识表猜）\n"
            f"3. 对当前模型 {cur_model or '（未填）'} 实测一次工具调用"
            "（几十 token）\n\n"
            "结果先给你看，确认后才写入。继续？")
        if ok != QMessageBox.Yes:
            return

        prog = QProgressDialog("准备扫描…", "", 0, 0, self)
        prog.setWindowTitle("一键接管")
        prog.setMinimumWidth(380)
        prog.setCancelButton(None)
        prog.setWindowModality(Qt.WindowModal)
        prog.show()

        # #39：接管要连发好几次请求（清单、逐个探窗口、对目标模型实测工具调用），
        # 慢的那一段几十秒一个字不动，人分不清是活着还是死了。加一格走动的秒数：
        # 阶段文字保留，后面永远跟着「已用 Ns」，数字在涨就是进程还在。
        state = {"msg": "准备扫描…"}
        tick = {"n": 0}

        def _walk() -> None:
            tick["n"] += 1
            prog.setLabelText(f"{state['msg']}　已用 {tick['n']}s")

        walker = QTimer(prog)
        walker.setInterval(1000)
        walker.timeout.connect(_walk)
        walker.start()

        def on_step(msg: str) -> None:
            state["msg"] = msg
            prog.setLabelText(f"{msg}　已用 {tick['n']}s")
            QApplication.processEvents()

        try:
            # 先只拉清单（便宜），才好决定对哪个模型做工具实测
            names = discover.list_models(base, key)
            on_step(f"拿到 {len(names)} 个模型，开始探测…")
            # 配置里那个模型可能已经改名下线，那就实测清单里的第一个
            target = cur_model if cur_model in names else (names[0] if names else "")
            report = discover.survey(
                base, key,
                models=names, probe_ctx=True,
                probe_tool_for=[target] if target else [],
                on_step=on_step)
        except Exception as e:
            prog.close()
            QMessageBox.warning(
                self, "接管失败",
                f"{base}\n\n{e}\n\n"
                "常见原因：地址少了 /v1、服务没起、Key 不对。\n"
                "可以先点「测试连接」确认基础连通性。")
            return
        finally:
            walker.stop()
            prog.close()

        # 汇总给用户看，别偷偷改配置
        lines = [f"发现 {len(report['models'])} 个模型：", ""]
        for m in report["models"][:12]:
            caps = report["caps"].get(m) or {}
            tag = "能调工具" if caps.get("tools") else "不能调工具"
            if caps.get("vision"):
                tag += " · 能看图"
            mark = "  ← 当前配置" if m == cur_model else ""
            lines.append(f"· {m}\n  {report['ctx'][m] // 1000}K · {tag}"
                         f" · 窗口来源：{report['ctx_src'][m]}{mark}")
        if len(report["models"]) > 12:
            lines.append(f"… 还有 {len(report['models']) - 12} 个")
        if cur_model and cur_model not in report["models"]:
            lines += ["", f"⚠ 你现在配的「{cur_model}」不在服务端清单里"
                          "（可能改名或下线了）。",
                      f"应用后会切到 {report['models'][0]}。"]
        why = next((c.get("_why") for c in report["caps"].values() if c.get("_why")), "")
        if why:
            lines += ["", f"工具实测（{target}）：{why}"]
        lines += ["", "应用后会写入模型清单、每个模型的窗口，以及能力标记。"]

        if QMessageBox.question(self, "接管结果", "\n".join(lines) + "\n\n写入配置？") \
                != QMessageBox.Yes:
            return
        self._apply_report(name, report)

    def _apply_report(self, name: str, rep: dict) -> None:
        p = self.cfg.setdefault("providers", {}).setdefault(name, {})
        p["models"] = list(rep["models"])[:40]
        for m in rep["models"]:
            ctx = int(rep["ctx"][m])
            config.set_model_ctx(self.cfg, name, m, ctx,
                                 max(1024, min(ctx // 8, 16384)))
            config.set_model_caps(self.cfg, name, m, rep["caps"][m])
        if p.get("model") not in p["models"]:
            p["model"] = p["models"][0]
        self._fill_combo(name)
        self._load_provider()
        QMessageBox.information(
            self, "接管完成",
            f"已写入 {len(rep['models'])} 个模型、各自的窗口和能力标记。\n"
            "别忘了点「保存」让它生效。")

    def _probe(self) -> None:
        """给模型一个必须调工具的问题，看它到底会不会返回 tool_calls。

        这是把"本地模型不调工具"这件事从猜变成证据的唯一办法——
        服务端没开 --jinja、模板不带 tool 段、模型本身不支持，表现全都是"它就是不调"。
        """
        self._store_provider()
        name = self.combo.currentData()
        cfg = copy.deepcopy(self.cfg)
        cfg["provider"] = name
        prov = cfg.setdefault("providers", {}).setdefault(name, {})
        prov["request_timeout"] = min(int(prov.get("request_timeout") or 60), 60)

        client = LLMClient(cfg)
        probe = [{
            "type": "function",
            "function": {
                "name": "get_time",
                "description": "获取当前时间",
                "parameters": {"type": "object", "properties": {}, "required": []},
            },
        }]
        msgs = [{"role": "user",
                 "content": "现在几点了？必须调用 get_time 工具查，不要直接猜。"}]

        self.probe_btn.setEnabled(False)
        self.probe_btn.setText("探测中…")
        QApplication.setOverrideCursor(Qt.WaitCursor)
        text, calls, err = "", [], None
        try:
            text, calls = client.stream(msgs, probe, thinking=False)
        except Exception as e:                       # 有些服务直接 400 说不认 tools
            err = str(e)
        finally:
            QApplication.restoreOverrideCursor()
            self.probe_btn.setEnabled(True)
            self.probe_btn.setText("探测工具调用")

        model = (prov.get("model") or name)
        if calls:
            self.cap_tools.setChecked(True)
            names = "、".join((c.get("function") or {}).get("name") or "?" for c in calls)
            QMessageBox.information(
                self, "会调工具",
                f"{model} 返回了 tool_calls：{names}\n\n已勾上「支持工具调用」。")
            return

        self.cap_tools.setChecked(False)
        why = f"请求直接失败：{err}" if err else \
              f"它没调工具，只回了话：\n{(text or '（空）')[:160]}"
        QMessageBox.warning(
            self, "不会调工具",
            f"{model}\n\n{why}\n\n"
            "常见原因：\n"
            "· llama.cpp 启动时没加 --jinja（工具模板不生效）\n"
            "· 模型/模板本身不支持 function calling\n"
            "· 服务商不认 tools 字段\n\n"
            "已取消勾选「支持工具调用」——保存后，用这个模型就只能纯对话，"
            "不会再假装读了文件或跑了命令。")

    def _test(self) -> None:
        """问一句通不通。**请求在后台跑**，按钮在这期间换成「正在测试…」——
        以前是在界面线程里直接 urlopen，地址不通就僵满 10 秒，窗口显示「未响应」。"""
        self._store_provider()
        name = self.combo.currentData()
        p = config.active({**self.cfg, "provider": name})
        url = p["base_url"].rstrip("/") + "/models"

        # 注意：属性名别叫 _probe——那是「会不会调工具」那个按钮的槽，重名会把方法顶掉
        if getattr(self, "_test_probe", None) is not None and self._test_probe.isRunning():
            return                                    # 上一次还在跑，别叠第二个
        self.test_btn.setEnabled(False)
        self.test_btn.setText("正在测试…")

        probe = _Probe(url, p["api_key"] or "sk-local")
        _PROBING.add(probe)
        probe.done.connect(
            lambda ok, payload, p=p, url=url: self._on_tested(ok, payload, p, url))
        probe.finished.connect(lambda pr=probe: _PROBING.discard(pr))
        self._test_probe = probe
        probe.start()

    def _on_tested(self, ok: bool, payload, p: dict, url: str) -> None:
        """后台回来了：先把按钮还原，再照实说结果。"""
        try:
            self.test_btn.setEnabled(True)
            self.test_btn.setText("测试连接")
        except RuntimeError:                   # 对话框已经被关了（C++ 对象没了）
            return
        if not ok:
            QMessageBox.warning(self, "连接失败", f"{p['label']}\n{url}\n\n{payload}")
            return

        names = list(payload or [])
        # 官方返回的模型名直接进候选，省得手敲（显示短名，存的还是全名）
        have = {self.model.itemData(i) or self.model.itemText(i)
                for i in range(self.model.count())}
        added = 0
        for n in names[:40]:
            if n and n not in have:
                self.model.addItem(config.short_model(n), n)
                have.add(n)
                added += 1
        more = f"\n\n已加入候选 {added} 个模型，点「保存」记住。" if added else ""
        QMessageBox.information(
            self, "连接正常",
            f"{p['label']} 可用。\n\n模型列表：\n"
            + ("\n".join(config.short_model(n) for n in names[:12]) or "（空）") + more,
        )

    # ---------- 结果 ----------

    def _lines(self) -> list:
        """列表里的目录，去空行去空白保序去重。第一行是主目录。"""
        out = []
        for ln in self.roots.toPlainText().splitlines():
            ln = ln.strip()
            if ln and ln not in out:
                out.append(ln)
        return out

    def work_dir(self) -> str:
        lines = self._lines()
        return lines[0] if lines else ""

    def _pick_dir(self):
        d = QFileDialog.getExistingDirectory(self, "选择主目录", self.work_dir())
        if not d:
            return
        rest = self._lines()[1:]
        self.roots.setPlainText("\n".join([d] + rest))

    def _pick_extra(self):
        """塞到末尾，不覆盖已有的——追加是这里唯一合理的语义。"""
        d = QFileDialog.getExistingDirectory(
            self, "选一个额外允许访问的目录",
            self.work_dir() or str(Path.home()))
        if not d:
            return
        lines = self._lines()
        try:
            target = Path(d).resolve()
        except (OSError, ValueError):
            target = Path(d)
        for ln in lines:
            try:
                if Path(ln).resolve() == target:
                    return                                 # 已经有了，不重复加
            except (OSError, ValueError):
                continue
        lines.append(d)
        self.roots.setPlainText("\n".join(lines))

    def extra_roots(self) -> list:
        """主目录之外的都要落进 extra_roots。内部下载夹不归这里管，原样留住。"""
        out = self._lines()[1:]
        keep = [x for x in (self.cfg.get("extra_roots") or [])
                if _is_download_dir(x)]
        return out + [x for x in keep if x not in out]

    def values(self) -> dict:
        self._store_provider()
        ctx = dict(self.cfg.get("context") or {})
        ctx["max_tokens"] = self.ctx_max.value() * 1000
        ctx["reserve"] = min(self.ctx_reserve.value() * 1000,
                             ctx["max_tokens"] - 4000)     # 别把预算算成负数
        return {
            "provider": self.combo.currentData(),
            "providers": self.cfg["providers"],
            "work_dir": self.work_dir(),
            "extra_roots": self.extra_roots(),
            "max_steps": self.max_steps.value(),
            # 自治那一段要整段带上：顶层键是整体替换，只回一个 max_steps
            # 会把时长/回炉/空回这些阈值全冲掉。
            "autonomous": {**(self.cfg.get("autonomous") or {}),
                           "max_steps": self.auto_steps.value()},
            "context": ctx,
            "enable_shell": self.shell.isChecked(),
            "notify": {"tray": self.notify_tray.isChecked(),
                       "sound": self.notify_sound.isChecked()},
            "voice": {"rate": self.speak_rate.currentData()},
            "memory": config.set_memory_mode(
                self.cfg, self.mem_mode.currentData(),
                name=self.combo.currentData()),
            # 整段带上：顶层键是整体替换，只回 auto 会把 last_check 冲掉（#54）
            "update": self.update_page.update_values() if hasattr(self, "update_page")
                      else dict(self.cfg.get("update") or {}),
        }
