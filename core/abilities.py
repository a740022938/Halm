"""底栏那几颗能力开关：人明说要哪套工具，压过场景锁。

为什么要有这一层：场景识别（`core/presets.py`）是**猜**。说一句「看一眼精酿啤酒那锅」，
这一轮就被认成虚拟酿酒车间，文件组整轮锁死；于是模型手上真的没有 `read_file`，
它说「这一轮没有办法读这个 PDF」是实话，但用户看到的是「连个 PDF 都读不了」。

这几颗是**人按下去的**，优先级必须高于猜：

- 开着的组并进这一轮的工具组；
- 同时从厂房锁（`registry.DENY_GROUPS`）里摘掉——人开的就是人的许可。

猜错的代价从此只剩「多挂了一组工具」，不再是「这活儿干不了」。

图片 / 视频为什么拆成两颗（S7m-2c-13d 之后）：合着的时候点开是
`image` + `av` + `mcp:media` 一起进——想画张图顺手把抽帧转码也挂上了，
想剪个片子又带着出图工具，两边都不是最小集。拆开后：
  · 图片 = 出图那组（`imagegen`）+ 工具箱
  · 视频 = 音视频那组（抽帧/转码/配音）+ 工具箱
FreeDL 那颗去掉了：它是 MCP 插头，本来就该在「工具·插头」那页管，
底栏留一颗按钮等于两处开关同一件事。

合并规则只写在这里一处：界面（`ui/shell/main_window.py`）问它要标签和状态，
装配层（`core/agent_prompt.py::_groups_for`）问它要合并结果，
提示词（`core/turn_prompt.py::locked_text`）问它「这轮人开了什么」。
三边各写一套「谁压谁」，迟早会有两边说的不一样。
"""

# (key, 底栏上的字, 组, 一句话说明)
# 组名和 registry 里的 `Tool.group` 完全一致；`mcp:` 开头的是插头那台给的。
#
# 三种去处（`more` / `ready` 两个标记决定，界面照这两个字段摆，不再各处写死）：
#   · 底栏实体胶囊   —— 常用、且人一按就知道要干什么的那几套
#   · 「更多」菜单里 —— 也是能力，但一个月点不了一次，摆一排会挤掉常用的
#   · 预留位         —— 位置留着、胶囊摆出来，但 `ready=False` 点不动、也不下发
#
# 为什么要分「实体 / 更多」：底栏那一行已经有两个下拉 + 角色 + 一排胶囊，
# 往上再加就截字。104 件工具 / 20 个组的覆盖面靠「常用在前、长尾收一处」补齐，
# 不是靠把按钮排到屏幕外。
CAPS = (
    {"key": "docs", "name": "文档助手", "groups": ("fs", "doc", "text", "data"),
     "hint": "读写文件、PDF / Word / Excel、翻译摘要、比差异、表格与库查询"},
    # #48：胶囊上只写「浏览器」。原来叫「浏览器自动化」，四个字就溢满整颗胶囊，
    # 而它在界面上要表达的就是「跟网页打交道」；具体能干什么留在 hint 里。
    {"key": "browser", "name": "浏览器",
     "groups": ("web", "webview", "mcp:browser"),
     "hint": "内置浏览器优先：开页、读正文、点、填、截图；"
             "联网搜索、抓正文、下文件也在这（要真 Edge 才走外部那台）"},
    {"key": "desktop", "name": "操作电脑", "groups": ("desktop", "ui"),
     "hint": "截图、鼠标键盘、认控件点名点"},
    {"key": "image", "name": "图片", "groups": ("image", "mcp:media"),
     "hint": "出图、改图、换背景、做图表"},
    {"key": "video", "name": "视频", "groups": ("av", "mcp:media"),
     "hint": "生成视频、抽帧、转码、配音"},
    # 预留位：位置留着，但还没接。`ready=False` 时 normalize 会把这个键滤掉
    # （手改会话文件塞进来也不下发），界面照 reserved 画虚线、点不动。
    # 接的那天只改这一行：ready=True，顺带把 hint 换成真的说法。
    {"key": "mail", "name": "邮件", "groups": ("mail",), "ready": False,
     "hint": "预留位，暂时没接：起草 .eml 与读本地邮件本来就能干，"
             "发信要配账号（服务器 + 授权码）——等接上再开"},
    # 长尾三套，收在「更多」菜单里。flow 只挂自己那一组：
    # 桌面点按归「操作电脑」那颗管，这里再挂一遍会让人以为两处各有一套。
    {"key": "memory", "name": "记忆档案", "groups": ("memory",), "more": True,
     "hint": "记住偏好、翻旧会话、项目卡"},
    {"key": "job", "name": "后台任务", "groups": ("job",), "more": True,
     "hint": "后台跑命令、盯窗口、定时与提醒"},
    {"key": "flow", "name": "流程回放", "groups": ("flow",), "more": True,
     "hint": "把一套桌面操作存成流程、下次批量重放"},
)

# 老存档平滑：以前底栏是「画图/视频」一颗 + 「FreeDL下载」一颗。
# 升上来的人手里存着 `media` / `freedl`，直接丢掉等于悄悄削了他的能力，
# 所以 media 展开成图片 + 视频两个；freedl 退场（改在插头页管），展开为空。
ALIASES = {
    "media": ("image", "video"),
    "freedl": (),
}

_ORDER = {c["key"]: i for i, c in enumerate(CAPS)}


def items() -> list:
    """按底栏上的顺序给出全部能力（浅拷贝，调用方改它不会污染定义）。"""
    return [dict(c) for c in CAPS]


def bar_items() -> list:
    """摆在底栏那一排的胶囊（含还没接的预留位——它也要占一格、画成虚线）。"""
    return [dict(c) for c in CAPS if not c.get("more")]


def more_items() -> list:
    """收在「更多」菜单里的长尾能力。"""
    return [dict(c) for c in CAPS if c.get("more")]


def ready(key: str) -> bool:
    """这颗是不是真接上了。`ready=False` 是预留位：摆在那儿、点不动、也不下发。"""
    c = by_key(key)
    return bool(c and c.get("ready", True))


def keys() -> tuple:
    return tuple(c["key"] for c in CAPS)


def by_key(key: str):
    for c in CAPS:
        if c["key"] == key:
            return dict(c)
    return None


def label(key: str) -> str:
    c = by_key(key)
    return c["name"] if c else str(key)


def groups_of(key: str) -> tuple:
    c = by_key(key)
    return tuple(c["groups"]) if c else ()


def normalize(keys_) -> list:
    """洗一遍存档里的开关：去掉不认识的和重复的，顺手排回底栏顺序。

    会话文件是用户能看见也能手改的东西（导出过一份 md 就知道），
    旧版本留下的键、手抖写进去的字符串，都不该让界面上长出第六颗按钮。
    旧版本的 `media` / `freedl` 走 ALIASES 展开或退场，不算「不认识」。
    """
    out = []
    for k in keys_ or ():
        k = str(k or "").strip()
        for real in ALIASES.get(k, (k,)):
            # 预留位（ready=False）不是「认识」的键：老存档里手塞进来、或者哪天
            # 把某颗改成预留，都得滤掉——不然点亮一颗点不动的按钮，工具照样下发。
            if real in _ORDER and real not in out and ready(real):
                out.append(real)
    return sorted(out, key=lambda k: _ORDER[k])


def opened(keys_) -> set:
    """这些开关对应到哪些组（开着的组）。"""
    out = set()
    for k in normalize(keys_):
        out.update(groups_of(k))
    return out


def available(group: str) -> bool:
    """这一组在注册表里有没有工具。

    没有就是那台插头没配（或没起来注册），按钮点亮了也调不到一件东西——
    界面要照着这个说实话，而不是让用户点开一片空。
    """
    from core.tools._framework import registry as treg

    return group in treg.groups()


def dead_groups(keys_) -> dict:
    """{能力 key: [注册表里没有的组]}，只报有问题的那些。"""
    out = {}
    for k in normalize(keys_):
        miss = [g for g in groups_of(k) if not available(g)]
        if miss:
            out[k] = miss
    return out


def apply(groups, deny, keys_):
    """把「人开的」并进本轮工具组，并从厂房锁里摘掉。

    `groups=None` 表示配置里把懒加载关了（全量下发），那时不动 groups，只摘锁。
    返回 (groups, deny) 两个新对象，不改入参。
    """
    on = opened(keys_)
    if groups is not None:
        groups = set(groups) | on
    return groups, set(deny or ()) - on
