"""L3/组装根支撑：一轮的入口与上下文（S7c）。

    context.py   TurnContext：这一轮的身份证与本轮参数（冻结）
    broker.py    TurnBroker：按会话串行、会话即实例、ctx 下发

入口侧只有一句话：`BROKER.submit(sid, fn, ...)`。禁止任何代码绕过它直接
`Agent(...).run()`——那正是双写与全局互踩的来源（体检 P1-2/P1）。
"""
from core.runtime.broker import BROKER, Busy, TurnBroker
from core.runtime.context import TurnContext, new_turn_id

__all__ = ["BROKER", "Busy", "TurnBroker", "TurnContext", "new_turn_id"]
