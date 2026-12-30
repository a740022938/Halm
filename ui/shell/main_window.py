"""主窗口：三栏布局（导航 / 工作区 / 面板区），只做组装与事件分发。

右侧四个面板可折叠、可增删——加功能面板时在这里 addWidget 一行，
其余逻辑不用动。
"""
import sys

from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtGui import QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QApplication, QComboBox, QHBoxLayout, QLabel, QMainWindow, QPushButton,
    QScrollArea, QSplitter, QStackedWidget, QVBoxLayout, QWidget,
)

from core import abilities, jobs, mcpcfg, searxng, tools
from core.infra import config, store
from core.agent import Agent
from core.phone import PhoneServer, netutil
from core.session import Session
from ui.theme import theme
from ui.shell.controller import Controller
from ui.shell.panels import REGISTRY as PANELS, builtin as panels_builtin
from ui.shell.sidebar import Sidebar
from ui.widgets import chat_view
from ui.widgets.chat_view import ChatView
from ui.widgets.observer import ObserverWindow
from ui.widgets.panel import Panel
from ui.widgets.preview import PreviewPanel
from ui.widgets.top_bar import TopBar
from ui.shell import layout as _layout
from ui.shell.controls import (
    ACCESS_ITEMS, MAX_W, MIN_CENTER_W, RIGHT_INIT, RIGHT_W, THINK_ITEMS,
    _Composer, _ComposerBox, _ColBox, _FitScroll, _tiny,
)
from ui.shell.abilitybar import AbilityMixin
from ui.shell.attach import AttachMixin
from ui.shell.common import CommonMixin
from ui.shell.events import EventsMixin
from ui.shell.modelmenu import ModelMenuMixin
from ui.shell.monitors import MonitorMixin
from ui.shell.notes import NoteMixin
from ui.shell.personabar import PersonaMixin
from ui.shell.probes import ProbesMixin
from ui.shell.rightpane import RightPaneMixin
from ui.shell.runner import RunnerMixin
from ui.shell.settings import SettingsMixin
from ui.shell.sessions import SessionMixin
from ui.shell.status import StatusMixin
from ui.shell.tray import TrayMixin
from ui.shell.worker import AgentWorker

# 界面常量、名字工具与内嵌控件统一在 `ui.shell.controls`，上面已 re-export。
# AgentWorker 留在本模块命名空间：测试用 MW.AgentWorker 替换成假线程。


class MainWindow(CommonMixin, NoteMixin, ProbesMixin, TrayMixin, StatusMixin,
                AbilityMixin, PersonaMixin, MonitorMixin,
                RightPaneMixin, ModelMenuMixin, SettingsMixin, SessionMixin,
                RunnerMixin, AttachMixin, EventsMixin, QMainWindow):
    web_ready = Signal(bool, str)       # 本地搜索预热结果（ok, 说明）
    mcp_ready = Signal(int, list)       # MCP 工具数 + 错误列表
    served_ready = Signal(str, str)     # base_url + 服务端实跑模型的短说明
    models_ready = Signal(str, list)     # 服务商名 + 接口探测到的模型名清单
    job_done = Signal(str, str, str)    # 后台任务有结果：kind / 标题 / 正文
    health_ready = Signal(dict)         # 本地端口的探活结果（见 engine.health）
    ext_ready = Signal(str, dict)       # 外部端点后台探活结果：端点名 + health dict

    def __init__(self):
        super().__init__()
        self.setWindowTitle(f"{config.APP_NAME} v{config.APP_VERSION}")
        self.resize(*self._window_size())

        # 面板清单先备好（幂等）：S7l 起右栏那几页都从注册表取，不再各自 import
        panels_builtin()

        self.cfg = config.load()
        # 插头老配置升一次级（补 owner/sample、health 折成 deps）。幂等：没动过就不写盘，
        # 所以平时开机不会碰 config.json；真升级了才落一次。
        if mcpcfg.migrate(self.cfg):
            config.save(self.cfg)
        self.load_errors = {}
        self._ctx = {}
        # 服务端实跑模型：_build_ui 里就会渲染模型名，所以这两样必须先生好
        self._served = {}               # base_url → "IQ2_XS · 32K · 纯文本"
        self._served_probing = False
        self._health = {}               # 最近一次本地探活结果
        self._health_probing = False
        self._ext_probing = False       # 外部端点后台验活进行中
        self._ext_pending = ""          # 正在验活的端点名（回来核对是否已切走）
        self._probe_models = {}         # 接口探测到的模型名：provider → [名]，手动刷新才填
        self._last_call = None          # 云端灯只能说这个：(成没成, 几点, 为什么)
        self._last_error = ""
        # 右栏这一轮归谁：False=系统可以自己切到预览；True=用户自己点了进度/关了预览，
        # 这一轮不再抢他的视线。每问一句重置一次（见 _send_text）。
        self._preview_pinned = False
        # 计划这块同理：右栏收着时，本轮第一次列出步骤会自己让出地方；让过一次就不再抢
        self._plan_shown = False

        # 上次用的是哪个服务商/模型，一开机就把那档窗口套上（不然会退回全局值）
        _p = config.active(self.cfg)
        config.apply_model_ctx(self.cfg, _p["name"], _p["model"])
        config.apply_model_steps(self.cfg, _p["name"], _p["model"])

        self.apply_config(self.cfg, reload_tools=True)

        # 会话：先载入最近一次，没有就开一个新的
        self._metas = store.list_meta()
        session = Session()
        if self._metas:
            try:
                session = store.load(self._metas[0]["id"])
            except Exception as e:
                print(f"[会话载入失败] {e}")

        self.agent = Agent(self.cfg, lambda ev: None, session=session)
        # 会话即实例（S7c）：桌面这份 Agent 登记进 TurnBroker。之后谁要看
        # 「这条会话是不是有人在写」都问 Broker，不再各自猜。
        try:
            from core.runtime import BROKER
            BROKER.register(session.id, self.agent)
        except Exception as e:  # noqa: BLE001  登记不上只影响串行化提示，不挡启动
            print(f"[TurnBroker] 登记失败：{e}")
        self.ctl = Controller(self.agent)
        self.phone_server = None
        self.phone_url = ""
        try:
            if (self.cfg.get("phone") or {}).get("enabled", False):
                self.phone_server = PhoneServer(self.cfg)
                self.phone_server.start()
                self.phone_url = self.phone_server.page_url()
        except Exception as e:  # noqa: BLE001  手机接入起不来不挡桌面主流程
            self.phone_server = None
            print(f"[手机接入] 启动失败：{e}")
        self.worker = None
        self.auto_worker = None
        self.observer = None
        self.mcp = None

        self.setAcceptDrops(True)       # 文件拖进来就当输入
        self._build_ui()
        QShortcut(QKeySequence("Ctrl+Return"), self, activated=self._send)
        QShortcut(QKeySequence("Ctrl+N"), self, activated=self._new_session)
        QShortcut(QKeySequence("Escape"), self, activated=self._stop)

        try:
            QApplication.instance().styleHints().colorSchemeChanged.connect(
                self._on_scheme_changed
            )
        except AttributeError:
            pass

        # 本地搜索：延后一点、丢到后台线程去探，别让界面等它
        self.web_ready.connect(self._on_web_ready)
        QTimer.singleShot(1200, self._warm_web)

        # 服务端实跑模型：配置里那个名字是"想跑的"，8686 上真跑什么要问它自己
        self.served_ready.connect(self._on_served)
        QTimer.singleShot(1500, self._probe_served)
        self.models_ready.connect(self._on_models_ready)

        # 顶栏那个灯：本地隔 5 秒真探一次端口。云端不探（要花钱），只报上次调用结果
        self.health_ready.connect(self._on_health)
        self.ext_ready.connect(self._on_external_ready)
        self.health_timer = QTimer(self)
        self.health_timer.timeout.connect(self._probe_health)
        self.health_timer.start(5000)
        QTimer.singleShot(900, self._probe_health)

        # MCP：拉 server 进程也要时间，同样丢后台，拉完再刷工具面板
        self.mcp_ready.connect(self._on_mcp_ready)
        QTimer.singleShot(400, self._warm_mcp)

        # 断点续跑：开机先看一眼上次有没有跑了一半的一轮。
        # 等一会儿再查——工具得先注册齐、本地服务也得有时间起来
        QTimer.singleShot(3000, self._pickup_run)
        # 自治任务恢复：只扫未完成任务并提示，不自动续跑（交人确认）
        QTimer.singleShot(3000, self._pickup_autonomous)

        # 后台任务：定时跑流程 / 盯窗口。跑在独立线程，有结果 emit 回来插一条提示
        self.job_done.connect(self._on_job_done)
        self.scheduler = jobs.Scheduler(
            lambda kind, title, text: self.job_done.emit(kind, title, text))
        self.scheduler.start()

        # 任务面板：只在任务表/流程目录真变了才重建，免得每 3 秒闪一下。
        # 模型在对话里建任务、后台跑完改状态，都会让指纹变，面板自己就跟上了
        self._task_stamp = self._task_stamp_now()
        self.task_list.reload()
        self._sync_task_badge()
        self.task_timer = QTimer(self)
        self.task_timer.timeout.connect(self._poll_tasks)
        self.task_timer.start(3000)

        # 托盘驻留：关窗不退出，后台任务继续跑、能弹气泡；真退出走托盘菜单
        self._quitting = False
        self._setup_tray()

    # worker 构造留在本模块：测试用 MW.AgentWorker 打桩假线程，
    # 方法运行时查本模块命名空间才能命中（见 tests/test_attach.py）。
    def _build_worker(self, agent):
        return AgentWorker(agent, self)

    # ---------- 独立观察窗 ----------

    def _open_observer(self) -> None:
        """懒建独立观察窗并抬到前台。隐藏后再开复用同一实例，不重建流水。"""
        if self.observer is None:
            self.observer = ObserverWindow(self)
        act = self._active()
        self.observer.set_model(config.short_model(act.get("model") or ""))
        # 概览的 Token 总消耗每秒跟会话的实时用量刷一次，不等流结束的 USAGE
        self.observer.set_usage_source(self.ctl.session_usage)
        task = self.ctl.runtime_task()
        self.observer.set_title((task or {}).get("title") or "")
        self.observer.show()
        self.observer.raise_()
        self.observer.activateWindow()

    # ---------- 能力页 ----------

    def _capability(self) -> None:
        """开能力页。每次现装一份数据：工具开关在设置里刚改过，这一页就该是新的。

        做成模态：它是一份清点表，看完就关，不留在后台占一块屏幕。
        """
        from ui.views.capability import open_capability
        dlg = open_capability(self)
        self._cap_dlg = dlg                  # 顶上窗口要跟着主窗口走，得留住引用
        dlg.exec()

    # ---------- 观测页 ----------

    def _observe(self) -> None:
        """开观测窗。非模态、常驻复用：要能一边跑一边看。

        每次抬起来都重读一遍账（窗口隐藏期间可能又跑了好几轮），
        但页面是同一个实例，滚动位置、翻过的码都还在。
        """
        win = getattr(self, "observe_win", None)
        if win is None:
            from ui.views.observe import open_observe
            win = open_observe(self)
            self.observe_win = win              # 留住引用：隐藏后再开复用同一实例
        page = getattr(win, "_page", None)
        if page is not None:
            page.reload()
        win.show()
        win.raise_()
        win.activateWindow()

    # ---------- 浏览页 ----------

    def _browser(self) -> None:
        """开浏览页。非模态、常驻复用：要能一边聊一边看它在干什么。

        每次抬起来都重读一遍装机状态（可能刚在设置里装完/卸掉），
        页面本身是同一个实例，地址栏里刚敲的字还在。
        """
        win = getattr(self, "browse_win", None)
        if win is None:
            from ui.views.browser import open_browser
            win = open_browser(self)
            self.browse_win = win
        page = getattr(win, "_page", None)
        if page is not None:
            page.refresh()
        win.show()
        win.raise_()
        win.activateWindow()

    # ---------- 出图页 ----------

    def _imagegen(self) -> None:
        """开自己操作的出图页。非模态、常驻复用。

        它和 AI 那条 `image_generate` 工具是**同一条链路、同一把锁**（core/imagegen.py），
        所以这里正在出一张时，AI 那边会排队；反过来也一样。窗口不冻：
        出图在后台线程里跑，切回去聊天照常（只是大模型这会儿可能被停工了）。
        """
        win = getattr(self, "gen_win", None)
        if win is None:
            from ui.views.imagegen import open_imagegen
            win = open_imagegen(self)
            self.gen_win = win
        page = getattr(win, "_page", None)
        if page is not None:
            page.refresh()
        win.show()
        win.raise_()
        win.activateWindow()

    # ---------- 出视频页 ----------

    def _videogen(self) -> None:
        """开自己操作的出视频页。非模态、常驻复用（13o）。

        跟 AI 那条 `video_generate` 工具**同一条链路、同一把锁**（core/videogen.py），
        也跟出图页抢同一张卡：谁在跑，另一边就排队。
        """
        win = getattr(self, "vid_win", None)
        if win is None:
            from ui.views.videogen import open_videogen
            win = open_videogen(self)
            self.vid_win = win
        page = getattr(win, "_page", None)
        if page is not None:
            page.refresh()
        win.show()
        win.raise_()
        win.activateWindow()

    # ---------- 配置 ----------

    def _window_size(self):
        size = (config.load().get("ui") or {}).get("window") or [1240, 780]
        return int(size[0]), int(size[1])

    def apply_config(self, cfg: dict, reload_tools: bool = False) -> None:
        self.cfg = cfg
        from ui.widgets import tts as _tts
        _voice = cfg.get("voice") or {}
        _tts.set_rate_level(_voice.get("rate", "normal"))
        app = QApplication.instance()
        if app:
            theme.apply(app)
        tools.configure(cfg)
        if reload_tools:
            self.load_errors = tools.load_all()
            for errs in self.load_errors.values():
                for e in errs:
                    print(f"[工具加载失败] {e}")
        self._sync_bar()

    # ---------- 布局 ----------

    def _build_ui(self):
        return _layout.build_ui(self)

    def _build_sidebar(self) -> QWidget:
        return _layout.build_sidebar(self)

    def _build_center(self) -> QWidget:
        return _layout.build_center(self)

    def _sync_bottom_col(self) -> None:
        return _layout.sync_bottom_col(self)

    def _build_bar(self) -> QWidget:
        return _layout.build_bar(self)

    def _build_panels(self) -> QWidget:
        return _layout.build_panels(self)

    def _show_phone(self) -> None:
        """手机连接对话框：二维码 + 地址，同一局域网扫码进入。"""
        from PySide6.QtWidgets import QDialog, QLabel, QPushButton, QVBoxLayout
        from PySide6.QtWidgets import QApplication
        dlg = QDialog(self)
        dlg.setWindowTitle("手机连接")
        lay = QVBoxLayout(dlg)
        url = self.phone_url
        png = netutil.qr_png_bytes(url)
        if png:
            from PySide6.QtGui import QPixmap
            pix = QPixmap()
            pix.loadFromData(png)
            img = QLabel()
            img.setPixmap(pix.scaled(220, 220))
            lay.addWidget(img, alignment=Qt.AlignCenter)
        else:
            lay.addWidget(QLabel("未装 qrcode 库，扫不了码，在手机浏览器手动打开下面地址"))
        link = QLabel(url)
        link.setWordWrap(True)
        lay.addWidget(link)
        note = QLabel("手机和电脑需连同一个 WiFi；地址带令牌，别发给别人")
        note.setWordWrap(True)
        lay.addWidget(note)
        copy = QPushButton("复制地址")
        copy.clicked.connect(lambda: QApplication.clipboard().setText(url))
        lay.addWidget(copy)
        dlg.exec()

    def _ask_close_choice(self) -> str:
        """点 X 时的三选：退出程序 / 系统托盘 / 取消。返回 quit / tray / cancel。"""
        from PySide6.QtWidgets import QMessageBox

        box = QMessageBox(self)
        box.setIcon(QMessageBox.Question)
        box.setWindowTitle("退出 Halm？")
        box.setText("要直接退出程序（连同后台进程一起关掉），还是先缩到系统托盘？")
        b_quit = box.addButton("退出程序", QMessageBox.ButtonRole.AcceptRole)
        b_tray = box.addButton("系统托盘", QMessageBox.ButtonRole.ActionRole)
        b_cancel = box.addButton("取消", QMessageBox.ButtonRole.RejectRole)
        box.setDefaultButton(b_cancel)
        box.exec()
        if box.clickedButton() is b_quit:
            return "quit"
        if box.clickedButton() is b_tray:
            return "tray"
        return "cancel"

    def _close_confirmable(self) -> bool:
        """只有窗口确实对用户可见、且建起了托盘，点 X 才弹三选。

        回归测试里直接构造 MainWindow() 但不 show()，w.close() 是程序内部收口，
        不该弹模态框；真机 main() 会 w.show()，用户点 X 时窗口可见才确认。
        """
        return bool(getattr(self, "tray", None)) and self.isVisible()

    def closeEvent(self, event) -> None:
        # 托盘驻留：真实 GUI 先弹三选（退出 / 托盘 / 取消）；无头测试或无托盘
        # 直接走下面的退出收口，行为与原来一致。
        if not getattr(self, "_quitting", False) and self._close_confirmable():
            choice = self._ask_close_choice()
            if choice == "cancel":
                event.ignore()
                return
            if choice == "tray":
                event.ignore()
                self._hide_monitor()          # 监视窗跟着走，别留在桌面上空转
                self.hide()
                return
            self._quitting = True
        # 关窗前把右栏宽度落一次：拖完 400ms 内就关掉的话，那次拖动本来会丢
        if getattr(self, "_width_timer", None):
            self._width_timer.stop()
        self._remember_width()
        if getattr(self, "_monitor_pos_timer", None):
            self._monitor_pos_timer.stop()
        self._remember_monitor_pos()
        self._hide_monitor()
        if getattr(self, "scheduler", None):
            self.scheduler.stop()
        if self._busy():
            self.ctl.stop()
            if self.worker:
                self.worker.wait(3000)
            if self.auto_worker:
                self.auto_worker.wait(3000)
        # 引擎先关，再关 MCP：引擎占着端口，工具晚一步走才不会撞上「端口还被占着」。
        # 句柄在 EngineHost（进程级单例），这里不收就成孤儿进程占着显存不放。
        try:
            from core.infra.engine.host import EngineHost
            EngineHost.shutdown_if_any()
        except Exception:                 # silent-ok: 退出链路不许被一台引擎拖住
            pass
        if getattr(self, "mcp", None):
            try:
                self.mcp.close()
            except Exception:                 # noqa: BLE001  关窗口别为了它报错
                pass
        if getattr(self, "phone_server", None):
            try:
                self.phone_server.stop()
            except Exception:                 # noqa: BLE001
                pass
        try:
            searxng.stop(self.cfg)
        except Exception:                 # noqa: BLE001  关窗口别为了它报错
            pass
        self._save_session()
        if getattr(self, "tray", None):
            self.tray.hide()
        super().closeEvent(event)

def main():
    from PySide6.QtGui import QIcon
    from PySide6.QtWidgets import QApplication

    app = QApplication(sys.argv)
    app.setStyle("Fusion")

    from ui.shell import i18n

    i18n.install(app)

    # 外观偏好要在建窗之前装进去：窗口构造里那次 theme.apply() 会读它决定配色，
    # 装晚了就先闪一下系统的颜色再跳过去。
    from ui.theme import theme as _theme
    _theme.set_pref((config.load().get("ui") or {}).get("theme") or "auto")

    ico = config.ROOT / "assets" / "icons" / "app.ico"
    if ico.exists():
        app.setWindowIcon(QIcon(str(ico)))

    w = MainWindow()
    w.show()
    sys.exit(app.exec())

