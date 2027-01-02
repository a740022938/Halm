"""托盘驻留与外送通知：关窗不退出、后台任务继续跑、能弹气泡与提示音。

真退出走托盘菜单（`_quit_app` 置 `_quitting`），其余关窗只是藏窗口。
"""
from PySide6.QtWidgets import QApplication, QMenu, QSystemTrayIcon

from core.infra.home import asset


class TrayMixin:
    def _setup_tray(self) -> None:
        from PySide6.QtGui import QIcon

        self.tray = None
        if not QSystemTrayIcon.isSystemTrayAvailable():
            return
        # 图标在 assets\icons\ 下，不是 assets\ 根——写错过一次，症状是日志里
        # 「QSystemTrayIcon::setVisible: No Icon set」，托盘空着但不报错。
        # 路径必须走 asset()：打包后 assets 被收进 _internal，壳根下没有，
        # 按壳根拼必然落空（1.1.1 打包版实测仍在报这句）。
        ico = asset("assets/icons/app.ico")
        icon = QIcon(str(ico)) if ico.exists() else QIcon()
        if icon.isNull():
            icon = self.windowIcon()        # 兜底：主窗图标（打包态来自 exe 内嵌）
        self.tray = QSystemTrayIcon(icon, self)
        self.tray.setToolTip("Halm · 后台任务在跑")
        menu = QMenu()
        act_show = menu.addAction("显示主窗口")
        act_show.triggered.connect(self._show_from_tray)
        # 主窗收进托盘时，性能窗也得能单独叫出来——它本来就是独立的一块。
        act_perf = menu.addAction("性能监视")
        act_perf.triggered.connect(self._open_monitor)
        act_quit = menu.addAction("退出")
        act_quit.triggered.connect(self._quit_app)
        self.tray.setContextMenu(menu)
        self.tray.activated.connect(self._tray_activated)
        self.tray.show()

    def _tray_activated(self, reason) -> None:
        # 双击（或点托盘图标）把主窗口叫回来
        if reason in (QSystemTrayIcon.DoubleClick, QSystemTrayIcon.Trigger):
            self._show_from_tray()

    def _show_from_tray(self) -> None:
        self.showNormal()
        self.raise_()
        self.activateWindow()

    def _notify_cfg(self) -> dict:
        return self.cfg.get("notify") or {}

    def _push_notification(self, kind: str, title: str, body: str) -> None:
        """外送通道：托盘气泡 + 提示音。核心事件已经进了对话，这里只是兜底提醒。"""
        cfg = self._notify_cfg()
        if self.tray is not None and cfg.get("tray", True):
            icon = (QSystemTrayIcon.Warning if kind == "fail"
                    else QSystemTrayIcon.Information)
            self.tray.showMessage(title, body[:200], icon, 4000)
        if cfg.get("sound", True):
            QApplication.beep()

    def _quit_app(self) -> None:
        self._quitting = True
        self.close()

    def _tell_tray_background(self) -> None:
        """收进托盘时说一句：程序没关，下载器也在跑。

        S10-11 现场：用户看到「Halm 都关了、下载器还在跑」，其实点的是「系统托盘」——
        窗口藏了、进程活着，18787 那台后端本来就该活着。不说这一句，这个误解会一直重复。
        """
        if self.tray is None:
            return
        try:
            self.tray.showMessage(
                "Halm 还在后台",
                "窗口只是收起来了，下载器也跟着在跑。要全关：右键托盘图标 →「退出」。",
                QSystemTrayIcon.Information, 6000)
        except Exception:                   # noqa: BLE001 silent-ok: 气泡弹不出来不该影响收窗
            pass

    # ---------- 壳自身更新（#54） ----------

    def _check_update_once(self) -> None:
        """启动后按配置查一次新版（`update.due()` 判，一天最多一次）。

        自动这条路**只报告不安装**：真装是设置页那颗「下载并安装」，动之前还要用户再点一次
        确认。查的时间戳写回配置，免得一天里每次开窗都问一遍上游。
        """
        from core.infra import config as cfgm, update
        try:
            cfg = getattr(self, "cfg", None) or cfgm.load()
        except Exception:                  # silent-ok: 配置读不出来就别查了，不是这事的地盘
            return
        if not update.due(cfg):
            return

        from PySide6.QtCore import QThread, Signal

        class _Ask(QThread):
            got = Signal(dict)

            def run(self) -> None:         # noqa: D401
                try:
                    self.got.emit(update.check(cfgm.APP_VERSION))
                except Exception as e:     # noqa: BLE001
                    self.got.emit({"ok": False, "error": f"{type(e).__name__}: {e}",
                                   "newer": False})

        self._update_ask = _Ask(self)      # 存住引用：不然线程对象被回收，信号就断了
        self._update_ask.got.connect(self._update_checked)
        self._update_ask.start()

    def _update_checked(self, res: dict) -> None:
        """记下「查过了」，有新版本弹一条气泡。不打断、不弹模态窗。"""
        from core.infra import config as cfgm, update
        import time
        try:
            cfg = cfgm.load()
            up = dict(cfg.get("update") or {})
            up["last_check"] = time.time()
            cfg["update"] = up
            cfgm.save(cfg)
        except Exception:                  # silent-ok: 时间戳写不进去只是下次会再查一遍
            pass
        if res.get("ok") and res.get("newer"):
            self._push_notification(
                "info", f"Halm 有新版 v{res.get('latest')}",
                "设置 → 更新 里能看到体积与说明；装不装你定")
