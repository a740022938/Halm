"""后台线程：Agent 在子线程跑，事件经 Signal 排队回主线程。

规则：子线程只发事件，绝不动任何控件。

S7c 之后这一轮不再「自己起就自己跑」，而是交给 `TurnBroker`：同一条会话同一
时刻只有一轮在跑（手机撞上来会排队，不会两个执行流并排写同一份会话文件）。
"""
from PySide6.QtCore import QThread, Signal


class AgentWorker(QThread):
    event = Signal(dict)

    def __init__(self, agent, parent=None):
        super().__init__(parent)
        self.agent = agent

    def run(self) -> None:
        from core.runtime import BROKER
        from core.runtime.context import run_agent
        try:
            sid = self.agent.session.id
            BROKER.submit(sid, lambda ctx: run_agent(self.agent, ctx), origin="desktop")
        except Exception as e:  # 兜底，避免线程静默死掉
            self.event.emit({"type": "error", "message": f"线程内部异常：{e}"})
