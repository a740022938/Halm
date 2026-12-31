"""思考档位：有哪几档、这一家认几档、这档存在哪。

为什么要单独一处：档位这件事有三个人在问——界面画下拉、内核拼请求、配置存选择。
三边各写一份「谁对应谁」，改一档就要改三处，迟早有两处说的不一样（跟 `abilities.py`
把合并规则收在一处是同一个理由）。

两条规矩：

1. **档位集合跟模型能力走，不跟服务商走。** 认 `reasoning_effort` 的模型才有
   低 / 中 / 高；只认开关的（DeepSeek 这类、以及本机 llama.cpp 的模板变量）只有
   关闭 / 自动 / 开。硬塞五档的话，本机那三档永远落成「开」，点了没反应——
   比没有这颗下拉更糟。
2. **选择按服务商各记一份。** 全局一个 `ui.thinking` 会让「在 A 上选了高、切到 B
   还是高」这种假账出现。老配置（`ui.thinking` = True/False/"auto"）在第一次读的
   时候就地换算成新表，不要求用户重设。

`off / auto` 是两家都认的语义：
  · off  → 明确发 disabled（DeepSeek 默认开，不说它就偷偷想）
  · auto → 这个字段整段不发，交给服务端/模型自己判断
  · on / low / medium / high → 都是「要思考」，区别只在能说到多细
"""
from __future__ import annotations

# 全集。`on` 不在全集里，它是「只认开关」那类模型上的叫法（见 items()）。
TIERS = (
    ("off", "关闭"),
    ("auto", "自动"),
    ("low", "低"),
    ("medium", "中"),
    ("high", "高"),
)

ONOFF_TIER = "on"                     # 只认开关的模型：开
EFFORT_TIERS = ("low", "medium", "high")
LABEL = dict(TIERS)
LABEL[ONOFF_TIER] = "开"

DEFAULT = "off"                       # 没设过 = 关（沿用老行为）

_ALIAS = {
    "off": "off", "on": ONOFF_TIER, "auto": "auto",
    "low": "low", "medium": "medium", "high": "high",
    "true": ONOFF_TIER, "false": "off",
}


def norm(value, default: str = DEFAULT) -> str:
    """把老值（True / False / None / "auto" / "on"）和手滑拼错都收成一个合法档位。"""
    if value is True:
        return ONOFF_TIER
    if value is False:
        return "off"
    if value is None:
        return "auto"
    key = str(value).strip().lower()
    return _ALIAS.get(key, default)


def items(effort: bool) -> tuple:
    """这一家该显示哪几档。`effort=True` 才有低 / 中 / 高。"""
    if effort:
        return TIERS
    return (("off", "关闭"), ("auto", "自动"), (ONOFF_TIER, "开"))


def label(tier: str) -> str:
    return LABEL.get(norm(tier), tier)


def wants_think(tier: str) -> bool:
    """这个档位要不要思考（off 以外都要）。"""
    return norm(tier) != "off"


def needs_effort(tier: str) -> bool:
    return norm(tier) in EFFORT_TIERS


# ── 存哪 ──────────────────────────────────────────────────────

def _table(cfg: dict) -> dict:
    ui = cfg.setdefault("ui", {})
    got = ui.get("think")
    if not isinstance(got, dict):
        got = {}
        ui["think"] = got
    return got


def migrate(cfg: dict) -> bool:
    """把老的全局 `ui.thinking` 换算到当前服务商名下。换算过返回 True。

    只搬一次：搬完把那把老键删掉，免得下次读又把它盖回来。
    """
    ui = cfg.get("ui") or {}
    if "thinking" not in ui:
        return False
    old = ui.pop("thinking")
    provider = str(cfg.get("provider") or "local")
    _table(cfg).setdefault(provider, norm(old))
    return True


def tier_of(cfg: dict, provider: str = "") -> str:
    """当前（或指定）服务商用的是哪一档。没记过就回落到默认「关」。"""
    provider = provider or str(cfg.get("provider") or "local")
    migrate(cfg)
    got = _table(cfg).get(provider)
    # 没记过 ≠ 「自动」：`norm(None)` 会把空值读成 auto，这里必须先分清
    return norm(got) if got else DEFAULT


def set_tier(cfg: dict, tier: str, provider: str = "") -> str:
    provider = provider or str(cfg.get("provider") or "local")
    migrate(cfg)
    got = norm(tier)
    _table(cfg)[provider] = got
    return got
