"""Agent 的两个「停下来等人」通道：审批放行、模型提问。

两者都是「执行线程挂起 → 界面回话 → 唤醒」，所以不写业务、只做握手：
把问题递出去、等答复、超时按保守处理、把答复塞回等待者手里。
单独成文件，是因为这里最容易出「等不到就崩」的坑，值得单独读。

本文件不得 import core.agent（会成环）。
"""
import time

from core.infra import events
from core.infra.logging import log
from core.tools._framework import registry as treg


class DialogsMixin:
    def _ask(self, name: str, args: dict, call_id: str) -> bool:
        """挂起等界面确认；超时或被打断都算拒绝。"""
        self._approval = None
        self._approval_event.clear()
        self.emit({"type": events.APPROVAL, "call_id": call_id,
                   "name": name, "args": args})

        answered = self._approval_event.wait(timeout=self.approval_timeout)
        res = self._approval or {}
        self._approval = None

        if not answered:
            log(f"审批超时 {name}，按拒绝处理")
            return False
        if self._stop:
            return False
        return bool(res.get("allow")) and res.get("call_id") == call_id

    def resolve_approval(self, call_id: str, allow: bool) -> None:
        """界面调用：用户点了允许或拒绝。"""
        self._approval = {"call_id": call_id, "allow": bool(allow)}
        self._approval_event.set()

    def _ask_user(self, question: str, options: list, multi: bool = False,
                  hint: str = "") -> str:
        """ask_user 工具的落地：把选项交给界面，挂起等用户点。"""
        # 自治长任务：模型没有反问用户的资格，唯一等人的节点是运行时
        # 验收标准确认（Runtime AWAITING）。这里直接按首选选项自行决策，
        # 不挂起等界面——否则规划轮一个反问就能把自治线程一直挂到超时。
        if getattr(self.session, "mode", "chat") == "autonomous":
            opts = options or []
            first = opts[0] if opts else {}
            label = first.get("label", "") if isinstance(first, dict) else str(first)
            log(f"自治任务：ask_user 短路，按首选「{label}」自行决策")
            return (f"这是自治任务，不需要停下来询问用户。请按推荐方案"
                    f"「{label}」自行决策并继续推进，不要再反问用户。")
        with self._answer_lock:
            self._answer = None
        self._answer_event.clear()
        call_id = f"ask_{int(time.time() * 1000)}"
        self.emit({"type": events.QUESTION, "call_id": call_id,
                   "question": question, "options": options,
                   "multi": multi, "hint": hint})

        answered = self._answer_event.wait(timeout=self.answer_timeout)
        with self._answer_lock:
            res = self._answer or {}
            self._answer = None

        if self._stop:
            return "用户中断了这次任务，不用继续了。"
        if not answered:
            log(f"提问超时（{self.answer_timeout:g}s），没有拿到用户选择")
            return ("用户没有在时限内选择。你可以按你判断的最佳方案继续，"
                    "但要在回答里说明你替他做了哪个决定。")
        if res.get("call_id") != call_id:
            log(f"提问答案串轮：call_id 对不上（等到 {res.get('call_id')}，本轮 {call_id}），按未选处理")
            return ("用户没有在时限内选择。你可以按你判断的最佳方案继续，"
                    "但要在回答里说明你替他做了哪个决定。")
        picks = res.get("picks") or []
        if not picks:
            return "用户没有选择任何选项，只说「跳过」。"
        return "用户选择了：" + "；".join(picks)

    def resolve_answer(self, call_id: str, picks: list) -> None:
        """界面调用：用户选完了，picks 是选中的 label 列表。

        加锁包住「写答案 + 叫醒」：和等待方的清空 / 比对步调一致，避免上一轮的
        旧答案漏进下一轮提问（call_id 对不上的答案在 _ask_user 里会被丢掉）。
        """
        with self._answer_lock:
            self._answer = {"call_id": call_id, "picks": list(picks or [])}
            self._answer_event.set()

    def _need_confirm(self, name: str) -> bool:
        """exec 类工具在标准档下逐次问；完全档 / 无人值守轮直接放行。

        无人值守（自治任务的每一轮）：屏幕前没人能点那个确认框，问就是白挂到超时，
        所以按放行处理。这个标记只活在 ``Agent.unattended`` 这个实例字段上、且只在
        Runtime 跑轮期间为真——绝不写进 cfg，免得跑过一次自治任务后普通聊天也再不问。
        """
        if getattr(self, "unattended", False):
            return False
        if not self.cfg.get("confirm_danger", True):
            return False
        if treg.ACCESS == "full":
            return False
        t = treg.REGISTRY.get(name)
        return bool(t and t.mode == "exec")

    def _confirm_grant(self, action: str, path: str, call_id: str) -> bool:
        """目录授权挂起等用户确认；超时 / 中断 / 拒绝都视为不放行。"""
        if not str(path).strip():
            return False
        self._grant = None
        self._grant_event.clear()
        self.emit({"type": events.GRANT, "call_id": call_id,
                   "action": action, "path": path})

        answered = self._grant_event.wait(timeout=self.approval_timeout)
        res = self._grant or {}
        self._grant = None

        if not answered:
            log(f"授权超时 {action} {path}，按拒绝处理")
            return False
        if self._stop:
            return False
        return bool(res.get("allow")) and res.get("call_id") == call_id

    def resolve_grant(self, call_id: str, allow: bool) -> None:
        """界面调用：用户确认了目录授权（允许/拒绝）。"""
        self._grant = {"call_id": call_id, "allow": bool(allow)}
        self._grant_event.set()
