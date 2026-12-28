"""L3 智能体编排层。

职责：一轮对话怎么装配、怎么推进、怎么收口。
  loop.py        Agent 主循环（构造 / run / stop）
  prompt.py      提示词与消息拼装（纯函数，无 self）
  turn_prompt.py TurnScaffold：一轮的 system / schemas / 历史预算
  tools.py       工具分批、并发、单次执行、密钥遮蔽
  state.py       会话落盘、断点续跑、影像口径、记忆候选
  dialog.py      审批 / 提问 / 授权三处挂起
  emit.py        事件出口：产物卡、计划、进度、用量、回传图
  finish.py      收尾交代、中止解锁、跑满兜底

依赖方向：只许向下依赖 core.tools（L2）与 core.infra（L1），**不许 import ui**。
本层把「界面」当外部世界，只通过回调向外说，不反向拉界面。

老写法继续有效：`from core.agent import Agent` 这类入口由模块级 __getattr__ 懒加载，
所以 `import core.agent.prompt` 不会顺手把整个主循环拖进来（prompt 仍能当纯函数模块单用）。
"""

_SUBMODULES = ("loop", "prompt", "turn_prompt", "tools", "state",
               "dialog", "emit", "finish")
_CHEAP_FIRST = ("prompt", "turn_prompt", "loop")


def __getattr__(name):
    """按需取名字：先子模块名，再按 prompt -> turn_prompt -> loop 的顺序找符号。"""
    import importlib

    if name in _SUBMODULES:
        return importlib.import_module("core.agent." + name)
    for sub in _CHEAP_FIRST:
        mod = importlib.import_module("core.agent." + sub)
        try:
            return getattr(mod, name)
        except AttributeError:
            continue
    raise AttributeError("module 'core.agent' has no attribute %r" % name)


def __dir__():
    return sorted(set(globals()) | set(_SUBMODULES))
