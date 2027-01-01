"""发送与执行线程、重发/编辑、停止收尾、输入自增高，以及自治长程任务。

执行线程跑 agent.run()；发新消息和断点续跑共用 `_spawn_worker`。自治任务是
独立会话，规划→验收→回炉直到收工，跑在独立的 AutonomousWorker 上。
"""
import time

from PySide6.QtGui import QTextCursor

from core import attach
from core.infra import journal, store
from core.autonomous import task as auto_task
from core.infra.logging import log
from core.session import Session

from ui.dialogs.auto_accept import ask_acceptance
from ui.dialogs.auto_new import ask_goal
from ui.dialogs.auto_pick import confirm_resume, pick_task
from ui.shell.autonomous_worker import AutonomousWorker


class RunnerMixin:
    # ---------- 自治长程任务 ----------

    def _start_autonomous(self):
        """左侧入口：有未完成任务时先选「继续 / 删除 / 新建」，否则直接开新任务。"""
        if self._busy():
            return
        if auto_task.list_active():
            action, tid = pick_task(auto_task.list_active, self._delete_autonomous, self)
            if action == "resume":
                self._resume_autonomous(tid)
                return
            if action == "delete":
                return                      # 删完停在原处：列表还在窗里，人自己再点
            if action != "new":
                return                      # 取消
        self._open_new_autonomous()

    def _delete_autonomous(self, tid: str) -> None:
        """删除一条自治任务账并刷新面板 / 侧边栏 / 状态栏。"""
        self.ctl.delete_autonomous(tid)
        self.auto_panel.update_task(self.ctl.runtime_task())
        # 账已不存在：计划步骤与进度徽标不能接着挂着上一条旧任务的残留。
        self.plan.clear()
        self.progress_panel.set_badge("")
        self._save_session()
        self._refresh_sidebar()
        self._refresh_status()
        self.status.setText("自治任务已删除")

    def _on_panel_delete_auto(self) -> None:
        """面板「停止并删除」按钮：作用于当前加载的那条自治任务。"""
        task = self.ctl.runtime_task()
        if task and task.get("id"):
            self._delete_autonomous(task["id"])

    def _open_new_autonomous(self):
        """开一个独立自治会话，自动规划→验收→回炉直到收工。"""
        goal = ask_goal(self)
        if not goal:
            return

        self._save_session()
        sess = Session()
        sess.mode = "autonomous"
        self.ctl.load_session(sess)
        self._last_error = ""

        rt = self.ctl.start_autonomous(goal, sess.id)
        self._start_auto_worker(rt)
        self._reset_view()
        self.auto_panel_box.show()
        self.auto_panel_box.set_expanded(True)
        self.auto_panel.update_task(self.ctl.runtime_task())
        self._refresh_sidebar()
        self._refresh_status()
        self.status.setText("自治任务已启动 · 规划中")
        self._open_observer()

    def _resume_autonomous(self, tid: str) -> None:
        """从存盘账恢复一条未完成任务（4.1）。

        先按 session_id 找回原会话（找不回开新会话兜底），装账 + 现场核对，
        弹核对结果交人确认；确认后才起线程，不自动重发初始目标。
        """
        if self._busy():
            return
        try:
            saved = auto_task.load(tid)
        except Exception as e:                    # noqa: BLE001
            self.chat.append_error(f"任务载入失败：{e}")
            return

        sid = saved.get("session_id") or ""
        sess = None
        if sid:
            try:
                sess = store.load(sid)
            except Exception:                    # noqa: BLE001
                sess = None
        if sess is None:
            sess = Session()
        self._save_session()
        self.ctl.load_session(sess)
        self._last_error = ""

        try:
            rt = self.ctl.resume_autonomous(tid)
        except Exception as e:                    # noqa: BLE001
            # controller 层二次装账 / 终态 / 非法 id / 坏账抛异常：友好回落，
            # 不起线程、不挂半成品 Runtime；账仍留面板，下次可再进来。
            self.ctl.runtime = None
            self.chat.append_error(f"任务恢复失败：{e}")
            self.auto_panel_box.show()
            self.auto_panel.update_task(saved)
            self._refresh_sidebar()
            self._refresh_status()
            self.status.setText("自治任务恢复失败 · 未推进")
            return

        task = rt.task
        chk = rt.resume_check or {}

        if not confirm_resume(task, chk, self):
            # 取消：留账在面板，不起线程；下次点自治任务还能再进来。
            self.auto_panel_box.show()
            self.auto_panel.update_task(task)
            self._sync_plan_from_task(task)
            self._refresh_sidebar()
            self._refresh_status()
            self.status.setText("自治任务已挂起 · 未推进")
            return

        self._start_auto_worker(rt)
        self._reset_view()
        self.auto_panel_box.show()
        self.auto_panel_box.set_expanded(True)
        self.auto_panel.update_task(task)
        self._sync_plan_from_task(task)
        self._refresh_sidebar()
        self._refresh_status()
        self.status.setText("自治任务已恢复 · 接着推进")
        self._open_observer()
        # 规划轮事件不重发：从任务账回填观察窗计划树，状态取执行轮回写后的最新值。
        self.observer.set_plan(task.get("plan") or [])

    def _start_auto_worker(self, rt) -> None:
        """把自治运行时挂上后台线程并接好事件信号（新建 / 恢复共用）。"""
        self.auto_worker = AutonomousWorker(rt, self)
        rt.emit = self.auto_worker.event.emit
        # 过程事件（思考 / 工具步 / 正文 / 产物）走的是 agent.emit，不是 rt.emit。
        # 这里必须把 agent.emit 也接到本线程信号，否则它落到旧普通 worker 的
        # 信号（已 finished 断连），主区和观察窗都收不到自治轮的过程流水。
        self.agent.emit = self.auto_worker.event.emit
        self.auto_worker.event.connect(self._on_event)
        self.auto_worker.finished_task.connect(self._on_auto_finished)
        self.auto_worker.start()

    def _ask_acceptance(self) -> None:
        """规划结束、等用户确认验收标准。确认后沿用，回炉不放宽。"""
        if not self.ctl.runtime:
            return
        task = self.ctl.runtime_task() or {}
        acceptance = ask_acceptance(task, self)
        if not acceptance:
            # 取消：不硬跑，拦在这一步交人（跟改版前的口径一致）
            self.ctl.stop_autonomous()
            return
        self.ctl.confirm_acceptance(acceptance)
        self.auto_panel.update_task(self.ctl.runtime_task())
        # 确认后重启线程跑执行轮
        if self.auto_worker and not self.auto_worker.isRunning():
            self.auto_worker.start()

    def _on_auto_finished(self, tid: str) -> None:
        task = self.ctl.runtime_task()
        if not task:
            return
        self.auto_panel.update_task(task)
        self._save_session()
        self._refresh_sidebar()
        self._refresh_status()
        if task["state"] in auto_task.TERMINAL:
            # 收尾口径和普通一轮一致：记上次调用结果、清错误标记与顶栏步骤行
            self._on_finished()
            self.status.setText(f"自治任务 · {task['state']}")
            self._push_notification("auto", "自治任务结束",
                                    task.get("result", {}).get("summary") or task["state"])

    # ---------- 发送 / 执行线程 ----------

    def ask_about_job(self, text: str) -> None:
        """失败提示上点了「让它查这个错」——把整理好的那段话直接发给它。

        为什么不是自动发：自动发等于「跑挂一次就烧一次 token、还替你决定要它插手」。
        由人点一下才发生，这才是「监控」和「自己动手」的分界线。
        """
        body = str(text or "").strip()
        if not body:
            return
        if self._busy():
            self.chat.append_notice("正在忙，等这一轮说完再点。", ok=False)
            return
        self._send_text(body)

    def _send(self):
        if self._busy():
            # 忙的时候静默吞字最难受：人以为发丢了，连按几次还是没反应。
            # 说一句，并指明在哪能打断（输入框那颗钮此刻就是「停止」）。
            self.chat.append_notice("还在跑，等这一轮收工再发；想打断点 ■ 停止", ok=False)
            return
        text = self.input.toPlainText().strip()
        # 复制文件地址粘贴进来的图片路径，在这里抽成附件；抽不走的留在正文
        text, path_atts = attach.extract_attached(text)
        if not text and not self._atts and not path_atts:  # 光贴一张图不发字也算数
            return

        # 云端没 Key：干脆不发。发出去就是 401，白烧一轮上下文，屏幕上还留
        # 一条"我说了它没答"的残局。输入框原样留着，填完 Key 回来直接按发送。
        act = self._active()
        if not self._is_local(act) and not str(act.get("api_key") or "").strip():
            self._note(f"{act['label']} 还没填 API Key · 文字先给你留着，填完直接发")
            self._settings()
            return

        self._probe_served()                 # 开工前对一次账：8686 上现在是谁

        self.input.clear()
        atts = list(self._atts) + path_atts
        self._atts = []
        self._render_atts()
        self._send_text(text, atts)

    def _send_text(self, text: str, images: list = None) -> None:
        self.chat.append_user(text, images)

        # 新一轮开始：右栏的让位重新交给系统决定（上一轮他手动回进度的记性到此为止）
        self._preview_pinned = False
        self._plan_shown = False         # 计划那块也一样：新一轮有步骤，右栏可以再让一次
        # 上一轮的错别带到这一轮的状态灯：报错收尾没发结束事件，错误标记会留着
        self._last_error = ""
        self.ctl.send(text, images)
        self._save_session()        # 先落盘，模型那边挂了提问也不丢
        self._spawn_worker()

    def _spawn_worker(self) -> None:
        """起一个执行线程跑 agent.run()。发新消息和断点续跑共用这一段。"""
        self.worker = self._build_worker(self.agent)
        self.agent.emit = self.worker.event.emit
        self.worker.event.connect(self._on_event)
        self.worker.finished.connect(self._on_finished)
        self.worker.start()

        self._set_busy_ui(True)
        # 底栏从这一刻开始走秒表（#45）：模型在预填充、在想，界面必须看得出它活着。
        self._set_activity("thinking")

    def _on_run_btn(self) -> None:
        """一颗按钮两种意思：空闲是「发送」，跑起来是「停止」。

        拆成两个常驻按钮，等于一半时间摆着个灰的，还白占输入框右边。
        """
        if self._busy():
            self._stop()
        else:
            self._send()

    def _set_busy_ui(self, on: bool) -> None:
        """「在跑」这件事只在这一处改：按钮文字/颜色、顶栏的停止按钮。"""
        if not hasattr(self, "run_btn"):
            return
        self.run_btn.setText("■" if on else "↑")
        self.run_btn.setToolTip("停止（正在跑）" if on else "发送（Enter / Ctrl+Enter）")
        self.run_btn.setAccessibleName("停止" if on else "发送")
        self.run_btn.setProperty("mode", "stop" if on else "send")
        self.run_btn.style().unpolish(self.run_btn)
        self.run_btn.style().polish(self.run_btn)
        if hasattr(self, "topbar"):
            self.topbar.set_busy(on)

    def _pickup_run(self) -> None:
        """开机时看看有没有没跑完的一轮，有就接着跑。

        这是"能放手"的那一半：夜里跑长任务，程序被关掉/崩了/机器睡了，
        第二天打开它自己接着干，而不是让你重发一遍——重发一遍对
        run_shell 这类有副作用的工具是有风险的（删两次、发两遍）。
        """
        if self._busy():
            return
        if not (self.cfg.get("resume_auto", True)):
            return
        rec = journal.load(self.ctl.session_id())
        if not journal.usable(rec, self.ctl.session):
            journal.clear(self.ctl.session_id())     # 对不上就扔掉，别拿旧账套新问题
            return

        log(f"开机接上断点：{journal.summary(rec)}")
        # 提示由 agent 那边发（NOTE 事件），它还会同时记进会话；
        # 这里不再自己加一条，免得屏幕上出现两行一模一样的话
        self._spawn_worker()

    def _pickup_autonomous(self) -> None:
        """开机扫一眼有没有未完成的自治任务。

        只提示、不自动续跑：自治轮里可能有副作用操作，自动重放风险大，
        必须由人点「自治任务」进来选目标、看过现场核对结果后再推进。
        """
        if self._busy():
            return
        if not (self.cfg.get("resume_auto", True)):
            return
        active = auto_task.list_active()
        if not active:
            return
        line = f"上次有 {len(active)} 个未完成自治任务，点 🤖 自治任务选择恢复"
        log(line)
        self.status.setText(line)

    def _cut_from_user(self, text: str):
        """把这个用户回合（含之后的回复）从会话里砍掉，返回 (位置, 那轮的图)。"""
        msgs = self.ctl.session_messages()
        for i in range(len(msgs) - 1, -1, -1):
            if (msgs[i].get("role") == "user"
                    and (msgs[i].get("content") or "").strip() == text):
                imgs = list(msgs[i].get("images") or [])
                del msgs[i:]
                return i, imgs
        return -1, []

    def _retry(self, text: str) -> None:
        if self._busy() or not text:
            return
        i, imgs = self._cut_from_user(text)
        if i < 0:
            return
        self.chat.render_history(self.ctl.session_messages())
        self._refresh_sidebar()
        self._send_text(text, imgs)       # 重走一遍，等于是"再问一次"
        self._render_atts()

    def _edit(self, text: str) -> None:
        if self._busy() or not text:
            return
        i, imgs = self._cut_from_user(text)
        if i < 0:
            return
        self.chat.render_history(self.ctl.session_messages())
        self._save_session()
        self._refresh_sidebar()
        self._refresh_status()
        self.input.setPlainText(text)
        self.input.moveCursor(QTextCursor.End)
        self.input.setFocus()

    def _fit_input(self) -> None:
        """输入框随内容长高，最多 200px 再出滚动条。

        注意 QPlainTextEdit 的 document().size() 给的是行数不是像素，
        所以按 blockCount × 行距算。下限 44：一行字 + 上下留白，
        再矮的话光标就贴着描边了（外壳另有一圈 padding）。
        """
        fm = self.input.fontMetrics()
        rows = self.input.document().blockCount()
        h = rows * fm.lineSpacing() + 22
        self.input.setFixedHeight(max(44, min(200, h)))

    # ---------- 停止 / 收尾 ----------

    def _stop(self):
        self.ctl.stop()
        self.status.setText("正在停止…")

    def _on_finished(self):
        self._set_busy_ui(False)
        # 云端那个灯只能报「上次调用的结果」，所以收工这一刻要记下来
        why = getattr(self, "_last_error", "")
        self._last_call = (not why, time.strftime("%H:%M"), why)
        if hasattr(self, "topbar"):
            self.topbar.set_step("")
            self._sync_topbar()
