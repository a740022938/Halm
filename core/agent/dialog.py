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

    def _unattended(self) -> bool:
        """这一轮有没有人可问。只在 Runtime 跑轮期间为真，不写 cfg。"""
        return bool(getattr(self, "unattended", False))

    def _deny_unattended(self, what: str, name: str, call_id: str,
                         detail: str = "") -> None:
        """无人可问 → 拒绝，并把事件留痕（不是静默跳过确认）。

        G2 的口径：无人值守**不是**「免确认」，是「没人能点那个框，所以不放行」。
        两者只差一个字，安全性差一整档：前者等于把危险权限默认打开，后者只是
        让后台任务别停在一个永远不会有人回答的框上。留痕是为了事后能查——
        谁的机器、哪条任务、想动什么，被规则挡了。
        """
        log(f"[SEC] 无人值守拒绝 {name}"
            + (f"（{what}:{detail}）" if detail else ""))
        self.emit({"type": events.DENY, "name": name, "call_id": call_id,
                   "what": what, "why": "unattended", "detail": detail})

    def _need_confirm(self, name: str) -> bool:
        """这一刀按当前权限档，本来要不要问人。

        只答「要不要问」，**不答「没人问怎么办」**：那是调用方的事。完全档 / 关掉
        confirm_danger 时本来就不问，无人值守也照常执行（那是既定权限，不是跳过确认）；
        需要问而没人可问时，调用方必须拒绝而不是默认放行（G2）。
        """
        if not self.cfg.get("confirm_danger", True):
            return False
        if treg.ACCESS == "full":
            return False
        t = treg.REGISTRY.get(name)
        return bool(t and t.mode == "exec")

    def _confirm_grant(self, action: str, path: str, call_id: str) -> bool:
        """目录授权挂起等用户确认；超时 / 中断 / 拒绝都视为不放行。

        无人值守轮直接拒绝：加目录是「扩权」，扩权绝不能在没人点头的时候发生。
        """
        if not str(path).strip():
            return False
        if self._unattended():
            self._deny_unattended("授权目录", "authorize_path", call_id,
                                  f"{action} {path}")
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
