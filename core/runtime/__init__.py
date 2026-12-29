"""L3/组装根支撑：一轮的入口、上下文与事件总线（S7c / S7i）。

    context.py   TurnContext：这一轮的身份证与本轮参数（工具表状态 + 两个回调）
    broker.py    TurnBroker：按会话串行、会话即实例、ctx 下发
    bus.py       Bus：内核 → 视图的事件流；Commands：视图 → 内核的命令口

入口侧只有一句话：`BROKER.submit(sid, fn, ...)`。禁止任何代码绕过它直接
`Agent(...).run()`——那正是双写与全局互踩的来源（体检 P1-2/P1）。

看一轮跑成什么样，也从这一版起只认 `BUS`：谁想看谁订阅，别再各接一根私有回调。

**顺序有讲究**：总线先造出来，再 import broker——broker 在模块级就 `TurnBroker()`，
它构造时要拿到这根总线（拿不到就只能自己另造一根，那两个视图就看不见彼此了）。
"""
from core.runtime.bus import Bus, Commands

# 进程内唯一的事件总线与命令口（装配根持有一份，视图侧只读不造新的）
BUS = Bus()
COMMANDS = Commands()

from core.runtime.broker import BROKER, Busy, TurnBroker  # noqa: E402
from core.runtime.context import TurnContext, new_turn_id  # noqa: E402

# 默认命令（S7l）：只读查问 + 叫停，装在生产那根命令口上。
# 放在最后 import：它要取 BROKER / OBSERVE，先造好再装。装不上不挡 import。
try:
    from core.runtime import commands as _commands  # noqa: E402
    _commands.install()
except Exception as _e:      # noqa: BLE001  silent-ok: 命令口少几条默认命令不妨碍内核跑，真出错时 import 报错会盖住真正的坏点
    print(f"[warn] 默认命令没装上：{type(_e).__name__}: {_e}")

__all__ = ["BROKER", "Busy", "TurnBroker", "TurnContext", "new_turn_id",
           "BUS", "COMMANDS", "Bus", "Commands"]
