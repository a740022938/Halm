"""托管检索的测试（S10-17）。

验六件事：
1. **判在输入侧**：事实类/型号问题要查；寒暄、干活指令、本机事实不查；
2. **抽词不靠模型**：型号/英文串留得住，问句碎片（什么时候、多少钱）滤得掉；
3. **查得干净**：只留 http 结果、条数有上限；搜不通/没结果都变成「没查到」，不抛；
4. **资料段写死「不许补编」**，且给编号不给自由发挥的余地；
5. **来源由代码拼**：条数、格式固定；没查到时一个字都不加；
6. **真进了 system**：TurnScaffold 拼出来的 system 里带资料段。
"""
import os
import sys
import types
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from core import context, grounding, searxng                     # noqa: E402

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


print("— 判：要不要壳替它查 —")
ON = [
    "Qwen4 是什么时候发布的",
    "最新版的 yt-dlp 是多少",
    "笔记本 4060 现在驱动哪个版本稳",
    "帮我查一下 SearXNG 怎么配 json 格式",
    "Halm v1.1.8 更新了啥",
    "腾讯混元有没有开源",
    "RTX 3060 跑 35B 模型够吗",
]
for q in ON:
    p = grounding.plan(q)
    chk(f"要查：{q[:18]}", p["on"] is True and bool(p["query"]), p)

OFF = [
    ("你好", "寒暄"),
    ("谢谢啦", "寒暄"),
    ("帮我写一个批量改名的脚本", "干活"),
    ("把这张图压到 2MB", "干活"),
    ("我这台机器显存还剩多少", "本机"),
    ("本机现在跑的是哪个模型", "本机"),
    ("D盘还有多少空间", "本机"),
    # 真机误判第一例：原文里没有「本机/这台」，却命中「当前」，被拖去搜了
    ("你当前的设备是啥", "本机指代"),
    ("你用什么显卡", "本机指代"),
    ("你现在这台是什么配置", "本机指代"),
]
for q, why in OFF:
    p = grounding.plan(q)
    chk(f"不查（{why}）：{q[:16]}", p["on"] is False, p)
chk("问硬件价格仍要查（属于外部事实）", grounding.plan("4060 现在多少钱")["on"] is True)

print("— 抽词：壳来定，不让模型押偏 —")
q1 = grounding.query_of("Qwen4 是什么时候发布的")
chk("留下型号 Qwen4", "Qwen4" in q1, q1)
chk("滤掉「什么时候」「发布」", "什么时候" not in q1 and "发布" not in q1, q1)
q2 = grounding.query_of("最新版的 yt-dlp 是多少")
chk("留下 yt-dlp", "yt-dlp" in q2, q2)
chk("滤掉「最新」", "最新" not in q2, q2)
q3 = grounding.query_of("帮我查一下 SearXNG 怎么配 json 格式")
chk("留下 SearXNG 与 json", "SearXNG" in q3 and "json" in q3, q3)
q4 = grounding.query_of("这个好用吗")
chk("抽不出就退回原话，不留空词", bool(q4.strip()), q4)
# 真机第二例：问句整句被自己吃掉，query 变成「微信手机端最新版本是哪个版本」这种带问句的串
q5 = grounding.query_of("微信手机端最新版本是哪个版本？")
chk("中文实体抽得出来（微信手机端）", "微信" in q5, q5)
chk("问句碎片不进 query（「是哪个」「版本」）",
    "是哪个" not in q5 and "版本" not in q5, q5)
chk("问版本时把「更新日志」补进 query（官方 changelog 才浮上来）",
    "更新日志" in grounding.plan("微信手机端最新版本是哪个版本？")["query"],
    grounding.plan("微信手机端最新版本是哪个版本？")["query"])
chk("官方日志页那种「8..81」摘要修回 8.0.81",
    grounding._repair_snip("8..81(2026-12-11) 8..80(2026-10-28)").startswith("8.0.81"))
chk("乱码标题认得出（å¾®ä¿¡ 这种）", grounding._looks_moji("å¾®ä¿¡ï¼Œæ˜¯") is True)
chk("正常标题不当乱码", grounding._looks_moji("日志 - 微信，是一个生活方式") is False)
chk("问「最新」时把意图词补进 query",
    "最新" in grounding.plan("最新版的 yt-dlp 是多少")["query"],
    grounding.plan("最新版的 yt-dlp 是多少")["query"])
chk("没问「最新」就不瞎加",
    "最新" not in grounding.plan("Qwen4 是什么时候发布的")["query"],
    grounding.plan("Qwen4 是什么时候发布的")["query"])
chk("query 有长度上限", len(grounding.query_of("啊" * 200)) <= 24)

print("— 查：任何失败都变「没查到」 —")
real_ping, real_search = searxng.ping, searxng.search
try:
    searxng.ping = lambda cfg=None: True
    searxng.search = lambda q, cfg=None, count=6, **kw: {"results": [
        {"title": "标题一", "url": "https://a.example/1", "content": "摘要一"},
        {"title": "", "url": "https://a.example/2", "content": ""},
        {"title": "本地", "url": "file:///c:/x", "content": "该丢"},
        {"title": "t3", "url": "https://a.example/3", "content": "c3"},
        {"title": "t4", "url": "https://a.example/4", "content": "c4"},
        {"title": "t5", "url": "https://a.example/5", "content": "c5"},
        {"title": "t6", "url": "https://a.example/6", "content": "c6"},
    ]}
    p = grounding.fetch({"on": True, "query": "Qwen4"}, {})
    chk("查到就 ok", p["ok"] is True, p.get("why"))
    chk("条数有上限（5）", len(p["items"]) == 5, len(p["items"]))
    chk("非 http 结果被丢掉", all(i["url"].startswith("http") for i in p["items"]))
    chk("空标题退回 url", p["items"][1]["title"].startswith("https://"))

    searxng.search = lambda q, cfg=None, count=6, **kw: {"results": []}
    p2 = grounding.fetch({"on": True, "query": "Qwen4"}, {})
    chk("没结果也 ok=False", p2["ok"] is False and "没" in p2["why"], p2.get("why"))

    def boom(*a, **kw):
        raise RuntimeError("连不上")
    searxng.search = boom
    p3 = grounding.fetch({"on": True, "query": "Qwen4"}, {})
    chk("搜索抛错不外抛", p3["ok"] is False and "检索出错" in p3["why"], p3.get("why"))

    searxng.ping = lambda cfg=None: False
    searxng.ensure = lambda cfg=None: {"ok": False, "started": False, "why": "没安装"}
    p4 = grounding.fetch({"on": True, "query": "Qwen4"}, {})
    chk("搜索服务没起来就说没起来",
        p4["ok"] is False and "没起来" in p4["why"], p4.get("why"))

    p5 = grounding.fetch({"on": True, "query": "  "}, {})
    chk("空词不查", p5["ok"] is False)
finally:
    searxng.ping, searxng.search = real_ping, real_search

print("— 资料段：不许补编写死在里面 —")
searxng.ping = lambda cfg=None: True
searxng.search = lambda q, cfg=None, count=6, **kw: {"results": [
    {"title": "Qwen4 发布公告", "url": "https://a.example/q", "content": "2026-12-31 发布"},
    {"title": "第二篇", "url": "https://a.example/2", "content": "细节"},
]}
try:
    blk = grounding.block(grounding.fetch({"on": True, "query": "Qwen4"}, {}))
finally:
    searxng.ping, searxng.search = real_ping, real_search

chk("带编号 [1]", "[1]" in blk and "[2]" in blk)
chk("带 url", "https://a.example/q" in blk)
chk("写着「不用再调 web_search」", "不用再调" in blk)
chk("写着「不许补编」的意思", "不要补" in blk or "资料里没有" in blk)
chk("写着「不许自己写 URL」", "不许自己写 URL" in blk)

bad = grounding.block({"on": True, "ok": False, "query": "Qwen4", "why": "一条结果都没有"})
chk("没查到就明写", "没查到" in bad and "一条结果都没有" in bad)
chk("没查到时禁止编来源", "不许" in bad and "编造" in bad)

print("— 来源：代码拼，模型编不出来；它没引用就不挂 —")
chk("引了编号才附来源", grounding.cited("…发布 [1]，细节 [2][3]。"))
chk("正文没编号就是不认资料", grounding.cited("这台是 i3-12100F，3060 12G。") is False)
chk("数字方括号才算编号（[2026] 这种紧贴数字不算）", grounding.cited("年份是[2026]年") is False)
good = {"ok": True, "items": [{"title": "甲", "url": "https://a.example/1"},
                              {"title": "乙", "url": "https://b.example/2"}]}
src = grounding.sources(good)
chk("两条都列出", "1. 甲 · https://a.example/1" in src and
    "2. 乙 · https://b.example/2" in src, src)
chk("没查到时一个字都不加", grounding.sources({"ok": False, "items": []}) == "")
chk("无结果时不加", grounding.sources({"ok": True, "items": []}) == "")

print("— 附来源三档：引了 / 没引但对得上 / 对不上 —")
WX = {"ok": True, "query": "微信 最新版本", "items": [
    {"title": "日志 - 微信", "url": "https://weixin.qq.com/updates",
     "content": "Android平台 8.0.81(2026-12-11) 8.0.80(2026-10-28)"},
    {"title": "微信下载", "url": "https://dl.example/wx", "content": "免费下载"},
]}
ANS_WX = "根据官方日志，安卓最新是 8.0.81（2026-12-11 发布）。"
t1, k1 = grounding.attach(WX, "安卓最新是 8.0.81[1]。")
chk("引了编号 → 完整来源，编号对齐", k1 == "cited" and "参考来源" in t1 and "weixin.qq.com" in t1, t1)
t1b, k1b = grounding.attach(WX, "安卓最新是 8.0.81[1]，另有下载站[2]。")
chk("只列它真引到的那几条（不是 5 条全挂）",
    t1b.count("http") == 2 and "1. 日志 - 微信" in t1b and "2. 微信下载" in t1b, t1b)
t1c, k1c = grounding.attach(WX, "安卓最新是 8.0.81[7]。")
chk("编号越界不算引用（退回相关性判断）", k1c == "uncited", (k1c, t1c))
t2, k2 = grounding.attach(WX, ANS_WX)
chk("没引编号但对得上 → 附「系统检索结果」并写明未经逐句标注",
    k2 == "uncited" and "没逐句标注" in t2 and "weixin.qq.com" in t2, t2)
t3, k3 = grounding.attach(WX, "你这台是 i3-12100F，显存 12GB，C 盘剩 7.7GB。")
chk("对不上 → 一条都不附（第一例：本机问题挂了无关来源）", k3 == "none" and t3 == "", t3)
t4, k4 = grounding.attach({"ok": False, "items": []}, ANS_WX)
chk("没查到就什么都不加", k4 == "none" and t4 == "")

print("— 只认具体成分：共享版本号/专名才算对得上，公用中文词不算 —")
MC = {"ok": True, "query": "引擎 最新版本 更新日志", "items": [
    {"title": "Minecraft 更新日志：Java 与基岩版 · Endgame Tools",
     "url": "https://endgametools.com/zh-CN/minecraft/changelogs",
     "content": "我的世界 更新日志 版本 发布 最新"},
    {"title": "Strata 0.2.49", "url": "https://github.com/Niko1221/Strata/releases",
     "content": "Strata 0.2.49 released 13 hours ago"},
]}
ANS_S = "**Strata 最新版：v0.2.49**（2027-01-01 发布），最近几个版本：0.2.48、0.2.47。"
keep = grounding.relevant(ANS_S, MC["items"])
chk("Minecraft 更新日志不算相关（只有公用词）",
    all("minecraft" not in (i["url"] + i["title"]).lower() for i in keep), [i["title"] for i in keep])
chk("Strata 那条算相关（共享专名与版本号）",
    any("Strata" in i["title"] for i in keep), [i["title"] for i in keep])
tM, kM = grounding.attach(MC, ANS_S)
chk("挂来源时不出现 Minecraft", "Minecraft" not in tM and "endgametools" not in tM, tM)

print("— 上下文补实体：这一句只有「引擎」，实体在上一轮 —")
CTX = "llama.cpp 是 C++ 写的推理引擎。你现在跑的是 Strata，版本 0.2.49。"
pq = grounding.plan("最新版的引擎是哪个版本？", CTX)["query"]
chk("从上一轮捞到专名（llama.cpp / Strata）",
    ("llama.cpp" in pq or "Strata" in pq), pq)
pq2 = grounding.plan("微信手机端最新版本是哪个版本？", CTX)["query"]
chk("本句已有实体就不硬塞上文（微信不变成 llama.cpp）",
    "微信" in pq2 and "llama.cpp" not in pq2, pq2)

print("— 真进 system：挨着本机实况、在角色约束之前 —")
from core.agent.turn_prompt import TurnScaffold                     # noqa: E402


def scaffold(ground=""):
    sess = types.SimpleNamespace(id="t-ground", persona=None, mode="chat",
                                 ctx_ratio=1.0, abilities=None, messages=[])
    return TurnScaffold(emit=lambda ev: None, session=sess, small=False,
                        has_tools=False, tool_allow=None, max_steps=8,
                        mem_txt="", cs=context.settings({}), nothink=False,
                        lvl=1, cfg={}, ground=ground)


sys_a = scaffold(blk).system_now(max_steps=8, open_=None)["content"]
sys_b = scaffold("").system_now(max_steps=8, open_=None)["content"]
chk("system 里带资料段", "这一问的资料" in sys_a)
chk("资料段确实改变了 system", sys_a != sys_b and "这一问的资料" not in sys_b)
from core import personas as _personas                              # noqa: E402
_ptxt = _personas.block(None)
chk("资料段之后只剩角色约束（近因位仍归角色）",
    (not _ptxt) or sys_a.rfind(_ptxt) > sys_a.rfind("这一问的资料"),
    (sys_a.rfind("这一问的资料"), sys_a.rfind(_ptxt) if _ptxt else -1))

print("— 和收尾自检的接口：壳查过了就不算「没搜过」 —")
from core import verify as _verify                                    # noqa: E402
ANS = "我搜了一下：Qwen4-Max 是 2026-11-15 发布的[2]。"
v_no = _verify.check([], str(ROOT), answer=ANS, ask="Qwen4 什么时候发布", tool_steps=0)
v_yes = _verify.check([], str(ROOT), answer=ANS, ask="Qwen4 什么时候发布",
                      tool_steps=0, grounded=True)
chk("没托管检索时，零工具仍判「没搜过」", v_no["ok"] is False, v_no["bad"])
chk("壳真查过后放行", v_yes["ok"] is True, v_yes["bad"])

print("— 规则 D：说「核实过（不是凭记忆）」就得落到编号上 —")
PROOF = "查到了，我刚从 GitHub 官方仓库核实过（不是凭记忆）：最新版 v1.3.0。"
v_p = _verify.check([], str(ROOT), answer=PROOF, ask="最新版引擎是哪个",
                    tool_steps=2, grounded=True)
chk("说「核实过」却没标编号 → 判不过", v_p["ok"] is False, v_p["bad"])
v_p2 = _verify.check([], str(ROOT), answer=PROOF.replace("v1.3.0", "v1.3.0[1]"),
                     ask="最新版引擎是哪个", tool_steps=2, grounded=True)
chk("标了编号就放行", v_p2["ok"] is True, v_p2["bad"])

print()
print(f"通过 {ok} 项，失败 {fail} 项")
sys.exit(0 if fail == 0 else 1)
