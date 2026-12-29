"""内核默认命令：视图说「做什么」，内核照办（S7l / D03 的命令半边）。

S7i 只铺了命令口的机制（`Commands.register/send`），一条真命令都没注册。
这里补上**第一批默认命令**，只挑「视图一定会需要、且语义没有争议」的：

    stop      叫停某条会话上的一轮
    sessions  注册表里现在有哪些会话（最近用过的在前）
    busy      这条会话在跑哪一轮（空串=没在跑）
    metrics   最近几轮指标
    summary   累计读数（轮数/工具调用/失败率/平均耗时）
    find      按错误码翻全链路

**为什么不在这里放「发一句话」「换模型」**：它们要么得造 Agent、要么得改配置，
属于入口层（Runner / Settings）的职责，塞进内核命令口会让「命令」变成第二套入口，
跟 S7c「唯一入口」直接打架。命令口只做**只读查问**与**叫停**这两类无争议的事。

注册是幂等的：重复 import 不会把同名命令注册两遍，`install()` 也不会炸。
"""
from core.runtime.bus import Commands

_READY = False


def register_defaults(commands: Commands) -> list[str]:
    """把默认命令注册进给定命令口，返回注册了哪些名字。

    单独函数而不是模块级副作用：测试可以拿一个干净 `Commands()` 装一遍，
    不污染进程里那根真的；`install()` 只负责在生产上装一次。
    """
    global _READY, _PROD
    if _READY and commands is _PROD:
        return list(commands.names())
    from core.runtime import BROKER, BUS
    from core.runtime.observe import OBSERVE

    def _stop(sid: str = "", **_: object) -> dict:
        if not sid:
            # 不给 sid 就全停（退出程序那条路就是这么用的）
            return {"stopped": BROKER.cancel_all()}
        return {"sid": sid, "stopped": BROKER.cancel(sid)}

    def _sessions(**_: object) -> dict:
        return {"sessions": BROKER.sessions()}

    def _busy(sid: str = "", **_: object) -> dict:
        return {"sid": sid, "turn_id": BROKER.busy(sid)}

    def _metrics(limit: int = 20, **_: object) -> dict:
        return {"rows": OBSERVE.metrics(int(limit))}

    def _summary(**_: object) -> dict:
        return OBSERVE.summary()

    def _find(code: str = "", limit: int = 20, **_: object) -> dict:
        return OBSERVE.find(code, int(limit))

    for name, fn in (("stop", _stop), ("sessions", _sessions), ("busy", _busy),
                     ("metrics", _metrics), ("summary", _summary), ("find", _find)):
        if name in commands.names():
            commands.unregister(name)
        commands.register(name, fn)
    _PROD = commands
    _READY = True
    return list(commands.names())


_PROD = None


def install() -> list[str]:
    """在生产那根命令口上装默认命令（`core.runtime` import 时调一次）。"""
    from core.runtime import COMMANDS
    return register_defaults(COMMANDS)
