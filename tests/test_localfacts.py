"""本机实况常驻段的测试（S10-14）。

验五件事：
1. 拼得出「当前后端 / 配过的模型 / 硬件 / 采集时间」，且**明确写着「你就在用这个」**；
2. 模型清单有上限，超了写「等 N 个」，不把几十条塞进 system；
3. 硬件采不到时降级为「读不到」，不许抛、不许报错数；
4. `block()` **首轮不阻塞**：当场回提示语，后台线程采完下一轮才有真值；TTL 内不再重采；
5. 真的进 system prompt：TurnScaffold 拼出来的 system 里带这一段，且落在「本机」那几行之后。
"""
import os
import sys
import time
import types
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from core import localfacts                                    # noqa: E402

ok = 0
fail = 0


def chk(name, cond, extra=""):
    global ok, fail
    if cond:
        ok += 1
        print("  ok ", name)
    else:
        fail += 1
        print("  FAIL", name, extra)


CFG = {"provider": "strata",
       "providers": {"strata": {"name": "strata", "base_url": "http://127.0.0.1:8080/v1",
                                "model": "qwen4-35b-a3b-balanced",
                                "models": ["qwen4-35b-a3b-balanced", "qwen4-35b-a3b-compact",
                                           "inkling-sq-10", "inkling-sq-15", "a", "b", "c"]}}}

print("— 拼得出实况，且说清「你就在用它」—")
real_hw = localfacts._hardware
localfacts._hardware = lambda: "硬件：测试 CPU · 内存 32.0 GB · 显卡假卡 12.0 GB"
try:
    txt = localfacts._build(CFG)
finally:
    localfacts._hardware = real_hw

chk("带抬头", txt.startswith("本机实况"), txt[:20])
chk("当前后端写进去", "strata" in txt and "qwen4-35b-a3b-balanced" in txt, txt)
chk("带上 base_url", "127.0.0.1:8080" in txt, txt)
chk("写明「你此刻在用的」", "「你」此刻在用的模型" in txt, txt)
chk("配过的模型只列前 6 个 + 等 N 个",
    "inkling-sq-15" in txt and "等 6 个" not in txt and "等 7 个" not in txt and
    txt.count("qwen4-35b-a3b-compact") == 1, txt)
chk("有硬件那行", "显卡假卡" in txt, txt)
chk("写上采集时间", "采集于" in txt, txt)
chk("点明不用搜、不许猜", "不用翻目录" in txt and "不许猜" in txt, txt)

print("— 模型多的时候收口 —")
many = {"provider": "p", "providers": {"p": {"model": "m0",
                                             "models": ["m0"] + [f"m{i}" for i in range(1, 12)]}}}
localfacts._hardware = lambda: ""
txt = localfacts._build(many)
localfacts._hardware = real_hw
chk("超 6 个写明「等 N 个」", "等 11 个" in txt, txt)
chk("没硬件就少一行，不留空行", txt.count("\n") == 3, repr(txt))

print("— 硬件采不到时降级，不抛 —")
txt = localfacts._build({"provider": "x", "providers": {"x": {"model": "y"}}})
chk("没后端参数也不炸", "当前后端" in txt, txt)

from core.tools.system import system as sysmod                # noqa: E402
real_ps = sysmod._ps_collect
sysmod._ps_collect = lambda: {}
degraded = localfacts._hardware()
sysmod._ps_collect = real_ps
chk("采不到硬件就明说读不到", degraded.startswith("硬件：读不到"), degraded)
chk("不编数字", "GB" not in degraded, degraded)

print("— 首轮不阻塞：当场给提示语，后台采完下一轮才有真值 —")
localfacts.reset()


def slow_hw():
    time.sleep(0.4)
    return "硬件：慢采的卡"


localfacts._hardware = slow_hw
t0 = time.time()
first = localfacts.block(CFG)
dt = time.time() - t0
chk("首轮 50ms 内就返回", dt < 0.05, f"{dt:.3f}s")
chk("首轮硬件说明在采（不是空话）", "正在采集" in first, first)
chk("首轮也照样说清你在用什么", "qwen4-35b-a3b-balanced" in first, first)

time.sleep(1.0)
second = localfacts.block(CFG)
localfacts._hardware = real_hw
chk("第二轮拿到真值", "慢采的卡" in second, second)
chk("真值里带后端", "qwen4-35b-a3b-balanced" in second, second[:40])

print("— 换服务商 / 换模型：下一句就得是新的，不许拿旧账答 —")
localfacts.reset()
localfacts._hardware = lambda: "硬件：固定卡"
localfacts.block(CFG)
time.sleep(0.9)                                     # 等后台把硬件采进缓存
before = localfacts.block(CFG)
after = localfacts.block({"provider": "deepseek",
                          "providers": {"deepseek": {"model": "deepseek-v3",
                                                     "base_url": "https://api.deepseek.com/v1"}}})
localfacts._hardware = real_hw
chk("换后端前说的是 strata", "strata" in before and "qwen4-35b-a3b-balanced" in before, before[:60])
chk("换后端后立刻改成 deepseek", "deepseek-v3" in after, after[:80])
chk("旧后端不再露头", "qwen4-35b-a3b-balanced" not in after, after[:80])
chk("硬件缓存照旧复用（没为空、没重采）", "固定卡" in after, after)

print("— TTL 内不重采 —")
stamp = localfacts._state["at"]
_ = localfacts.block(CFG)
chk("TTL 内再问不复采", localfacts._state["at"] == stamp, localfacts._state)

localfacts._state["at"] = time.time() - localfacts.TTL - 1
_ = localfacts.block(CFG)
chk("过期立刻起后台（当场先给旧值）", "qwen4-35b-a3b-balanced" in localfacts.block(CFG))
time.sleep(1.0)

print("— 真的进 system prompt —")
from core.agent.turn_prompt import TurnScaffold                 # noqa: E402

sess = types.SimpleNamespace(id="t-1", persona="", mode="chat", abilities=[],
                             ctx_ratio=1.0, messages=[])
local_fixed = "本机实况（系统常驻；这些不用翻目录、不用搜、更不许猜）：\n- 当前后端：假后端 · `假模型`"


def _sys(cfg, facts=None):
    if facts is not None:
        localfacts.block = lambda _c=None: facts          # noqa: ARG005
    sc = TurnScaffold(emit=lambda e: None, session=sess, small=False,
                      has_tools=True, tool_allow=None, max_steps=999,
                      mem_txt="", cs={"budget": 50000, "min_keep": 2},
                      nothink=False, lvl="standard", cfg=cfg)
    return sc.system_now(max_steps=999, open_=None)["content"]


real_block = localfacts.block
txt = _sys(CFG, facts=local_fixed)
localfacts.block = real_block
chk("system 里带本机实况", "本机实况" in txt, txt[:80])
chk("落在「本机」那行之后", txt.find("本机实况") > txt.find("本机："), txt[:200])
chk("落在工作目录那行之前", txt.find("本机实况") < txt.find("工作目录："), "")
chk("没把模板拼坏（规则还在、步数还在）", "规则：" in txt and "单次任务最多" in txt)

print("— 不带 cfg 也不炸（老调用方没传 cfg）—")
sc = TurnScaffold(emit=lambda e: None, session=sess, small=False, has_tools=True,
                  tool_allow=None, max_steps=999, mem_txt="",
                  cs={"budget": 50000, "min_keep": 2}, nothink=False, lvl="standard")
chk("缺 cfg 时照拼（用真实本机实况或提示语）",
    "本机实况" in sc.system_now(max_steps=999, open_=None)["content"])

print(f"\n本机实况测试 {ok}/{ok + fail}" + ("：通过" if fail == 0 else "：有失败"))
sys.exit(0 if fail == 0 else 1)
