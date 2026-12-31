"""会话管理：新建 / 切换 / 删除、视图重置、会话元数据与侧栏刷新。

换场必须清干净：草稿、附件、提示、预览、上下文账都不跨场留；删除会话只认
data\\artifacts\\<会话id> 这个专用目录，目录外的文件一个不碰。
"""
from PySide6.QtWidgets import QMessageBox

from core import artifacts, personas
from core.infra import store
from core.tools._framework import registry as tools

from ui.shell.controls import _human_size


class SessionMixin:
    def _busy(self) -> bool:
        return ((self.worker and self.worker.isRunning())
                or (self.auto_worker and self.auto_worker.isRunning()))

    def _reset_view(self) -> None:
        self.chat.reset()
        self.plan.clear()
        self.progress_panel.set_badge("")
        self._reset_preview()
        self._reset_input_drafts()
        self._ctx = {}
        # 观察窗是常驻浮窗、实例复用：换场时把上一条自治任务的流水 / 概览 /
        # 计划树一并复位，避免两条任务串在同一个窗里（清画面不清任务账）。
        obs = getattr(self, "observer", None)
        if obs is not None:
            obs.reset_session()

    def _reset_input_drafts(self) -> None:
        """换场时清掉还没发出去的东西：输入草稿、待发附件、控制条提示。

        附件是看得见的待发物，跨会话挂着会被当成这场要发的；半截指令留在
        输入框，下次点发送容易误触发带副作用的工具。文字草稿不跨场保留。
        """
        self._atts = []
        self._render_atts()
        self.input.clear()
        self._clear_note()

    def _reset_preview(self) -> None:
        """右栏回默认态：显示进度、预览清空、这一轮的让位记录也归零。

        会话换了就得清预览：右栏挂着的还是上一场对话的文件，看着像它属于这一场。
        """
        self.preview.clear_reference()
        self._preview_pinned = False
        self._plan_shown = False         # 计划也让位记性归零：下一场有步骤还能再出来
        self._show_progress(manual=False)
        self._sync_plan_badge()

    def _save_session(self) -> None:
        s = self.ctl.session
        # 空会话照旧不落盘，除非里面按开了能力开关——那种「刚开壳就把文档助手按开、
        # 一句话还没说就关掉重开」的情形，不存就等于白按。
        if s.is_empty and not s.title and not getattr(s, "abilities", None):
            return
        try:
            store.save(s)
            self._touch_meta()
        except Exception as e:
            print(f"[会话保存失败] {e}")

    def _touch_meta(self) -> None:
        s = self.ctl.session
        meta = next((m for m in self._metas if m["id"] == s.id), None)
        if meta is None:
            meta = {"id": s.id}
            self._metas.append(meta)
        meta["title"] = s.title or s.make_title()
        meta["updated"] = s.updated
        meta["count"] = len(s.messages)
        self._metas.sort(key=lambda m: m["updated"], reverse=True)

    def _refresh_sidebar(self) -> None:
        s = self.ctl.session
        # 搜索框里有字的时候别把列表冲回全量——用户正在翻旧账，切一场看完了还得接着翻
        q = self.sidebar.search_text()
        if q:
            self._search_sessions(q)
            return
        metas = list(self._metas)
        if s.is_empty and not any(m["id"] == s.id for m in metas):
            metas.insert(0, {"id": s.id, "title": "新会话",
                             "updated": s.updated, "count": 0})
        self.sidebar.set_sessions(metas, s.id)

    def _search_sessions(self, q: str) -> None:
        """按关键词搜历史会话，结果显示在侧栏（标题 + 悬停命中原话）。

        空查询＝还原全量列表；搜不到时侧栏给一句「没找到」，不静默清空。
        """
        if not q:
            self._refresh_sidebar()
            return
        try:
            hits = store.search(q, limit=40)
        except Exception as e:                      # noqa: BLE001
            self.chat.append_error(f"搜索失败：{type(e).__name__}: {e}")
            return
        self.sidebar.set_search_results(hits, q, self.ctl.session_id())

    def _new_session(self):
        if self._busy():
            return
        self._save_session()
        # 能力开关也跟角色走同一条规矩：新会话照上一场那份带过去（S9-7g 改的，
        # 之前是全关）。每开一场都要重勾一遍，这功能就没人用了；而「切回老会话」
        # 仍然是那一场当时自己那份，不会被这次的改动污染。
        from core import abilities
        carry = abilities.normalize(self.ctl.session.abilities)
        self.ctl.new_session()
        # 角色是「我习惯怎么干活」，新会话继承上次那一档，
        # 不逼人每开一场都重选一次（那样这功能三天就没人用了）。
        self.ctl.session.persona = personas.normalize(self.cfg.get("persona"))
        self.ctl.session.abilities = carry
        self._reset_view()
        self._sync_abilities()      # 新会话照上一场那份亮着
        self._sync_persona()        # 角色反过来：沿用上一场，按钮跟着亮到那一档
        self._refresh_sidebar()
        self._refresh_status()

    def _switch_session(self, sid: str) -> None:
        if self._busy() or not sid or sid == self.ctl.session_id():
            return
        self._save_session()
        try:
            s = store.load(sid)
        except Exception as e:
            self.chat.append_error(f"会话载入失败：{e}")
            return
        # 升级前的老会话没有 persona 字段：按全局记住的那档补齐，别让它掉回通用助理
        if not str(s.persona or "").strip():
            s.persona = personas.normalize(self.cfg.get("persona"))
        self.ctl.load_session(s)
        self.chat.render_history(s.messages)
        self.plan.clear()
        self.progress_panel.set_badge("")
        self._reset_preview()
        self._reset_input_drafts()
        self._ctx = {}
        self._sync_abilities()      # 这一场当时按开着哪些能力，按钮要跟着回去
        self._sync_persona()        # 角色也回它自己那份
        self._refresh_sidebar()
        self._refresh_status()

    def _export_session(self, sid: str) -> None:
        """把一场会话导出成 .md，落在工作目录里。

        导出的是**存档里的那份**，不是屏幕上的这份：当前这场先落盘再导，
        否则刚发的最后一句还在内存里，导出来会少一截。
        """
        if not sid:
            return
        if sid == self.ctl.session_id():
            self._save_session()
        try:
            dst = store.export_md(sid, tools.WORK_DIR)
        except Exception as e:                      # noqa: BLE001
            self.chat.append_error(f"导出失败：{type(e).__name__}: {e}")
            return
        size = dst.stat().st_size if dst.exists() else 0
        self.chat.append_artifact(str(dst), dst.name, size, "")
        self.chat.append_notice(f"对话已导出：{dst.name}（{_human_size(size)}）", ok=True)

    def _delete_session(self, sid: str) -> None:
        if self._busy() or not sid:
            return
        meta = next((m for m in self._metas if m["id"] == sid), None)
        title = meta["title"] if meta else sid

        # 这一场生成的东西：只认 data\artifacts\<会话id> 这个目录本身。
        # 规则简单到不会误伤——目录是这场专用的，里面的一律跟着走；
        # 目录外面（工作区、桌面\已处理、另存出去的那份）一个都不碰。
        folder = artifacts.dir_of(sid)
        n, total = artifacts.size_of(folder)

        msg = f"删除「{title}」？\n记录文件会一起删掉，不能撤回。"
        if n:
            msg += (f"\n\n这会真删掉 {n} 个产物（共 {_human_size(total)}）。\n"
                    "另存出去的那份是你的，不会动；你自己放在别处的文件也不动。")
        ok = QMessageBox.question(
            self, "删除会话", msg,
            QMessageBox.Yes | QMessageBox.No, QMessageBox.No,
        )
        if ok != QMessageBox.Yes:
            return

        store.delete(sid)
        if n:
            artifacts.drop_dir(folder)        # 整块清掉，没记进会话的零碎也不留
        self._metas = [m for m in self._metas if m["id"] != sid]
        if sid == self.ctl.session_id():
            self.ctl.new_session()   # 先换内存，免得又被存回去
            self._reset_view()
        self._refresh_sidebar()
        self._refresh_status()
