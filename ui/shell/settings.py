"""设置弹窗、工具开关、MCP 重连。

设置对话框确认后回写配置、套窗口、重配工具；插头清单动过才重连 MCP，
省得白拉进程。工具全开/全关一次写盘，不走单条反复 configure。
"""
from PySide6.QtWidgets import QDialog, QMessageBox

from core import tools
from core.infra import config
from ui.dialogs.settings import SettingsDialog
from ui.widgets import kit


class SettingsMixin:
    def _settings(self):
        self._open_settings()

    def _mcp_manage(self):
        """左栏「插头」直达：开设置并跳到插头页（tab 2）。"""
        self._open_settings(tab=2)

    def _open_settings(self, tab: int | None = None):
        dlg = SettingsDialog(self.cfg, self,
                             on_tool_toggle=self._on_tool_toggle,
                             on_tool_bulk=self._on_tools_bulk)
        # 存储页那两颗「重置」自己只做到「备份 + 挂号」——重置完怎么收摊是壳的活
        # （关窗、落盘、停引擎、停手机服务），所以由主窗口接信号，不在对话框里
        # 自作主张地关进程。S8-7。
        dlg.storage_page.reset_settings.connect(lambda: self._reset_settings(dlg))
        dlg.storage_page.factory_reset.connect(lambda: self._factory_reset(dlg))
        if tab is not None:
            dlg.tabs.setCurrentIndex(tab)
        if kit.exec_modal(dlg) == QDialog.Accepted:
            self.cfg.update(dlg.values())
            self._save_cfg()
            self.apply_config(self.cfg)      # 里头已经 tools.configure(cfg)
            self.ctl.sync_cfg(self.cfg)
            # 同一份 cfg 刚配过工具与权限（S8-6 / 待修 #1）：这里只补「窗口 + 估算比例
            # 按新模型重取」，别再把 configure 跑第二遍——它认的四样东西（分档停用清单、
            # web、权限根、调度超时）都不是本方法会改的，配第二遍纯属白跑。
            self._after_switch(reconfigure=False)
            self._refresh_status()
            if getattr(dlg, "mcp_changed", False):   # 插头清单动过才重连，省得白拉进程
                self._reload_mcp()

    def _reset_settings(self, dlg) -> None:
        """只重置设置：会话、附件、登录态全留着。

        重置完直接把对话框关掉（reject），因为这一下等于「所有设置作废」——
        用户在这窗口里改的别的东西已经没意义，再走一遍「保存」反而把旧值写回去。
        """
        from core import factory
        r = factory.reset_settings()
        dlg.reject()
        if not r.get("ok"):
            QMessageBox.warning(self, "没完全清掉",
                               (r.get("why") or "有文件删不掉") +
                               "\n\n原配置备份在：\n" + (r.get("backup") or "（没备成）"))
            return
        QMessageBox.information(
            self, "已恢复默认设置",
            "设置已经回到刚装上时的样子。\n\n"
            f"原来的配置备份在：\n{r.get('backup') or '（没备成）'}\n\n"
            "重开这个程序后全部生效。")

    def _factory_reset(self, dlg) -> None:
        """备份与挂号已经在存储页做完了，这里只负责把壳好好收摊。

        走正常 closeEvent（停引擎、停手机服务、落配置），不 os._exit 硬跳——
        但把 `_quitting` 先立起来：这是用户已经决议的退出，不该再问「退出 / 托盘 / 取消」。
        """
        dlg.reject()
        self._quitting = True
        self._factory_resetting = True
        QMessageBox.information(
            self, "准备重启",
            "出厂重置已经安排好了。\n\n"
            "这个程序马上会关。下次打开时，它会先把会话、附件、浏览器登录态、"
            "下载历史和设置全清掉，然后以全新的状态起来——那一步会在界面出现之前"
            "做完，你不会看到旧的东西一闪而过。")
        self.close()

    def _reload_mcp(self):
        old = getattr(self, "mcp", None)
        self.mcp = None
        if old:
            try:
                old.close()
            except Exception:               # noqa: BLE001
                pass
        # 先把上一轮的 MCP 工具摘掉，删掉的 server 不能留影子
        for name in [n for n, t in list(tools.REGISTRY.items())
                     if t.group.startswith("mcp:")]:
            tools.REGISTRY.pop(name, None)
        self._refresh_status()
        self._warm_mcp()

    def _on_tool_toggle(self, name: str, enabled: bool) -> None:
        disabled = set(config.tool_switch(self.cfg))
        if enabled:
            disabled.discard(name)
        else:
            disabled.add(name)
        config.set_tool_switch(self.cfg, disabled)
        self._save_cfg()
        tools.configure(self.cfg)
        self._refresh_status()

    def _on_tools_bulk(self, disabled) -> None:
        """全开 / 全关：一次写盘。

        走单个 _on_tool_toggle 会写四十多次 config.json——机械盘上能卡半秒，
        而且每写一次都要重新 configure 一遍。
        """
        config.set_tool_switch(self.cfg, set(disabled))
        self._save_cfg()
        tools.configure(self.cfg)
        self._refresh_status()
