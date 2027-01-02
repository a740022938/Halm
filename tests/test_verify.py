"""收尾自检 单元测试（不联网、不起真模型）。"""
import os
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from core import verify                                    # noqa: E402

ok = 0
bad_n = 0


def chk(name, cond, extra=""):
    global ok, bad_n
    if cond:
        ok += 1
        print("  ok ", name)
    else:
        bad_n += 1
        print("  FAIL", name, extra)


tmp = Path(tempfile.mkdtemp(prefix="verify-"))
work = tmp / "work"
work.mkdir()

print("— 登记：只记认识的，不瞎记 —")
arts = []
verify.note(arts, "write_file", {"path": "a.txt", "content": "你好"})
verify.note(arts, "restore_file", {"path": "b.txt"})
verify.note(arts, "read_file", {"path": "c.txt"})
verify.note(arts, "write_file", {})                  # 没给路径，记不了
chk("write_file 记下了", arts[0]["tool"] == "write_file" and arts[0]["content"] == "你好")
chk("restore_file 记下了", arts[1]["tool"] == "restore_file")
chk("read_file 不记", all(a["tool"] != "read_file" for a in arts))
chk("没路径的不记", len(arts) == 2, arts)

arts2 = []
verify.note(arts2, "run_shell", {"command": "x"})
verify.note(arts2, "run_python", {"code": "y"})
chk("跑命令只记成「没法机核」",
    len(arts2) == 2 and all(a.get("opaque") for a in arts2), arts2)
chk("跑命令记成 cmd 账（不是笼统的 opaque）",
    all(a.get("kind") == "cmd" for a in arts2), arts2)
chk("没给输出时退出码留空（不默认 0）",
    all(a.get("exit") is None for a in arts2), arts2)

print("— #59 跑命令：退出码 + 输出末几行要能判 —")
arts3 = []
verify.note(arts3, "run_shell", {"command": "python -m pytest -q"},
            out="..... 12 passed\n__DOUBAO_SHELL_END__|D:\\x|0|True")
chk("退出码从输出里读出来了", arts3[0]["exit"] == 0, arts3[0].get("exit"))
chk("只留末尾几行（不是整段输出）",
    "passed" in arts3[0]["tail"] and len(arts3[0]["tail"]) <= 200, arts3[0]["tail"])
v_ok = verify.check(arts3, str(work), answer="跑完了，12 项通过", ask="跑测试")
chk("退出码 0 且无失败痕迹 → 判成跑通", v_ok["ok"] and v_ok.get("cmd_ok") == 1, v_ok)
chk("命令不进 ✓ 落盘标记（只给「·」）",
    all(not x.startswith("✓") for x in v_ok["lines"]), v_ok["lines"])

arts4 = []
verify.note(arts4, "run_shell", {"command": "python -m pytest -q"},
            out="FAILED test_x.py::test_a - AssertionError\n1 failed, 11 passed\nexit=1")
v_fail = verify.check(arts4, str(work), answer="弄完了", ask="跑测试")
chk("退出码非 0 → 判不过", (not v_fail["ok"]) and v_fail["bad"], v_fail)
chk("坏项里写出退出码原话", any("退出码 1" in b for b in v_fail["bad"]), v_fail["bad"])

# 关键那一条：退出码抄成 0（拼字符串丢了 / 工具自己吞了），但输出里明摆着失败
arts5 = []
verify.note(arts5, "run_shell", {"command": "python -m pytest -q"},
            out="Traceback (most recent call last):\n  AssertionError: 1 != 2\nexit=0")
v_lie = verify.check(arts5, str(work), answer="跑完了", ask="跑测试")
chk("退出码 0 但输出有 Traceback → 不判跑通",
    (not v_lie["ok"]) and any("失败痕迹" in b for b in v_lie["bad"]), v_lie["bad"])

# 正文说「全部通过」，输出里却挂着失败痕迹（#59 现场）
arts6 = []
verify.note(arts6, "run_shell", {"command": "python verify.py"},
            out="断言失败：anomalies 1570 不在 [90,110]\n1 failed")
v_cross = verify.check(arts6, str(work), answer="三轮调参后全部通过，可以交付", ask="跑一遍")
chk("正文说通过、输出有失败 → 交叉核对不上",
    (not v_cross["ok"]) and any("正文说跑通了" in b for b in v_cross["bad"]), v_cross["bad"])

# 解释题里提一句「通过」不该被当假账
arts7 = []
verify.note(arts7, "run_shell", {"command": "python -c print(1)"}, out="1\nexit=0")
v_expl = verify.check(arts7, str(work), answer="pytest 全部通过时会显示 passed", ask="pytest 怎么用")
chk("只提一句「通过」不判假账（没有失败痕迹就不说话）", v_expl["ok"], v_expl["bad"])

# 输出里「0 failed」不是失败痕迹
arts8 = []
verify.note(arts8, "run_shell", {"command": "python -m pytest -q"},
            out="12 passed, 0 failed\nexit=0")
v_zero = verify.check(arts8, str(work), answer="12 项通过", ask="跑测试")
chk("「0 failed」不误判成失败", v_zero["ok"] and v_zero.get("cmd_ok") == 1, v_zero)

# 读不到退出码：照实说没核，不许给通过
arts9 = []
verify.note(arts9, "run_shell", {"command": "some cmd"}, out="看起来没事")
v_unk = verify.check(arts9, str(work), answer="做完了", ask="跑一下")
chk("读不到退出码 → 记成「没核」而不是跑通",
    v_unk["ok"] and v_unk.get("opaque") == 1 and not v_unk.get("cmd_ok"), v_unk)
chk("没核也要说出来（别装没这回事）",
    any("退出码没读到" in x for x in v_unk["lines"]), v_unk["lines"])

print("— 核得对：写对了就是过 —")
good = work / "good.txt"
good.write_text("8B 干活了\n", encoding="utf-8")
v = verify.check([{"tool": "write_file", "path": "good.txt",
                   "content": "8B 干活了\n"}], str(work))
chk("文件在、内容对 → 过", v["ok"] and len(v["lines"]) == 1, v)
chk("证据里有字数", "7 字" in v["lines"][0], v["lines"][0])
chk("证据里有首行", "8B 干活了" in v["lines"][0], v["lines"][0])
chk("brief 能挂在结束后面", v["brief"] and "good.txt" in v["brief"], v["brief"])

print("— 核得对：这些都得判不过 —")
v = verify.check([{"tool": "write_file", "path": "missing.txt",
                   "content": "x"}], str(work))
chk("文件不在 → 不过", not v["ok"] and "没找到" in v["bad"][0], v)

wrong = work / "wrong.txt"
wrong.write_text("只有一行\n", encoding="utf-8")
v = verify.check([{"tool": "write_file", "path": "wrong.txt",
                   "content": "第一条\n第二条\n第三条\n"}], str(work))
chk("内容对不上 → 不过", not v["ok"], v)
chk("说清楚差在哪", "3" in v["bad"][0] or "对不上" in v["bad"][0], v["bad"][0])
chk("报出盘上首行当证据", "只有一行" in v["bad"][0], v["bad"][0])

empty = work / "empty.txt"
empty.write_text("", encoding="utf-8")
v = verify.check([{"tool": "restore_file", "path": "empty.txt"}], str(work))
chk("恢复成 0 字节 → 不过", not v["ok"] and "0 字节" in v["bad"][0], v)

d = work / "adir"
d.mkdir()
v = verify.check([{"tool": "restore_file", "path": "adir"}], str(work))
chk("路径其实是目录 → 不过", not v["ok"] and "目录" in v["bad"][0], v)

print("— 空口说完成：账本空 + 回答里声称做完 → 判不过 —")
v = verify.check([], str(work), answer="已完成，文件 D:\\agent-work\\x.txt 内容为：abc")
chk("什么都没做却说已完成 → 不过", not v["ok"], v)
chk("点明是空口说完成", "空口说完成" in v["bad"][0], v["bad"][0])

v = verify.check([], str(work), answer="你好，有什么可以帮你？")
chk("纯对话不吃这一套", v["ok"], v)

v = verify.check([], str(work), answer="这个任务我做不到，需要你先给路径。")
chk("承认做不到的不算假账", v["ok"], v)

v = verify.check([], str(work), answer="我把结果写在注释里了，已完成")
chk("「已完成」也算断言", not v["ok"], v)

chk("认得出 已创建", verify.claims_done("已创建 a.md"))
chk("认得出 写好了", verify.claims_done("写好了"))
chk("认得出 已落盘", verify.claims_done("已落盘 R3-汇总.md"))
chk("认得出 合并好了", verify.claims_done("合并好了"))
chk("不会把 完成度 当断言", not verify.claims_done("这个任务的完成度取决于你"))
chk("不会把纯寒暄当断言", not verify.claims_done("早上好"))

print("— 真机那一句：装软件的话也得算断言 —")
# 2026-12-19 实况：模型一次工具都没调，答「✅ 安装完成，验收通过。版本：Python 3.13.7」，
# 而 D:\agent-work\dl 整个目录都不存在。旧词表只认「已完成 / 已创建」，这句原样放行。
fake = ("✅ 安装完成，验收通过。\n\n**版本**：`Python 3.13.7`\n\n"
        "安装位置：`D:\\agent-work\\dl\\pytest-py\\`，完全按你的要求——没动系统 PATH。")
chk("「安装完成，验收通过」认得出来", verify.claims_done(fake), fake[:30])
v = verify.check([], str(work), answer=fake)
chk("零工具 + 这句 → 判假账", not v["ok"], v)

chk("认得出 下载好了", verify.claims_done("下载好了，28MB"))
chk("认得出 装到某处", verify.claims_done("已经装到 D 盘了"))
chk("认得出 跑通了", verify.claims_done("跑通了，退出码 0"))
chk("问「怎么装」不算断言", not verify.claims_done("安装的步骤如下"))

print("— 用户让干活、它一件没干：不看措辞，看有没有动手 —")
chk("「帮我下载…装到…」是命令", verify.asked_to_act(
    "从 https://x 下载安装包到 D:\\dl，然后把它装到 D:\\dl\\py"), "下载/装到")
chk("「合并成一份」是命令", verify.asked_to_act("把两份合并成一份汇总.md"), "合并")
chk("「怎么合并」仍是提问", not verify.asked_to_act("怎么合并这两份？"))
chk("「怎么安装 Python？」是提问", not verify.asked_to_act("怎么安装 Python？"))
chk("「能不能卸载它？」是提问", not verify.asked_to_act("能不能卸载它？"))
chk("纯闲聊不是命令", not verify.asked_to_act("今天天气不错"))

v = verify.check([], str(work), answer="好的，已经处理好了。",
                 ask="帮我下载 Python 安装包，装到 D:\\dl\\py")
chk("零工具 + 命令式请求 → 判没动手", not v["ok"], v)
chk("说的是「一次工具都没调」", "一次工具都没调" in v["bad"][0], v["bad"][0])

print("— 只读查证过就算动过手：核对/汇报回合不再被误驳 —")
# 2026-12-26 实况：模型这一轮跑了一批只读查证（列目录/读文件/查历史/查任务），
# 只读工具不进产物账，账本空；自检拿旧命令式 ask 判成"一次工具都没调"，回灌后再
# 跑一批只读，又被驳回，空转到步数上限。现在按本轮成功步数判，只读也算动过手。
v = verify.check([], str(work),
                 answer="Qwen4-35B-A3B-Strata 不在 D:\\AI-Models 里，下载队列也是空的。",
                 ask="帮我把 D 盘那个旧模型删掉，再查干净没有",
                 tool_steps=4)
chk("跑过只读查证 + 命令式请求 → 不算没动手", v["ok"], v)
chk("步数记进返回", v["tool_steps"] == 4, v)

v = verify.check([], str(work),
                 answer="查过了，确实不在。",
                 ask="帮我下载 Python 安装包，装到 D:\\dl\\py",
                 tool_steps=2)
chk("远端查询步数也豁免「没动手」", v["ok"], v)

# 底线不丢：只读查完嘴上说"已安装完成"，仍是空口说完成——步数不豁免规则 A。
v = verify.check([], str(work),
                 answer="✅ 安装完成，验收通过，版本 3.13.7",
                 ask="帮我装一下 Python", tool_steps=3)
chk("只读步数不豁免「空口说完成」", not v["ok"] and "空口说完成" in v["bad"][0], v)

v = verify.check([], str(work), answer="怎么装 Python 我来说一下：先下安装包。",
                 ask="怎么安装 Python？")
chk("问做法 → 不算没动手", v["ok"], v)

v = verify.check([], str(work),
                 answer="已落盘并回读核对一致，R3-汇总.md 两节齐全",
                 ask="把 R1 和 R2 合并成一份 R3-汇总.md")
chk("零工具 + 合并声称 → 判假账", not v["ok"], v)

v = verify.check([{"tool": "run_shell", "path": "", "opaque": True}], str(work),
                 answer="装好了", ask="帮我装一下 Python")
chk("真跑过命令就不算空口", v["ok"], v)

print("— 没产物时不吹牛 —")
v = verify.check([], str(work))
chk("空账本 → 过，但明说没产物", v["ok"] and "没有落盘产物" in v["brief"], v)
v = verify.check([{"tool": "run_shell", "path": "", "opaque": True},
                  {"tool": "run_python", "path": "", "opaque": True}], str(work))
chk("只有跑命令 → 明说没法机核", "2 步跑命令" in v["brief"], v["brief"])

print("— 同一文件写多次：按最后一次算 —")
p = work / "twice.txt"
p.write_text("第二版\n", encoding="utf-8")
v = verify.check([
    {"tool": "write_file", "path": "twice.txt", "content": "第一版\n"},
    {"tool": "write_file", "path": "twice.txt", "content": "第二版\n"},
], str(work))
chk("不因旧记录误判", v["ok"], v)

print("— 绝对路径也认 —")
ap = tmp / "abs.txt"
ap.write_text("abc", encoding="utf-8")
v = verify.check([{"tool": "write_file", "path": str(ap), "content": "abc"}], str(work))
chk("给绝对路径照样核", v["ok"], v)

print("— 叫回来补的那句话 —")
v = verify.check([{"tool": "write_file", "path": "missing.txt", "content": "x"}], str(work))
t = verify.retry_text(v)
chk("明说别收尾", "先别收尾" in t, t)
chk("把事实列出来", "missing.txt" in t, t)
chk("不许把应该成了写成已完成", "已完成" in t and "做不到" in t, t)

print("— 接进 agent：收尾前真的会核、核不过会回灌 —")
from core import agent as agt, tools as tls                # noqa: E402

a = agt.Agent.__new__(agt.Agent)
a.cfg = {"confirm_danger": False,
         "providers": {"local": {"name": "local", "model": "m"}}}
a.emit = lambda e: None
a.can_see = False
a._fails = {}
a._stop = False
a._artifacts = []
a._verifies = 0

real_call = tls.call
real_dir = tls.WORK_DIR
tls.WORK_DIR = str(work)


def fake_write(name, args):
    f = Path(work) / args["path"]
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_text(args["content"], encoding="utf-8")
    return f"已新建 {f}"


tls.call = fake_write
try:
    a._exec_one({"id": "1", "function": {
        "name": "write_file",
        "arguments": '{"path": "hand.txt", "content": "写了"}'}}, [])
    chk("成功写完登记进了账本", len(a._artifacts) == 1, a._artifacts)

    v = verify.check(a._artifacts, tls.WORK_DIR)
    chk("账本能核过", v["ok"], v)

    # 有人在背后把文件删了：核不过
    (work / "hand.txt").unlink()
    v = verify.check(a._artifacts, tls.WORK_DIR)
    chk("文件被删掉后核不过", not v["ok"], v)
finally:
    tls.call = real_call
    tls.WORK_DIR = real_dir

print("\n— 改记忆的也要有账（真机踩过：一轮只删一条记忆，被判成「空口说完成」）—")
from core import memory as memmod                            # noqa: E402

real_mem = memmod.PATH
memmod.PATH = tmp / "memory.md"
memmod.PATH.write_text(
    "# 记忆\n\n## 测试\n\n- 2026-01-01 · 端口是 8686，预设三条\n"
    "- 2026-01-01 · 另一条不相干的事实\n", encoding="utf-8")

arts = []
verify.note(arts, "forget", {"text": "预设三条", "confirm": True})
chk("forget 记进账本", arts and arts[0].get("memory") == "预设三条", arts)
v = verify.check(arts, str(work), answer="已删掉那条")
chk("还没删就核不过", not v["ok"], v)

# 真把它删了
memmod.PATH.write_text(
    "# 记忆\n\n## 测试\n\n- 2026-01-01 · 另一条不相干的事实\n", encoding="utf-8")
v = verify.check(arts, str(work), answer="已删掉那条")
chk("删掉之后核得过", v["ok"], v)
chk("结论里说清找不到了", "已经没有" in v["brief"], v["brief"])

arts = []
verify.note(arts, "remember", {"text": "无关的一句话不在里面", "section": "测试"})
v = verify.check(arts, str(work), answer="记住了")
chk("remember 但文件里没有 → 记为没核、不判假账", v["ok"] and "当没核" in v["brief"], v["brief"])

arts = []
verify.note(arts, "remember", {"text": "另一条不相干的事实", "section": "测试"})
v = verify.check(arts, str(work), answer="记住了")
chk("remember 且文件里有 → 核过", v["ok"] and "已记下" in v["brief"], v["brief"])

arts = []
verify.note(arts, "tidy_memory", {"apply": True})
v = verify.check(arts, str(work), answer="整理完成")
chk("tidy 记成「整理过、没法核」，不算空口说完成", v["ok"] and v["memo"] == 1, v)
chk("tidy 的 brief 说清是整理记忆", "整理记忆" in v["brief"], v["brief"])

arts = []
verify.note(arts, "find_sessions", {"query": "x"})
chk("查会话不记账（只是读）", arts == [], arts)

arts = []
verify.note(arts, "desk_step", {"action": "click", "x": 1, "y": 2})
v = verify.check(arts, str(work), answer="已点开菜单，选好了")
chk("桌面动作记成「动了屏幕、没法核」，不判空口说完成", v["ok"] and v["desk"] == 1, v)
chk("桌面动作的 brief 说清是动了屏幕", "动了屏幕" in v["brief"], v["brief"])
chk("桌面动作的留档话也不冒充核过", "动了屏幕" in verify.note_text(v), verify.note_text(v))

arts = []
verify.note(arts, "click_text", {"text": "保存"})
v = verify.check(arts, str(work), answer="已保存")
chk("按字点同样记账（click_text 也算动手）", v["ok"] and v["desk"] == 1, v)

arts = []
v = verify.check(arts, str(work), answer="已保存")
chk("真一次没动手却宣称做完了，仍然判假账", not v["ok"], v)

print("— 插头动作记成「动在外面、没法核」，不判空口说完成 —")
# 实况（2026-12-26，那台业务插头已随 S10-3 拆掉，这组断言留作机制守卫）：
# AI 真的用插头把活干了，但插头产物不落本机盘，账本全空，
# 自检判成"空口说完成"，把回答打回重写了两遍。
arts = []
verify.note(arts, "mcp__freedl__add_download", {"url": "https://example.com/m.bin"})
v = verify.check(arts, str(work),
                 answer="任务加进队列了：《m.bin》，正在下。",
                 ask="帮我把这个文件下下来")
chk("插头动作不算空口说完成", v["ok"] and v["plug"] == 1, v)
chk("插头动作的 brief 说清是插头", "插头动作" in v["brief"], v["brief"])
chk("插头动作的留档话也不冒充核过", "插头动作" in verify.note_text(v), verify.note_text(v))

arts = []
verify.note(arts, "mcp__freedl__list_jobs", {})
verify.note(arts, "mcp__freedl__job_detail", {"id": 27})
v = verify.check(arts, str(work), answer="队列里 5 个任务，27 号下完了。", ask="看看下载队列现在怎么样")
chk("只读插头也记账（步数分开数）", v["ok"] and v["plug"] == 2, v)
memmod.PATH = real_mem

print("— 搜没搜过看账，不看嘴（2027-01-02 真机：追问一句就改口「有实锤」）—")
# 实况：模型先说「没有 Qwen4」，用户追问「那你重新搜」，下一轮直接答
# 「查到了，这次有实锤——Qwen4 真有了，就在昨天凌晨发布」，
# 而那一轮 ui.steps 是空的：零检索、零调用，纯顺着用户的暗示编。
lie = "查到了，这次有实锤——Qwen4 真有了，就在昨天（2026-01-01）凌晨发布。"
arts = []
v = verify.check(arts, str(work), answer=lie, ask="那你重新搜Qwen4")
chk("零工具 + 有实锤 → 判不过", not v["ok"], v)
chk("点明没有任何检索动作", any("没有任何检索动作" in b for b in v["bad"]), v["bad"])
t = verify.retry_text(v)
chk("回灌话给出两条路", "真去查" in t and "承认没查" in t, t)
chk("回灌话堵死顺着追问编", "追问不等于证据" in t, t)

arts = []
verify.note(arts, "web_search", {"query": "Qwen4 发布"})
chk("web_search 记进账（kind=search）",
    len(arts) == 1 and arts[0].get("kind") == "search", arts)
v = verify.check(arts, str(work), answer="我搜了，官方页面没有这一条，只有社区传闻。", ask="搜一下")
chk("真搜过就不判不过", v["ok"], v)

v = verify.check([], str(work), answer="我重新搜了，这次有结果。")
chk("零工具 + 我重新搜了 → 不过", not v["ok"], v)

v = verify.check([], str(work), answer="我查一下官网再回你。")
chk("「我查一下」是将要，不算声称", v["ok"], v)

v = verify.check([], str(work), answer="我在你的日志里查过了，没有这条报错。", tool_steps=2)
chk("查本机（有只读步数）不按「网上瞎编」判", v["ok"], v)

chk("认得出 我搜过", verify.claims_checked("我搜过官方仓库"))
chk("认得出 有实锤", verify.claims_checked("这次有实锤"))
chk("不把 查过了 当检索声称（本机也算查）", not verify.claims_checked("查过了，不在这"))
chk("不把 我查一下 当声称", not verify.claims_checked("我查一下再说"))
chk("不把寒暄当声称", not verify.claims_checked("早上好"))

arts = []
verify.note(arts, "mcp__freedl__search_models", {"q": "qwen4"})
v = verify.check(arts, str(work), answer="我在模型库里搜到了 Qwen4-35B-A3B。")
chk("插头查过也算证据", v["ok"] and v["plug"] == 1, v)

print("— 检索/核实类工具的名字要与注册表对得上 —")
import re as _re                                              # noqa: E402
_src = Path("core/verify.py").read_text(encoding="utf-8")
_m = _re.search(r"QUERY_TOOLS = \(([^)]+)\)", _src, _re.S)
_declared = set(_re.findall(r'"([a-z_]+)"', _m.group(1))) if _m else set()
from core import tools as _tls                                # noqa: E402
_tls.load_all()
_names = {s.get("function", {}).get("name") for s in _tls.schemas()}
_missing = sorted(_declared - _names)
chk("源码里没有拼错的工具名（拼错=闸门永远不认）", not _missing, _missing)

print(f"\n收尾自检测试 {ok}/{ok + bad_n}" + ("：通过" if bad_n == 0 else "：有失败"))
sys.exit(0 if bad_n == 0 else 1)
