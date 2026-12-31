"""思考档位测试：五档怎么落成请求体，档位存在哪，换服务商会不会串。

界面那一颗下拉现在是「关闭 / 自动 / 低 / 中 / 高」，但真正决定行为的只有两处：
`core/think.py`（有几档、存在哪）和 `core/client.py`（落成什么字段）。
这里两边都验，不碰窗口——形状对了，界面才不是假账。
"""
import json
import sys

sys.path.insert(0, r"D:\Halm")

import urllib.error

from core import httpopener, think
from core.client import LLMClient
from core.infra import config as cfgmod

PASS = FAIL = 0


def ok(cond, name):
    global PASS, FAIL
    if cond:
        PASS += 1
        print(f"  ok   {name}")
    else:
        FAIL += 1
        print(f"  FAIL {name}")


class FakeResp:
    def __init__(self, lines):
        self.lines = lines

    def __iter__(self):
        return iter(self.lines)

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def close(self):
        pass


SENT = {}
REJECT = {"left": 0, "word": "reasoning_effort"}


def install():
    def fake_open(url, req, timeout=None):
        body = json.loads(req.data.decode("utf-8"))
        SENT["body"] = body
        # 模拟「服务不认这个字段」：头一次回 400，点名那个词
        if REJECT["left"] > 0 and REJECT["word"] in body:
            REJECT["left"] -= 1
            raise urllib.error.HTTPError(
                url, 400, "Bad Request", {},
                __import__("io").BytesIO(
                    json.dumps({"error": {"message": "unknown field "
                                           + REJECT["word"]}}).encode()))
        return FakeResp([b'data: {"choices":[{"delta":{"content":"\\xe5\\xa5\\xbd"}}]}\n',
                         b"data: [DONE]\n"])
    httpopener.open = fake_open


def run(provider: str, thinking, cap: bool = True, effort: bool = False):
    """发一次，返回真正的请求体。provider / 用户档位 / 能力位 / 模型认不认 effort 分开传。"""
    cfg = cfgmod.load()
    cfg["provider"] = provider
    p = cfg["providers"][provider]
    p["api_key"] = p.get("api_key") or "sk-test-placeholder-000000"
    p["thinking"] = cap
    p["no_think"] = False
    p["model_caps"] = {p["model"]: {"tools": True, "json": True,
                                    "vision": True, "effort": effort}}
    SENT.clear()
    LLMClient(cfg).stream([{"role": "user", "content": "hi"}], [],
                          thinking=thinking)
    return SENT["body"]


def main():
    install()

    print("— 档位清单按模型能力给 —")
    off = [k for k, _ in think.items(False)]
    on = [k for k, _ in think.items(True)]
    ok(off == ["off", "auto", "on"], f"只认开关的给三档：{off}")
    ok(on == ["off", "auto", "low", "medium", "high"], f"认 effort 的给五档：{on}")
    ok(think.label("on") == "开" and think.label("high") == "高", "档位中文名对得上")

    print("— 老值换算 —")
    ok(think.norm(True) == "on" and think.norm(False) == "off", "老布尔照样认")
    ok(think.norm(None) == "auto", "老 None 是自动")
    ok(think.norm("HIGH") == "high", "大小写不敏感")
    ok(think.norm("胡说") == "off", "认不出来的落关，不落开")

    print("— 存在哪：按服务商各一份 —")
    cfg = {"provider": "a", "ui": {}}
    ok(think.tier_of(cfg) == "off", "没设过就是关（沿用老行为）")
    think.set_tier(cfg, "high")
    ok(think.tier_of(cfg) == "high", "设了就是设了")
    cfg["provider"] = "b"
    ok(think.tier_of(cfg) == "off", "换到 b 不串档")
    think.set_tier(cfg, "auto")
    cfg["provider"] = "a"
    ok(think.tier_of(cfg) == "high", "回 a 还是高")
    old = {"provider": "a", "ui": {"thinking": True}}
    ok(think.tier_of(old) == "on", "老 ui.thinking 就地换算")
    ok("thinking" not in old["ui"], "换算完把老键摘掉，不再两个真相")

    print("— 落成请求体：只认开关那家 —")
    b = run("local", "off")
    ok(b.get("chat_template_kwargs") == {"enable_thinking": False}, "本机 关 → 模板变量 false")
    b = run("local", "auto")
    ok("chat_template_kwargs" not in b and "thinking" not in b, "本机 自动 → 两个字段都不发")
    b = run("local", "on")
    ok(b.get("chat_template_kwargs") == {"enable_thinking": True}, "本机 开 → 模板变量 true")
    b = run("deepseek", "off")
    ok(b.get("thinking") == {"type": "disabled"}, "云端 关 → 显式 disabled")
    b = run("deepseek", "on")
    ok(b.get("thinking") == {"type": "enabled"}, "云端 开 → 显式 enabled")
    b = run("deepseek", "high", effort=False)
    ok("reasoning_effort" not in b, "模型不认 effort：不为高档硬塞字段")

    print("— 落成请求体：认 effort 那家 —")
    b = run("deepseek", "high", effort=True)
    ok(b.get("reasoning_effort") == "high", "高档 → reasoning_effort=high")
    ok(b.get("thinking") == {"type": "enabled"}, "同时仍然说一句要思考")
    b = run("deepseek", "low", effort=True)
    ok(b.get("reasoning_effort") == "low", "低档 → reasoning_effort=low")
    b = run("deepseek", "auto", effort=True)
    ok("reasoning_effort" not in b, "自动档不替它挑 effort")

    print("— 服务不认 reasoning_effort 时降级 —")
    REJECT["left"] = 1
    b = run("deepseek", "high", effort=True)
    ok("reasoning_effort" not in b, "400 后把 effort 摘掉重发")
    ok(b.get("thinking") == {"type": "enabled"}, "摘掉 effort 仍保留「要思考」")

    print(f"\n思考档位测试 {PASS + FAIL}/{PASS + FAIL}，通过 {PASS}，失败 {FAIL}")
    return 1 if FAIL else 0


if __name__ == "__main__":
    sys.exit(main())
