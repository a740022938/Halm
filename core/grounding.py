"""托管检索：事实类问题由**壳**去查，模型只读资料、不得自行补编。

**为什么要有这个模块**（S10-17）：S10-13 那道闸只能拦「假装查过」，拦不住
「真不知道就顺着用户暗示编」。实测那场会话里它调了 6 次 web_search + 4 次插头，
照样答错——因为**要不要查、用什么词查、查到的怎么引用**这三步全交给最不可靠的一环：
模型自己。关键词押偏到「Qwen3-30B-A3B」，它就有理有据地答错。

于是把这三步收进壳里（豆包那套的第一层也是这么干的：判输入，不判输出）：

    用户问 → 判要不要查（本模块 plan）→ 壳从原话抽词（query_of）
           → 壳去查（fetch，走本机 SearXNG）→ 拼成「资料」进 system（block）
           → 模型只负责读资料、组织语言 → 来源由壳拼（sources），模型编不出来

三条设计约束：
1. **判在输入侧**：只看用户这句话像不像「要外部事实」，不去猜它回答里的话术。
   「本机的事」（显存、路径、我这台机跑什么）不归这里，那是 localfacts/system_report。
2. **不许静默失败**：查不到、搜不通都要在资料段里明写「没查到」，并且禁止它补编。
3. **不压 UI 线程**：检索发生在 Agent 后台线程里，界面上先给一句状态提示。

本文件不得 import core.agent（会成环）。
"""
import re
import urllib.parse

TOP = 5                     # 每次给模型几条资料（再多是噪音，小模型会被淹）
SNIP = 300                  # 单条摘要上限

# ---------------------------------------------------------------- 判：要不要查

# 一出现就往「外部事实」偏的词。宁可多查一次，也别让它空手编。
SIGNS = (
    "最新", "现在", "今天", "昨天", "今年", "最近", "目前", "当前", "刚刚",
    "发布", "上线", "更新", "新版", "版本", "多少钱", "价格", "涨价", "降价",
    "支持不支持", "支不支持", "兼容", "能不能用", "稳不稳", "好用吗",
    "什么时候", "几月", "几号", "哪年", "哪一天", "出了吗", "有了吗",
    "查一下", "查查", "搜一下", "搜搜", "联网", "网上", "新闻", "公告", "官网",
    "有没有", "是不是真的", "真的吗", "靠谱吗", "对比", "哪个好", "推荐",
    "参数", "规格", "配置要求", "教程", "怎么安装", "怎么用",
)

# 问「本机」的事：这类走 localfacts / system_report，不该往外网跑。
LOCAL = ("本机", "这台", "我电脑", "我的电脑", "我的机", "本地", "我这里",
         "显存", "内存占用", "我的盘", "c盘", "d盘", "e盘", "工作目录")

# 「你当前的设备是啥」这类**问的是我们这台机**，靠 LOCAL 那串词一个都不命中
# （原文里没有「本机」「这台」），却命中「当前」这个时间信号，于是被拖去搜——
# 搜回来一堆 Apple 支持 / Windows 版本 / 招商随行的垃圾，还被当来源挂到回答屁股上。
# 这是托管检索上线后第一例真实误判，所以把「这是在问自己」这件事单独列出来：
ASK_LOCAL = ("你当前", "你现在的设备", "你的设备", "你的配置", "你用什么", "你用的什么",
             "你这台", "你现在这台", "跑在什么", "这机器", "这电脑")

# 干活类（写、画、改、跑）不需要联网查资料；说的是"做东西"不是"问事实"。
DOING = ("帮我写", "写一个", "写个", "生成", "画一", "画个", "翻译", "改一下",
         "改改", "润色", "总结一下这", "整理一下我", "跑一下", "执行", "重命名",
         "压缩", "解压", "删除", "移动到")

# 一眼就知道不用查的短话
SMALL = ("你好", "hi", "hello", "在吗", "谢谢", "晚安", "早安", "哈哈", "嗯", "ok")


def _has(text: str, words) -> str:
    for w in words:
        if w in text:
            return w
    return ""


def plan(ask: str, ctx: str = "") -> dict:
    """判这一问要不要壳替它查。返回 {on, why, query}。

    只判**输入**：这句话要的是外部事实，就查。判错的代价不对称——
    多查一次只是慢十几秒，漏查一次就是它开始编。
    `ctx` 是最近几轮的原文：只有代词/大类（「它」「那个引擎」）时，
    实体得从那里捞，不然抽出来的 query 是空转的。
    """
    t = (ask or "").strip()
    low = t.lower()
    if not t:
        return {"on": False, "why": "空问题", "query": ""}

    if len(t) <= 6 and any(s in low for s in SMALL):
        return {"on": False, "why": "寒暄/短话", "query": ""}

    hit_doing = _has(t, DOING)
    hit_sign = _has(t, SIGNS)
    hit_local = _has(t, LOCAL) or _has(t, ASK_LOCAL)

    # 本机的事：除非同时明确说要「网上/新闻/最新」
    if hit_local and not (_has(t, ("网上", "联网", "最新", "新闻", "公告", "多少钱", "价格"))):
        return {"on": False, "why": f"本机事实（{hit_local}），走 system_report", "query": ""}

    # 干活指令：不查（写完、画完这种不需要资料）
    if hit_doing and not hit_sign:
        return {"on": False, "why": f"干活指令（{hit_doing}）", "query": ""}

    if hit_sign:
        return {"on": True, "why": f"事实类（{hit_sign}）",
                "query": _with_ctx(_query_for(t), t, ctx)}

    # 没有信号词，但这句话里躺着明确的型号/版本号（Qwen4、v1.1.8、RTX 3060）
    if _looks_like_model(t):
        return {"on": True, "why": "问的是具体型号/版本",
                "query": _with_ctx(_query_for(t), t, ctx)}

    return {"on": False, "why": "不像要外部事实", "query": ""}


# 问「最新」的时候，光拿型号去搜，回来的全是教程；把"最新"这个意图留在词里，
# 首页才会是 release 页（实测：`yt-dlp` → 知乎/CSDN 教程；`yt-dlp 最新版本`
# → GitHub releases 第一）。抽词只抽名词，意图词得单独补回来。
RECENT = ("最新", "最近", "现在", "今天", "今年", "刚刚", "当前", "目前", "新版")


def _query_for(t: str) -> str:
    q = query_of(t)
    # 问「最新/版本」时，光有实体词+「最新版本」会被下载站吃满首页
    # （实测「微信 最新版本」→ 下载页，「微信 更新日志」→ 官方日志页排第一）；
    # 把「更新日志」也带上，官方 changelog 才浮上来。两个词都补，缺一不可：
    # 「yt-dlp 最新版本 更新日志」同样把 GitHub releases 顶到第一。
    if any(w in t for w in RECENT):
        for w in ("最新版本", "更新日志"):
            if w not in q:
                q = (q + " " + w).strip()
    return q


# 只谈「它/这个/那个/引擎/模型」这种代词或大类——实体在上一轮，得从上下文捞。
GENERIC_SUBJ = ("它", "这个", "那个", "引擎", "模型", "工具", "框架", "软件",
                "这个引擎", "那个引擎")


def _with_ctx(q: str, t: str, ctx: str) -> str:
    """把上一轮聊的实体补进 query。

    真机第三例：「最新版的引擎是哪个版本？」——这一句里没有任何专名，
    壳抽出来是 `的引擎 最新版本 更新日志`，搜回来的是 Minecraft 更新日志；
    而上一轮明明刚聊过 llama.cpp / Strata。实体在上文，抽词只看当前句就会空转。
    """
    if not ctx or _strong(q):
        return q
    if not any(w in t for w in GENERIC_SUBJ):
        return q
    ents = []
    for w in re.findall(r"[A-Za-z][A-Za-z0-9._\-]{2,}", ctx):
        wl = w.lower()
        if wl in EN_STOP or wl in ("llm", "api", "ok", "cpu", "gpu"):
            continue
        if w not in ents:
            ents.append(w)
        if len(ents) >= 2:
            break
    return (" ".join(ents) + " " + q).strip() if ents else q


def _looks_like_model(t: str) -> bool:
    """有没有「型号/版本」这种必须查证才能答准的东西。"""
    if re.search(r"\bv?\d+\.\d+(\.\d+)?\b", t):            # v1.1.8 / 1.1.7
        return True
    if re.search(r"[A-Za-z]{2,}[-_ ]?\d", t):             # Qwen4 / RTX 3060 / 3060
        return True
    return False


# ---------------------------------------------------------------- 抽词：壳来定

# 中文里这些片段不是"要查的东西"，抽出来只会把 query 糊成一锅粥
STOP = (
    "什么时候", "什么时候发", "发布了", "发布的", "最新的", "最新", "现在",
    "今天", "昨天", "今年", "最近", "目前", "当前", "刚刚", "有没有", "是不是",
    "是不是真的", "真的吗", "多少钱", "价格", "怎么", "怎样", "为什么", "什么",
    "可以", "能不能", "支持", "需要", "请问", "帮我", "查一下", "搜一下",
    "告诉我", "看看", "一下", "这个", "那个", "就是", "还是", "以及", "然后",
    "因为", "所以", "其实", "我们", "你们", "他们", "什么样", "怎么样", "多少",
    "哪里", "哪个", "哪个好", "是哪个", "是哪个版本", "是啥", "是本", "如何", "一下吗",
    "吗", "呢", "吧", "啊", "的话", "个版本", "版",
    "出的", "出吗", "了吗", "有用", "好用", "靠谱", "推荐", "对比", "参数",
    "规格", "教程", "怎么安装", "怎么用", "安装", "更新", "版本", "新闻", "公告",
    "官网", "网上", "联网", "事实", "资料", "信息",
)

_CJK = re.compile(r"[\u4e00-\u9fa5]{2,8}")
_LAT = re.compile(r"[A-Za-z][A-Za-z0-9._\-]{1,}")


def query_of(ask: str) -> str:
    """从用户原话里抽检索词——**不让模型自己编**，它就是在这步押偏的。

    只做两件事：留住型号/英文串，留住不算停用词的中文片段；最多 4 段。
    """
    t = (ask or "").strip()
    lat = [x for x in _LAT.findall(t) if not x.islower() or len(x) >= 3]
    long_stop = sorted(STOP, key=len, reverse=True)

    # 先把停用词从**整句**里减掉，再去切片段。反过来（先切片段再判整段丢）
    # 会把「微信手机端最新版本」整段判死——中文没分词的坑，两例真机各踩了一次：
    # 「微信手机端最新版本是哪个版本」→ 一句词都抽不出 → 退回原话当 query。
    body = t
    for w in long_stop:
        if w in body:
            body = body.replace(w, " ")
    cjk = [seg for seg in _CJK.findall(body) if len(seg) >= 2]
    # 「的引擎」这种从虚词起头的碎片，搜出去只会污染 query
    cjk = [seg.lstrip("的了是和与在就都也还这那") for seg in cjk]
    cjk = [seg for seg in cjk if len(seg) >= 2]

    # 中文片段常把一句话切成「腾讯混元」「开源了吗」这种，长的更可能是实体
    cjk = sorted(dict.fromkeys(cjk), key=len, reverse=True)[:3]
    parts = list(dict.fromkeys(lat[:3] + cjk))[:4]
    q = " ".join(parts).strip()
    if q:
        return q
    # 抽不出东西就退回原话（去掉问号、截短），总比空词强
    return re.sub(r"[？?！!。，,]+", " ", t).strip()[:24] or t[:24]


# ---------------------------------------------------------------- 查：壳去做

def _looks_moji(s: str) -> bool:
    return sum(s.count(c) for c in ("å", "æ", "ç", "ï")) >= 2


def _repair_snip(s: str) -> str:
    """修官方日志页那种「8..81」——原文是 `8.0.81`，摘要里把 0 吃掉了。

    这条很要命：喂给模型的资料写着「8..81(2026-12-11)」，它只能猜成 8.0.81，
    而对不上号的下载站文章写着 8.0.80，两边一冲，它就可能挑顺手的说。
    修好摘要，官方的版本号才能在资料里原样站出来。
    """
    return re.sub(r"(\d)\.{2}(\d)", r"\1.0.\2", s or "")


def fetch(p: dict, cfg: dict = None, count: int = TOP) -> dict:
    """真去查一次。任何失败都变成「没查到」，绝不抛给上层。"""
    q = (p.get("query") or "").strip()
    out = dict(p)
    out.update({"ok": False, "items": [], "why": ""})
    if not q:
        out["why"] = "没有可用的检索词"
        return out
    try:
        from core import searxng
        if not searxng.ping(cfg):
            st = searxng.ensure(cfg)          # 没起来就拉一次（它常驻，下轮就快）
            if not st.get("ok"):
                out["why"] = f"本机搜索没起来：{st.get('why') or '未知'}"
                return out
        data = searxng.search(q, cfg, count=max(count, TOP))
    except Exception as e:                     # noqa: BLE001
        out["why"] = f"检索出错：{type(e).__name__}: {e}"
        return out

    items = []
    # 先筛后截：文件路径、站内跳转这类假 url 不能占掉名额
    for r in (data.get("results") or []):
        url = (r.get("url") or "").strip()
        if not url.startswith("http"):
            continue
        title = " ".join((r.get("title") or "").split())[:120]
        if _looks_moji(title):
            # 标题乱码时宁可用域名，也别把 `å¾®ä¿¡...` 这种垃圾塞给模型/用户
            sp = urllib.parse.urlsplit(url)
            title = sp.netloc + sp.path
        items.append({"title": _repair_snip(title) or url,
                      "url": url,
                      "content": _repair_snip(" ".join((r.get("content") or "").split())[:SNIP])})
        if len(items) >= count:
            break
    if not items:
        out["why"] = "一条结果都没有"
        return out
    out.update({"ok": True, "items": items})
    return out


# ---------------------------------------------------------------- 拼：进 system

def block(p: dict) -> str:
    """把资料拼成 system 里的一段，并把「不许补编」写死在里面。"""
    q = p.get("query") or ""
    head = ("## 这一问的资料（系统已替你检索，不用再调 web_search）\n"
            f"- 检索词：「{q}」")
    if not p.get("ok"):
        return (head + f"\n- 结果：**没查到**（{p.get('why') or '无结果'}）。\n"
                "- 这一问要么直说「我没查到/我不确定」，要么明确说这是凭记忆推测；\n"
                "- **不许**把猜测写成查到的事实，也不许自己编造来源链接。")
    lines = [head, f"- 结果：{len(p.get('items') or [])} 条，编号 [1] [2] … 如下："]
    for i, it in enumerate(p.get("items") or [], 1):
        lines.append(f"[{i}] {it['title']}\n    {it['url']}")
        if it.get("content"):
            lines.append(f"    摘要：{it['content']}")
    lines += [
        "- 用法（硬要求）：",
        "  1. 只依据上面的资料回答，资料里没有的说法不要补；资料不够就直说「资料里没写到」。",
        "  2. 每句来自资料的话，句末标一个编号，如「…[1]」；多来源就 [1][2]。",
        "  3. 不许自己写 URL、不许编来源；正文末尾的「参考来源」由系统按编号自动附上。",
        "  4. 资料和你记忆冲突时以资料为准；资料明显过时也要说清是哪天的。",
        "  5. 资料之间互相不一致时，**优先官网/官方日志那一条**，并把分歧写出来，"
        "不许自己抹平（只挑一条顺手的说，等于替用户做了他没让你做的选择）。",
    ]
    return "\n".join(lines)


def sources(p: dict) -> str:
    """正文末尾的来源清单——**代码拼的，它编不出来**。"""
    items = p.get("items") or []
    if not p.get("ok") or not items:
        return ""
    lines = ["", "参考来源："]
    for i, it in enumerate(items, 1):
        lines.append(f"{i}. {it['title']} · {it['url']}")
    return "\n".join(lines)


def cited(text: str) -> bool:
    """回答里有没有真的用编号引资料（`[1]` / `[2][3]`）。

    为什么要这一条：只要查到了就无脑附来源，会出现「回答跟资料八竿子打不着、
    屁股后面却挂五条链接」——那比没有来源更像骗人（第一例：问「你当前的设备是啥」
    被误判去搜，答的是本机硬件，来源却挂着 Apple 支持、招商随行、WeChat）。
    所以：它一句都没引，就不给它挂来源；同时把这件事记下来，供以后对账。
    """
    return bool(re.search(r"\[\d{1,2}\]", text or ""))


def _strong(s: str) -> set:
    """「具体成分」：带数字的串（版本号/日期/型号）和像专名的英文词。

    只认这些，不认中文二字词。原因：上一版拿二字片段重叠当相关性，
    「更新」「版本」「发布」「日志」这种公用词一撞就成立，
    结果把 **Minecraft 更新日志** 挂到了「Strata 最新版」的回答屁股后面——
    问的是推理引擎，来源是游戏日志，用户一眼就知道这又是糊弄。
    """
    out = set()
    for w in re.findall(r"[A-Za-z0-9][A-Za-z0-9._\-]{2,}", s or ""):
        wl = w.lower()
        if len(wl) < 3:
            continue
        if any(c.isdigit() for c in wl):
            out.add(wl)                       # 8.0.81 / 2026-12-11 / rtx3060
        elif len(wl) >= 4 and wl not in EN_STOP:
            out.add(wl)                       # strata / llama.cpp / github
    return out


EN_STOP = {"with", "this", "that", "from", "your", "have", "will", "more", "than",
           "about", "into", "open", "free", "news", "home", "page", "down", "load",
           "http", "https", "www", "com", "html", "index", "click", "here"}


def relevant(text: str, items, need: int = 1) -> list:
    """回答和资料到底是不是在说同一件事——只认**具体成分**的重合。

    要么共享同一串版本号/日期，要么共享同一个英文专名（Strata、llama.cpp）。
    中文二字词一律不算数，宁可不附来源，也不挂错来源。
    """
    a = _strong(text)
    scored = []
    for idx, it in enumerate(items or []):
        b = _strong(str(it.get("title", "")) + " " + str(it.get("content", "")) +
                    " " + str(it.get("url", "")))
        hit = a & b
        if len(hit) >= need:
            scored.append((len(hit), -idx, it))
    scored.sort(key=lambda x: (x[0], x[1]), reverse=True)
    return [it for _, _, it in scored]


def attach(p: dict, text: str):
    """按「回答到底用没用、对不对得上」决定末尾附什么。返回 (文本, 类型)。

    三档（S10-17 第二例真机后改的，第一版只有「引了才附」这一刀，太钝）：
    - `cited`   ：正文标了 [n] —— 附完整来源清单，编号与资料段一一对应；
    - `uncited` ：没标 n，但**确实在用资料**（指纹对得上）—— 附「系统检索结果」
                  并写明「它没有逐句标注」，既不替它背书，也不把真出处扣掉；
    - `none`    ：资料和回答对不上（第一例那种本机问题被误搜）—— 一条都不附。
    """
    items = p.get("items") or []
    if not p.get("ok") or not items:
        return "", "none"
    if cited(text):
        # 只列它**真引用到的**那几条，编号沿用资料段原编号。
        # 以前是把 5 条全挂上，结果「[1] 官方日志」旁边蹲着「[5] 企业微信日志」这种
        # 八竿子打不着的——用户点开一看就不知道该信哪个。
        nums = sorted({int(x) for x in re.findall(r"\[(\d{1,2})\]", text or "")})
        hit = [(n, items[n - 1]) for n in nums if 1 <= n <= len(items)]
        if hit:
            lines = ["", "参考来源："]
            for n, it in hit:
                lines.append(f"{n}. {it['title']} · {it['url']}")
            return "\n".join(lines), "cited"
    keep = relevant(text, items)[:3]          # 相关性只留前三，多的是噪音
    if not keep:
        return "", "none"
    lines = ["", "系统检索结果（它没逐句标注引用，下面这些供你自己核对）："]
    for i, it in enumerate(keep, 1):
        lines.append(f"{i}. {it['title']} · {it['url']}")
    return "\n".join(lines), "uncited"


def brief(p: dict) -> str:
    """给状态栏/界面看的一句话。"""
    if not p.get("on"):
        return ""
    if not p.get("ok"):
        return f"替你检索「{p.get('query') or ''}」：没查到，已让它直说"
    return f"替你检索「{p.get('query') or ''}」：{len(p.get('items') or [])} 条资料已交给它"
