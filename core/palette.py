"""调色板：纯数据，不依赖 Qt。

值全部来自 `core/tokens.py`——**那是唯一来源**，这里只保留老键名。
为什么不一刀把键名换掉：`theme.qss()`、`core/markdown.py` 和各处控件都按这些
键取色，键一动就是几百处跟着动。换色改 token 就够了，键名不必陪葬。
"""
from core import tokens

# 拷一份而不是直接引用：万一谁哪天往调色板上写了个值，也不该污染 token。
LIGHT = dict(tokens.LIGHT)
DARK = dict(tokens.DARK)


def get(scheme: str) -> dict:
    return DARK if scheme == "dark" else LIGHT
