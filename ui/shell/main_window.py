"""主窗口：三栏布局（导航 / 工作区 / 面板区），只做组装与事件分发。

右侧四个面板可折叠、可增删——加功能面板时在这里 addWidget 一行，
其余逻辑不用动。
"""
import os
import sys

from PySide6.QtCore import QTimer, Signal
from PySide6.QtGui import QKeySequence, QShortcut
from PySide6.QtWidgets import QApplication, QMainWindow, QWidget

from core import jobs, mcpcfg, searxng, tools
from core.infra import config, store
from core.infra.home import asset
from core.agent import Agent
from core.phone import PhoneServer
from core.session import Session
from ui.theme import theme
from ui.widgets import kit
from ui.shell.controller import Controller
from ui.shell.panels import builtin as panels_builtin
from ui.shell import layout as _layout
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

# 界面常量、名字工具与内嵌控件要用就 `from ui.shell.controls import ...` 直取，
# 本模块不再转手——S7n-4 撤掉了原先的 re-export，测试也改成从真家拿。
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

        # 显卡「起来了没有」（S8-6 / 待修 #2）：掉到 code 10 时顶栏说一句「重启一次机器」，
        # 别让人去控制台读 CUDA 的 no CUDA-capable device 再猜是驱动坏了还是自己写错了
        QTimer.singleShot(2000, self._check_gpu)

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
        # 壳自身更新（#54）：启动 6 秒后按配置查一次（一天一次，只报告不安装）。放这么晚
        # 是因为前面几秒在扫盘/探活，别跟它们抢；查不动就下次再说，弹任何窗都是打扰。
        QTimer.singleShot(6000, self._check_update_once)

    # worker 构造留在本模块：测试用 MW.AgentWorker 打桩假线程，
    # 方法运行时查本模块命名空间才能命中（见 tests/test_attach.py）。
    def _build_worker(self, agent):
        return AgentWorker(agent, self)

    # ---------- 独立观察窗 ----------

    def _open_observer(self) -> None:
        """开独立观察窗（S7n-3：懒建/复用/喂实况的细节归 `ui.widgets.observer`）。"""
        from ui.widgets.observer import show_observer
        return show_observer(self)

    # ---------- 能力页 ----------

    def _capability(self) -> None:
        """开能力页（S7n-3：模态 + 现装数据 + 留引用的细节归 `ui.views.capability`）。"""
        from ui.views.capability import show_capability
        return show_capability(self)

    # ---------- 观测页 ----------

    def _observe(self) -> None:
        """开观测窗（S7n-3：懒建/复用/重读的细节归 `ui.views.observe`）。"""
        from ui.views.observe import show_observe
        return show_observe(self)

    # ---------- 浏览页 ----------

    def _browser(self) -> None:
        """开浏览页（S7n-3：懒建/复用/重读装机状态的细节归 `ui.views.browser`）。"""
        from ui.views.browser import show_browser
        return show_browser(self)

    # ---------- 出图页 ----------

    def _imagegen(self) -> None:
        """开出图页（S7n-3：懒建/复用/刷新的细节归 `ui.views.imagegen`）。"""
        from ui.views.imagegen import show_imagegen
        return show_imagegen(self)

    # ---------- 出视频页 ----------

    def _videogen(self) -> None:
        """开出视频页（S7n-3：懒建/复用/刷新的细节归 `ui.views.videogen`）。"""
        from ui.views.videogen import show_videogen
        return show_videogen(self)

    # ---------- 下载页 ----------

    def _downloads(self) -> None:
        """开下载页（懒建/复用/轮询的细节归 `ui.views.downloads`）。"""
        from ui.views.downloads import show_downloads
        return show_downloads(self)

    # ---------- 配置 ----------

    def _window_size(self):
        size = (config.load().get("ui") or {}).get("window") or [1240, 780]
        return int(size[0]), int(size[1])

    def _check_gpu(self) -> None:
        """起壳后探一次显卡；不对就在顶栏挂一句人话（S8-6 / 待修 #2）。

        只问 nvml 的返回码（微秒级、不起子进程）——起 `nvidia-smi` 要 60～100ms，
        还会把卡从低功耗叫醒，启动阶段不该干这事。

        三种情况什么都不说：读得到卡、这台机器根本没有 N 卡（no_driver，重启一百次
        也还是没有）、探测本身抛错。**只有 code 10（驱动装了但没加载）和卡掉了
        （GPU is lost）这两档才亮**——那两档是「你什么都跑不动，而且不是你的错」。
        """
        try:
            from core import metrics
            advice = metrics.gpu_advice()
        except Exception:                  # noqa: BLE001  silent-ok: 探不了就当没这回事，起壳要紧
            return
        if advice:
            self.topbar.set_warn(advice["short"], advice["detail"])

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
        """手机连接对话框（S7n-3：二维码/地址/复制那屏归 `ui.dialogs.phone`）。"""
        from ui.dialogs.phone import show_phone
        return show_phone(self)

    def _ask_close_choice(self) -> str:
        """点 X 时的确认：有托盘三选（退出 / 托盘 / 取消），没托盘两选（退出 / 取消）。

        托盘只是「多一个去向」，不该决定「要不要确认」。虚拟机里托盘常起不来，
        若因为没有托盘就把确认一起省掉，点 X 会直接退、连句提示都没有（1.1.4 现场）。
        """
        from PySide6.QtWidgets import QMessageBox

        box = QMessageBox(self)
        box.setIcon(QMessageBox.Question)
        box.setWindowTitle("退出 Halm？")
        has_tray = bool(getattr(self, "tray", None))
        box.setText("要直接退出程序（连同下载器、引擎这些后台进程一起关掉），还是先缩到系统托盘？"
                    if has_tray else "要退出程序吗？退出会连同后台引擎一起关掉。")
        b_quit = box.addButton("退出并关后台", QMessageBox.ButtonRole.AcceptRole)
        b_tray = (box.addButton("缩到托盘（接着跑）", QMessageBox.ButtonRole.ActionRole)
                  if has_tray else None)
        b_cancel = box.addButton("取消", QMessageBox.ButtonRole.RejectRole)
        box.setDefaultButton(b_cancel)
        kit.exec_modal(box)
        if box.clickedButton() is b_quit:
            return "quit"
        if b_tray is not None and box.clickedButton() is b_tray:
            return "tray"
        return "cancel"

    def _close_confirmable(self) -> bool:
        """窗口对用户可见就弹确认；托盘只是「多一个去向」，不再参与这道门槛。

        回归测试里直接构造 MainWindow() 但不 show()，w.close() 是程序内部收口，
        不该弹模态框；真机 main() 会 w.show()，用户点 X 时窗口可见才确认。

        `HALM_NO_CLOSE_ASK=1` 是给回归脚本用的：有些界面测试会真 show 窗、跑完再
        `w.close()`，而那时没有人能点一颗模态框——确认框一弹就把那支挂在模态循环里
        等超时（`test_abilitybar` 就是这么卡住的）。设了它就一律不弹；真机不设。
        """
        if os.environ.get("HALM_NO_CLOSE_ASK"):      # 回归/脚本：没有手指能点按钮
            return False
        return self.isVisible()

    def _close_children(self) -> None:
        """退出前把还开着的子窗、以及它们手里还跑着的线程收一下（S8-1 待修 #8）。

        不通知它们的后果不是「崩框」——`app.py` 末尾那句 `os._exit` 兜着，用户
        看不到崩溃；丢的是**优雅**：装引擎、下载、扫目录这些线程被整个进程砍在
        半截，下次开页看到的是「装到 61% 停在那儿」。所以这里分两路找：
        先按名字叫有 `shutdown()` 的窗收工，再兜底扫一遍还在跑的 QThread
        （有的页把线程塞在面板里、自己没写 shutdown）。**超时的只留痕，不强杀。**
        """
        from PySide6.QtCore import QThread
        from PySide6.QtWidgets import QApplication, QWidget
        from core.infra import logging as runlog

        seen: list = []
        for name in ("observe_win", "observer", "browse_win", "gen_win",
                     "vid_win", "_cap_dlg"):
            w = getattr(self, name, None)
            if w is not None:
                seen.append(w)
        # 兜底两路：主窗的全部后代（引擎中心这类框的 parent 是面板，`topLevelWidgets`
        # 看不到它）+ 没有 parent 的顶层窗（以 None 为 parent 弹出的框）。
        try:
            seen.extend(self.findChildren(QWidget))
            seen.extend(QApplication.topLevelWidgets())
        except Exception:                 # silent-ok: 拿不到控件树就只剩按名字那一路，退出不许被它挡
            pass
        done: set = set()
        for w in seen:
            if w is None or w is self or id(w) in done:
                continue
            done.add(id(w))
            fn = getattr(w, "shutdown", None)
            if not callable(fn):
                continue
            try:
                fn()
            except Exception as e:        # noqa: BLE001  一个窗收工失败不许挡住别的窗
                runlog.log(f"[退出] 子窗收工失败（忽略）：{type(w).__name__} · "
                           f"{type(e).__name__}: {e}")
        for t in self.findChildren(QThread):
            if not t.isRunning():
                continue
            try:
                t.requestInterruption()   # 认它的线程先自己收；不认的下面 wait 兜一段
                if not t.wait(1200):
                    runlog.log(f"[退出] 线程没收住：{type(t).__name__}，交给硬退")
            except Exception as e:        # noqa: BLE001
                runlog.log(f"[退出] 线程收尾出错（忽略）：{type(t).__name__}: {e}")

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
                # 「Halm 关了、下载器还在跑」十有八九是这一步：窗口藏了、进程还活着。
                # 给一条气泡把话说清楚（S10-11），不然用户只能靠猜。
                try:
                    self._tell_tray_background()
                except Exception as e:        # noqa: BLE001  收窗不许被气泡拖住
                    print(f"[退出] 托盘提示没弹出来（忽略）：{type(e).__name__}: {e}")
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
        # 子窗先自己收工，再关引擎：它们的线程正在探活/扫盘/装引擎，引擎先关会与
        # 它们打架；而不管它们，末尾那句 os._exit 会把线程砍在半截（S8-1 待修 #8）。
        self._close_children()
        # 引擎先关，再关 MCP：引擎占着端口，工具晚一步走才不会撞上「端口还被占着」。
        # 句柄在 EngineHost（进程级单例），这里不收就成孤儿进程占着显存不放。
        try:
            from core.infra.engine.host import EngineHost
            EngineHost.shutdown_if_any()
        except Exception:                 # silent-ok: 退出链路不许被一台引擎拖住
            pass
        # 内存句柄关完了，但上一次留下的孤儿（壳崩过、或 CTRL_BREAK 15 秒没等到）还占着
        # 显存与端口。按同一套温柔序（break → terminate → kill）补带走；账上没有的进程
        # 一律不碰——那不是 Halm 起的，Halm 无权关（#53）。
        try:
            from core.infra.engine import reap
            left = reap.sweep()
            if left:
                runlog.log("[退出] 补带走在场引擎："
                           + "，".join(f"{d['name']}(pid {d['pid']}·{d['how']})"
                                       for d in left))
        except Exception:                 # noqa: BLE001  关窗口别为了它报错
            pass
        if getattr(self, "mcp", None):
            try:
                self.mcp.close()
            except Exception:                 # noqa: BLE001  关窗口别为了它报错
                pass
        # 下载器后端是自己拉起来的独立进程，壳退出不带走它就会留下「Halm 关了，
        # 下载器还在跑、18787 还被占着」（S10-6 用户现场）。它收不掉也不许挡退出。
        try:
            from core.infra import logging as runlog
            from core import freedl as _freedl
            ok, why = _freedl.stop()
            if not ok:
                runlog.log(f"[退出] 下载器后端没收掉：{why}")
            elif why:
                runlog.log(f"[退出] {why}")
        except Exception as e:            # noqa: BLE001  退出链路不许被它拖住
            print(f"[退出] 收下载器后端出错（忽略）：{type(e).__name__}: {e}")
        if getattr(self, "phone_server", None):
            try:
                self.phone_server.stop()
            except Exception:                 # noqa: BLE001
                pass
        try:
            searxng.stop(self.cfg)
        except Exception:                 # noqa: BLE001  关窗口别为了它报错
            pass
        # 出厂重置要退的这一下别再把会话写回盘：那份马上就会被清掉，
        # 写了等于给「新机器」多塞一条旧记录。（S8-7）
        if not getattr(self, "_factory_resetting", False):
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

    # 走 asset()：打包后 assets 在 _internal 里，按壳根拼会落空（#36）
    ico = asset("assets/icons/app.ico")
    if ico.exists():
        app.setWindowIcon(QIcon(str(ico)))

    w = MainWindow()
    w.show()

    # 装完第一次启动：安装时勾了、机器上还没有的组件，提醒一次（同一批只响一次）。
    # 延迟 1.2 秒，先让首屏画完——一句提示抢在窗口前面，看着像卡住。
    from PySide6.QtCore import QTimer
    QTimer.singleShot(1200, lambda: _announce_missing_components(w))

    sys.exit(app.exec())


def _announce_missing_components(win) -> None:
    """「安装时勾了、但没就位」的外送提醒：走托盘气泡，无托盘的环境自动跳过。

    **只响一次**：账记在 data/.components-notified.json，同一批重装不会再烦第二次；
    出现新的缺件 id 才会再响。真正的装法仍在引擎中心——这里只负责让人知道有这回事。
    """
    try:
        from core import componsetup as cs
        lack = cs.should_notify()
    except Exception:      # noqa: BLE001 silent-ok: 提示层坏了不许挡住启动
        return
    if not lack:
        return
    names = "、".join(str(m["label"]) for m in lack)
    mb = sum(int(m["size_mb"] or 0) for m in lack)
    try:
        win._push_notification(
            "info", "安装时勾选的组件还没就位",
            f"{names}（约 {mb} MB）。装法：引擎中心 → 对应那张卡。")
    except Exception:      # noqa: BLE001 silent-ok: 没有托盘（远程会话）就当没这回事
        pass
    try:
        cs.mark_notified([m["id"] for m in lack])
    except Exception:      # noqa: BLE001 silent-ok: 记不上就下次再提一次
        pass

