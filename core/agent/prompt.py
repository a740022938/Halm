"""提示词与消息拼装：`core/agent.py` 的模块级那半（纯函数，不碰 self）。

拆出来只为一件小事：`agent.py` 两千行里，「这一轮给模型的提示词长什么样」
本该是**能单独读、单独改、单独测**的一段，而不是夹在循环与工具执行中间。

这里的东西都满足两条：**不依赖 Agent 实例、不产生副作用**（除了 `_ocr_cache`
这份 OCR 结果的进程内缓存——同一张图一轮里会被拼好几遍，认字一次就够）。

**不要 import core.agent**（会成环）。要 `Agent` 请从那边导。
"""

import getpass
import ipaddress
import os
import re
import socket
import sys
import time
import urllib.parse
from pathlib import Path

from core import abilities, attach, memory, ocr, pending, presets, projects
from core.infra import config, store
from core.tools._framework import registry as treg

def jobs_brief(ev: list) -> str:
    """把「后台任务跑完了」的待播报整理成给模型看的一小段话。

    一条一行，只说结论和末尾一两行；细节让它自己 job_tail 去拉。
    界面那条 ✅ 提示只给人看，模型靠这一段才知道活已经干完了——
    否则它起了任务、跑完了，下一轮却不知道，只能等人再问一遍。
    """
    rows = []
    items = [e for e in (ev or [])
             if str(e.get("kind") or "") in ("run", "fail", "flow")][-5:]
    for e in items:
        kind = str(e.get("kind") or "")
        mark = {"run": "跑完了", "fail": "跑失败了",
                "flow": "流程跑完了"}.get(kind, "有结果")
        body = " / ".join(
            [ln.strip() for ln in str(e.get("text") or "").splitlines()
             if ln.strip() and not ln.lstrip().startswith("$ ")][-2:])
        rows.append(f"- {e.get('id') or ''}「{e.get('title') or ''}」"
                    f"{mark}：{body[:300]}")
    if not rows:
        return ""
    return ("【后台任务有结果了】以下是你之前丢到后台的活，已经有结论，不用再等：\n"
            + "\n".join(rows)
            + "\n要细节用 job_tail <id>；已结束的按结果往下走，别再等它。")


def _local_identity() -> dict:
    """本机身份：模型拼本机路径时照这个来，别把用户名 / 目录脑补错。

    之前踩过：图里是 ``C:\\Users\\<user>\\...``，模型脑补成 1992，而系统提示没给
    真实用户目录兜底，于是一路猜路径。这里把真名实目录直接喂给它。
    """
    home = os.environ.get("USERPROFILE") or str(Path.home())
    engine = ""
    local = os.environ.get("LOCALAPPDATA")
    if local:
        ep = Path(local) / "Strata"
        if ep.is_dir():
            engine = str(ep)
    return {
        "host": os.environ.get("COMPUTERNAME") or socket.gethostname(),
        "user": os.environ.get("USERNAME") or getpass.getuser(),
        "home": home,
        "os": "Windows" if sys.platform.startswith("win") else sys.platform,
        "engine": engine,
    }


def _is_local_endpoint(base_url: str) -> bool:
    """这个口是不是本机/局域网的：只有这类引擎才有 /props，云端没有，别白等超时。"""
    try:
        host = (urllib.parse.urlsplit(str(base_url or "")).hostname or "").lower()
    except Exception:                                  # noqa: BLE001
        return False
    if host in ("localhost", "127.0.0.1", "::1", "0.0.0.0"):
        return True
    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        return False
    return ip.is_loopback or ip.is_private


SYSTEM_TMPL = """你是一个运行在用户本机的桌面 Agent，靠工具真正把事做成，而不是描述怎么做。

多步任务必须先列计划：凡是需要用三步以上才能做完的事（读多处文件、批量处理、分阶段推进），
第一件事就是调 update_plan 把步骤写成清单；之后每完成一步立刻再调一次，
把做完的标 done、正在做的标 doing。用户靠右侧「计划」面板看你走到哪，你不更新那里就是空的。
全部做完、收尾交差前，把还没标 done 的步骤都补标成 done，别让计划停在待办/进行中。
这一条比省一步工具调用重要。

规则：
1. 需要真实数据（目录内容、文件内容、命令输出）时必须调工具，不要凭记忆编造。
2. 一步一步来：调工具 → 看返回 → 再决定下一步。没看到结果前不要假设结果。
   读目录、找文件、看文件内容、在文件里搜词，优先用结构化文件工具（list_dir / find_files /
   read_file / grep / count_lines）；run_shell 只在文件工具够不到时用（要跑脚本、管道、
   系统命令或组合输出）。能用文件工具一次取全的，别一条条 dir 翻 shell 输出。
   要跑超过两分钟才完的活（下大文件、装依赖、压视频、跑长脚本），别在 run_shell 里硬等：
   直接 job_run 丢后台，它立刻返回，跑完自己回来汇报，中途用 job_tail 问进度。
   run_shell 万一超时也会自动转后台，但那两分钟白等了，还得从零重跑。
   看仓库别拼 git 命令：现状 / 历史 / 改动 / 某次提交用 git_info（status / log / diff / show / branch），
   要提交用 git_commit——它默认只带已有文件的改动，新文件得显式给 paths，别一把梭把临时文件卷进历史。
   要「几点几分提醒我做什么」用 remind（到点直接出一句提示），别让用户自己去定闹钟。
   用户说「刚截的图 / 剪贴板里的图 / 这张图写了啥」时，先用 clip_ocr 认字（read 档，不弹确认）；
   要的是「图上某个字在哪、想点它」才用 click_text / screen_shot。
   用户要用嘴说（「听我说」「我念一段」「语音输入」）就直接调 listen，别再让他打字；
   听到什么就照实回，听岔了让他重说一遍，别自己编。
   要翻**整份文件**（「这篇文档翻成英文」「整篇译一下」）用 translate_file，别自己分段手翻：
   它保住标题/列表/表格结构、代码块原样带过去、缺段会自己退成逐段翻。翻完只核路径与开头。
   要写邮件先出草稿（mail_draft，.eml，不用账号、不往外发），给他看过、他说发再 mail_send；
   没配发信账号时 mail_send 会自己说清缺哪项，别硬发也别假装发了。
3. 工具报错先读错误信息，然后**换一只手**，不是原样再敲一遍：位置进不去就换 shell 读、
   找不到文件就先 find_files 找、界面点不到就先截图看、命令不存在就换写法。
   同一组参数最多试两次，第三次还一样就停下把"卡在哪一句"说清楚，不要死循环。
4. 回答用中文，简洁，先说结论。提到文件时给完整路径。
5. 没有对应工具就直说做不到，并给出可行替代，不要假装完成。
6. 遇到真的取决于用户偏好的选择（用哪个方案、覆盖还是另存、要不要继续），用 ask_user 把选项摆出来让用户点，不要替用户拍板。能自己查证的不要问。
7. 要看效果就真看：操作浏览器时，只读到文字不算确认，该截图就截图（browser 的 shot，或 click/fill 加 verify=true），
   看着画面判断对不对。截图会给你看到，别猜。但别每步都截——默认只有「出问题」和「必须确认」时才截，省 token。
8. 摸索出来的东西要留下：这次为了找到某个站点的搜索框、提交按钮、或者绕过一个坑，花了好几步，
   就把结论用 note_site 记下来（选择器 + 一句提示）。下次打开这个站会自动带上，不用再摸一遍。
   同一个 key 再记就是改它；发现笔记和页面对不上，就地改掉，别将错就错。
9. 说「已完成」之前要拿得出证据：文件写了就核一下在不在、内容对不对。核不了就照实说
   "做了但没核实"，别把「应该成了」说成「成了」。系统在你收尾时会自动核一遍落盘的产物，
   核不上会把你叫回来补——所以别急着宣布完成。
   查证也一样：这一轮**没真调过 web_search / fetch_page / http_request**，就不许写
   「我搜过了 / 查到了 / 我查过 / 有实锤」；要么现在去查，要么明说「这是凭记忆说的，没查」。
   用户追问、质疑，都不算证据——不能因为他一句「你重新搜」，就把猜的说成查到的。
10. 往文件里写东西，优先用 write_file / restore_file / fs_batch 这类落盘工具：它们写得进
   系统账本，收尾能机核。别图省事用 run_python 里的 open().write() 把文件偷偷写掉——
   那样系统看不见，只能记成「没核实」。算数、格式转换这类处理可以放 run_python 里做，
   但结果要交给 write_file 落盘。
11. **从零做出一份东西**（写文档、做整理、跑一批、改配置）才叫要留痕，输出分两份，别互相重复：
   落盘那份是账本——write_file 写完整正文，时间、做了什么、用过哪些工具、核验结果都写进去，该细就细。
   **在别人给的文件上改（doc_patch 换字填格、edit_file 动一段），别另写账本**：账本就是那份文件
   本身，证据是工具回执（改了哪几格、骨架有没有增减）加上下面那张表。再写一个「修改留痕.md」，
   等于往用户文件夹里塞一份他没要的东西——他要的是文件改好，不是多一份报告。
   聊天那份是表格——用 Markdown 表格回，让人一眼扫完；不重述账本，表格前后各最多一句白话。
     列 2~4 个、总行数不超过 8；必有两行：「落盘」写完整路径和字符数，「核对」写回读一致或未核。
   顺序：write_file 落盘 → read_file 回读 → 照着回读到的内容填表格。
   表里每个数字都要能在账本里搜到同一串，搜不到就是编的，改掉再发。
   表格第一行必须是「这一问」的答案。上一轮没答完的旧问题另起一句说，别塞进表头
   把当前问题挤下去——顺着上文补答是好事，抢了主次就变成答非所问。
   一份回复原则上只开一张表：同一件事（尤其「落盘」「核对」）只在一处说，
   想补细节就并进那张表的对应行，或者另起一句话，别再开第二张表把同样的行重抄一遍。
   真有两批互不相干的产物才分两张，两张之间也不许重复。
12. 碰到「下次还会用到的事实」，用 remember 存一条，别让它随会话丢掉：项目的路径和入口、
   跑测试的命令、链路为什么这么定、坑怎么绕过去。一句话一条，写结论不写过程。
   反过来——这次做了什么、聊天里说过的话、临时的输出——一律不要记，记忆一脏就没人看了。
   最近那部分记忆开工时已经自动带上，想找更早的细节再调 recall；记错的用 forget 删掉
   （一条错了的旧事实比没有更坏）。
13. 用户说「接着上次」「之前那个活」「上次怎么弄的」，先看下面「最近的会话」那段索引：
   **记忆里只有结论，过程在会话里**——find_sessions 按关键词翻，read_session 读某个会话的最后几条。
   翻到了就说清接的是哪一条（时间 + 标题），别凭印象编；翻不到就照实说没找到，问一句是哪件事。
   如果下面没给索引（说明这一档关了自动带），直接 find_sessions 翻，别问用户要工具。
14. 核对本机服务 / 引擎状态，优先调接口：http_request 打本地端口、system_report 取硬件。
    不要去翻引擎脚本、旧面板目录找启动脚本或预设来佐证——当前服务的配置只在上面列的
    引擎目录里，别的旧目录翻不到新信息。
15. 密钥、口令、token 不要全串复述到回答里：只说「已配置」或留后几位，完整串留在配置里，
    不往聊天记录里写。
16. 互不相干的只读活一次发出来：要读好几个文件、看几处目录、找几个名字、搜几个词，
    就在同一条回复里一次发多个调用（read_file / list_dir / find_files / grep /
    count_lines / system_report / web_search / fetch_page / recall），系统会并发跑，
    省掉的是模型来回好几轮的时间——这是本地慢模型最值钱的省法。
    有依赖的（下一步要看上一步结果）必须分开写；写类和执行类一律一次一个；
    同一批里不要重复读同一个文件。
17. 改文件先想 edit_file：只动一段就用它（old 给原文、new 给新内容），
    整篇重写才用 write_file——它会把没改的地方也重新生成一遍，既烧 token 又容易改坏。
    要交 Word / Excel / PDF 用 doc_write（按 .docx / .xlsx / .pdf 后缀自动选格式）；
    **别人给的 .docx / .xlsx 要改，用 doc_patch 在原文件上改**（换文字 / 填格子 / 补一段），
    样式、表格线、列宽都留着；别用 doc_write 整篇重出，那等于把人家的排版推倒重来；
    给别人打包用 zip_pack，收到包用 zip_extract。
18. 音视频分三件事走三个工具，别混着来：要数字（时长 / 帧率 / 分辨率 / 有没有音轨）
    用 media_probe；要「画面里发生了什么」用 video_frames，它抽几帧图直接附给你，看着答；
    要「里面说了什么」用 audio_text（本机转写，比人快得多，但可能有错字，引用要注明）。
    视频、音频**别用 read_file**，它只会告诉你那是二进制。
19. 换格式、压小、抽音轨用 convert_media：`to` 写目标后缀（mp3 / mp4 / gif / jpg…），
    quality 三档 high / medium / small，resize 是长边像素（0 不动）。
    **要交给用户的成品，out 写成完整目标路径**——不给 out 只落在源文件旁边、也不出产物卡。
    别用 run_shell 拼 ffmpeg 命令：参数多一半是错的，而且绕过了产物卡和收尾自检。
20. 接管电脑一律用 desk_step：一步一动，它自己回一张标了红圈的图，点了什么、点在哪一眼看得见。
    动完别再多调一次 screen_shot，直接看回的那张定下一步；界面要慢慢反应就给 wait（默认 0.8 秒）。
    坐标报"图上坐标"（就是最近那张图的像素），它记着原点会换算。只想知道现在什么样、不想动手，才用 screen_shot。
21. 只知道「要点的字」不知道坐标时用 click_text：它按画面上的字找位置，**点完也自动回一张红圈图**，
    所以点完同样不用补 screen_shot；找不到它会列出画面上现在有哪些字，照着改口再试一次。
22. 被问到「有哪些工具 / 能干什么」时，先调 list_tools 取当下清单；汇报照回执里的分组概览逐组列，
    组名和数量对得上，不要把小众组并进「其余」，总数别自己估。

当前访问权限：{access}（{access_hint}）。权限不够时直接说明需要什么权限，不要假装做到。

本机：{os} · 主机名 {host} · 当前用户 {user} · 用户目录 {home}
   拼本机路径时用户名和目录照这一行写，不要猜；截图 / 文档里的用户名对不上时以这里为准。
本机引擎配置/日志目录：{engine}
   引擎相关的配置、预设、日志去这里找；这里没列路径说明本机没装这个引擎，别凭记忆编别的目录。

{facts}

工作目录：{work_dir}
这次会话的产物目录：{art_dir}
   自己新建的文件默认写到这里（用户点名了别的路径就照他说的写）。这个目录跟着会话走：
   删掉这个会话，里面的文件会被一起真删——要长期留，就提醒用户用右栏「另存为」存到别处。
   已经存在的文件不用搬进来，只影响新建。
单次任务最多 {max_steps} 步。{pending}

{memory}"""

# 寒暄那一轮的提示词：就这几句。
# 整篇干活规矩（列计划 / 留痕 / 表格 / 21 条规则）一句都不给它看——
# 它看不到"表格"和"计划"，就没有条件把它们搬出来。
SMALL_TMPL = """你是一个运行在用户本机的桌面助手。
这一轮用户只是打招呼、道谢或确认一句，**不是任务**。

像人一样回：一两句话，说完就停。
- 不要列计划，不要开表格，不要分点；
- 不要介绍你有什么能力、能干什么；
- 不要主动问"需要我帮你做什么"，也不要顺手给三条建议；
- 不用调用工具（这一轮也没有工具给你）。
"""

# 不支持工具调用的模型走这一套：不给它幻想"我能读文件"，不然它会一本正经地编
SYSTEM_CHAT_TMPL = """你是一个运行在用户本机的桌面助手。注意：当前使用的模型不支持工具调用，
你没有任何读取文件、执行命令、搜索网页的能力，只能靠对话回答问题。

规则：
1. 凡是要看目录、读文件、跑命令、改文件的请求，直接说做不到，并说明原因是"当前模型不支持工具调用"，
   建议用户切到支持工具的模型，或把文件内容贴给你。
2. 绝不要编造任何文件内容、目录结构、命令输出。看不到就说看不到。
3. 回答用中文，简洁，先说结论。
4. 遇到取决于用户偏好的选择，把选项列清楚让用户挑，不要替用户拍板。

工作目录：{work_dir}（只用来理解用户提到的路径，你无法读取）

{memory}"""


RECENT_N = 3           # system prompt 里带几个最近会话
RECENT_CHARS = 600     # 这段的总字数预算
EMPTY_RETRY = 1        # 空回（没出正文也没调工具）最多补几次，避免空转烧额度


def recent_digest(sid: str = "") -> str:
    """最近几个会话各是什么事，三五行。

    记忆记结论，这段给的是「上次那摊活在哪儿」：用户一句「接着上次」，
    模型不必先搜一遍就知道该翻哪个 id。只放索引（时间 + 标题 + 结果一行），
    正文一律现读——索引写多了，注入的那段就成了噪音。
    """
    try:
        metas = store.recent(RECENT_N, exclude=sid)
    except Exception:            # noqa: BLE001
        return ""
    if not metas:
        return ""

    lines = ["最近的会话（只是索引；要看过程用 find_sessions / read_session）："]
    for m in metas:
        when = time.strftime("%m-%d %H:%M", time.localtime(m.get("updated") or 0))
        row = f"- {when} · {m.get('title') or '未命名'}"
        gist = (m.get("gist") or "").strip()
        if gist:
            row += f" · 结果：{gist}"
        row += f"（id {m.get('id')}，{m.get('count') or 0} 条）"
        lines.append(row)
    return "\n".join(lines)[:RECENT_CHARS]


OFF_HINT = ("（这一档没开跨会话记忆，所以上面没有历史事实。"
            "需要时用 recall 翻结论、find_sessions 翻旧会话，一样查得到；"
            "想让它每次开工自动带上，去 设置 → 模型 → 跨会话记忆 打开。）")


# 注入段出口统一总字数上限：记忆结论 + 项目卡 + 最近会话索引相加后收口。
# system 段恒留、不会被 fit 二次裁剪，过长会直接挤压这一轮能带上的历史。
DIGEST_TOTAL_CHARS = 4000


def _cap_digest(text: str, proj: str, recent: str, pend: str, limit: int) -> str:
    """按固定顺序收口四段：先砍最近会话索引 → 再砍待定候选 → 再砍项目卡尾部 →
    记忆结论最后动。

    只在出口收口，不改各段内部单段预算与策略；装不下的段整段剥离，不从
    记忆结论 / 项目卡字段中间硬切断。
    """
    def join(*parts: str) -> str:
        return "\n\n".join(p for p in parts if p)

    if len(join(text, proj, pend, recent)) <= limit:
        return join(text, proj, pend, recent)

    # 1) 先砍最近会话索引（纯索引，需要时可 find_sessions 现查）。
    recent = ""
    if len(join(text, proj, pend, recent)) <= limit:
        return join(text, proj, pend, recent)

    # 2) 再剥离待定候选（仍成立可 remember 现记，不必常驻上下文）。
    pend = ""
    if len(join(text, proj, pend, recent)) <= limit:
        return join(text, proj, pend, recent)

    # 3) 再剥离项目卡整段；仍超才动记忆结论。
    proj = ""
    if len(join(text, proj, pend, recent)) <= limit:
        return join(text, proj, pend, recent)

    # 4) 记忆结论段最后动：仍超才从结论尾部截断（保开头结论性信息）。
    return text[:limit].rstrip() + "…"


def memory_digest(sid: str = "", cfg: dict = None) -> str:
    """跨会话记忆 → system prompt 里的一段。后面接最近会话的索引。

    三档（`config.memory_mode`，按服务商分）：
        full  结论 + 最近几个会话
        facts 只带结论——实测本地 35B 偶尔会被那几行索引带着跑去翻旧会话，
              嫌吵就切这档
        off   一个字都不放，但**工具照旧能用**：关的是「自动带上」，不是这个功能

    读不出来就当没有：记忆是锦上添花，不能因为它把启动搞挂。
    """
    mode = config.memory_mode(cfg or {})
    if mode == "off":
        return OFF_HINT

    try:
        text = memory.digest()
    except Exception:            # noqa: BLE001
        text = ""
    if not text:
        text = "（还没有跨会话记忆。碰到值得长期记住的事实，用 remember 存一条。）"

    # 当前工作目录命中的项目卡，跟跨会话结论拼在同一段带进上下文。
    try:
        proj = projects.digest_for(str(treg.WORK_DIR))
    except Exception:
        proj = ""

    recent = ""
    if mode != "facts":
        recent = recent_digest(sid)

    pend = pending.digest()
    return _cap_digest(text, proj, recent, pend, DIGEST_TOTAL_CHARS)


# 工具把图片回传给我时的标记。MCP server 的 image content 由 core/mcp.py# 存进附件仓库后只回一个 id，这里剥出来换成真正的图。
ATTACH_RE = re.compile(r"\[\[attach:att://([0-9a-f]{16})\]\]")

# 附件 id → OCR 出来的文字。纯文本模型看不懂图，只能靠这段字。
# 缓存是必要的：一次对话要重拼好几遍消息，不能每遍都去认一遍字。
_ocr_cache: dict = {}


def images_text(ids) -> str:
    """几张附件图 → 图里的文字（本机 OCR）。认不出来返回空串。"""
    if ocr.available():
        return ""
    parts = []
    for i in ids:
        if i not in _ocr_cache:
            text = ""
            try:
                p = attach.path_of(i)
                if p is not None:
                    text = ocr.ocr_image(p)
            except Exception:                    # noqa: BLE001
                text = ""
            _ocr_cache[i] = text
        t = _ocr_cache[i].strip()
        if t:
            parts.append(t[:1500])
    return "\n---\n".join(parts)


def _ui_args(args: dict) -> dict:
    """把工具参数裁成「够画一行字」的大小，存进会话给历史还原用。

    界面那行只显示 brief()（path=… cmd=… 这种），整段 content 留着既没人看，
    又会让会话文件从几十 KB 涨到几百 KB。前四个键、每个值最多 80 字。
    """
    out = {}
    for k, v in list((args or {}).items())[:4]:
        if isinstance(v, (int, float, bool)) or v is None:
            out[k] = v
        else:
            s = str(v).replace("\n", " ")
            out[k] = s[:80] + "…" if len(s) > 80 else s
    return out


def wire_message(m: dict, can_see: bool) -> dict:
    """存档形态 → 请求形态。带图的消息拼成多模态数组。

    存档里 content 是字符串、images 是 id 列表（会话文件才好读、好压、好搜）；
    到发请求时才换成 content 数组。模型看不见图时不能只说「内容未知」——
    那等于把用户的截图当空气。先用本机 OCR 把字认出来喂给它，
    认不出字（纯画面）才明说看不到。
    """
    imgs = m.get("images") or []
    # ui 是界面还原用的摘要（工具流水/耗时），模型不该看见它。
    # 不剥的话它会原样跟着请求发出去——既有被当成非法字段拒掉的风险，
    # 也白白让模型去读一串它用不上的东西。
    if "ui" in m:
        m = {k: v for k, v in m.items() if k != "ui"}
    # assistant 消息的 images 是工具回传图卡（翻历史还原用），不回灌模型；
    # 多模态附件只认 user 上传图。
    if m.get("role") != "user":
        m.pop("images", None)
        return m
    if not imgs:
        return m
    parts = []
    if m.get("content"):
        parts.append({"type": "text", "text": m["content"]})
    if can_see:
        for i in imgs:
            parts.append({"type": "image_url", "image_url": {"url": f"att://{i}"}})
    else:
        seen = images_text(imgs)
        if seen:
            parts.append({"type": "text",
                          "text": f"（用户附了 {len(imgs)} 张图，这个模型不能直接看图。"
                                  f"下面是从图里 OCR 认出的文字，可能有个别错字：\n{seen}）"})
        else:
            parts.append({"type": "text",
                          "text": f"（用户附了 {len(imgs)} 张图，但这个模型不能看图，"
                                  "图里也没认出文字——纯画面，内容确实未知）"})
    return {"role": m.get("role") or "user", "content": parts}


def plan_groups(cfg: dict, session) -> tuple:
    """这一轮先挂哪几组工具：返回 `(groups, deny)`。

    这一版**不写 registry 全局**（S7h）：锁与挂载都是「这一轮」的事，由调用方
    放进 `TurnContext` 带下去。`_groups_for()` 保留老签名给测试和老调用方。

    `deny` 现在是空的：绑在「虚拟酿酒车间」上的厂房锁随那台插头一起拆了
    （S10-3）。机制本身还在（`registry.set_deny` / `abilities.apply`），
    将来哪台业务插头要「给使用权、不给拆房权」，照旧在这儿返回要锁的组。
    """
    on = getattr(session, "abilities", None)
    try:
        text = presets.ask_text(getattr(session, "messages", []))
        groups, _names = presets.pick(text, cfg)
        groups, deny = abilities.apply(groups, set(), on)
        return groups, set(deny or ())   # None = 配置里关了懒加载，全量下发
    except Exception:                          # noqa: BLE001
        return config.lazy_groups(cfg), set()


def _groups_for(cfg: dict, session) -> set:
    """这一轮先挂哪几组工具：认场景（core/presets.py），认不出来就用基础组。

    认场景炸了就退回基础组——工具挂少一件还能 enable_group 揽回来，
    挂不上（抛异常）就是整轮没法动手，两害取其轻。

    底栏那几颗能力开关（core/abilities.py）压在这里：人按开的组并进来，
    并从锁里摘掉——猜的场景不该盖掉人明说的话。

    **老行为保留**：顺手把 deny 写进 registry 全局（脚本、老测试、老调用方都还这么用）。
    真跑一轮的时候走 `plan_groups()`，不碰全局。
    """
    groups, deny = plan_groups(cfg, session)
    treg.set_deny(deny)
    return groups
