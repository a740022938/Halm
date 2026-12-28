"""性能监视窗的入口、落位与位置记忆。

窗口本身只负责画（`ui/widgets/monitor.py`），这里管三件事：从哪开、第一次开在哪、
挪过之后记住哪儿——和右栏宽度那条一样的口径（`ui/shell/rightpane.py::_remember_width`）。

入口有两个：顶栏那颗「性能」，以及托盘菜单（主窗收进托盘时也能叫出来）。
"""
from PySide6.QtCore import QTimer

MARGIN = 18          # 首次出现时离主窗右下角的距离
POS_LAG_MS = 400     # 拖动停下再写盘：拖的过程中每像素写一次 config.json 太浪费


class MonitorMixin:
    # ---------- 入口 ----------

    def _open_monitor(self) -> None:
        from ui.widgets.monitor import MonitorWindow

        win = getattr(self, "_monitor", None)
        if win is None:
            win = MonitorWindow(parent=self)
            self._monitor = win
            win.moved.connect(self._monitor_moved)
            pos = (self.cfg.get("ui") or {}).get("monitor_pos")
            if isinstance(pos, (list, tuple)) and len(pos) == 2:
                try:
                    win.move(int(pos[0]), int(pos[1]))
                except (TypeError, ValueError):
                    win.move(self._monitor_spot(win))
            else:
                win.move(self._monitor_spot(win))
        # 标题栏是系统画的，QSS 够不着——深色主题下顶一根白条比什么都跳
        from ui.theme import theme
        theme.dark_titlebar(win, theme.scheme() == "dark")
        win.show()
        win.raise_()
        win.activateWindow()

    # ---------- 落位 ----------

    def _monitor_spot(self, win):
        """第一次开：贴主窗右下角内侧（不遮住输入框上方的对话），
        主窗不在（收进托盘 / 最小化）就落屏幕右下。"""
        from PySide6.QtGui import QGuiApplication

        geo = win.frameGeometry()
        w, h = geo.width(), geo.height()
        if self.isVisible():
            fg = self.frameGeometry()
            x = fg.right() - w - MARGIN
            y = fg.bottom() - h - MARGIN
        else:
            scr = QGuiApplication.primaryScreen().availableGeometry()
            x = scr.right() - w - MARGIN
            y = scr.bottom() - h - MARGIN
        scr = QGuiApplication.screenAt(self.frameGeometry().center()) \
            or QGuiApplication.primaryScreen()
        avail = scr.availableGeometry()
        x = max(avail.left() + 8, min(x, avail.right() - w - 8))
        y = max(avail.top() + 8, min(y, avail.bottom() - h - 8))
        from PySide6.QtCore import QPoint
        return QPoint(x, y)

    # ---------- 收口 ----------

    def _hide_monitor(self) -> None:
        """壳收进托盘 / 退出时把监视窗一并收掉。

        它是独立顶窗，不挂在主窗的显隐上；主窗一 hide，它会孤零零留在桌面上，
        timer 还在跑——「不开就不采」这条就破了。这里跟着收。
        """
        win = getattr(self, "_monitor", None)
        if win is not None and win.isVisible():
            win.hide()

    # ---------- 记位置 ----------

    def _monitor_moved(self) -> None:
        timer = getattr(self, "_monitor_pos_timer", None)
        if timer is None:
            timer = QTimer(self)
            timer.setSingleShot(True)
            timer.setInterval(POS_LAG_MS)
            timer.timeout.connect(self._remember_monitor_pos)
            self._monitor_pos_timer = timer
        timer.start()

    def _remember_monitor_pos(self) -> None:
        win = getattr(self, "_monitor", None)
        if win is None:
            return
        try:
            p = win.pos()
        except RuntimeError:      # silent-ok: 窗口已经在拆（关壳时的兜底调用），没位置可记
            return
        pos = [int(p.x()), int(p.y())]
        ui = self.cfg.setdefault("ui", {})
        if ui.get("monitor_pos") == pos:
            return
        ui["monitor_pos"] = pos
        self._save_cfg(quiet=True)
