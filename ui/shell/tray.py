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
