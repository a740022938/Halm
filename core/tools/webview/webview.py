"""内置浏览器工具：开页、读正文、点、填、跑 JS、截图。

这套是**壳自带的浏览器**（`engines/webview` 里的 QtWebEngine 独立进程），
profile 在 `data/browser`，不碰你日常用的 Edge/Chrome 的账号和标签。
进程由 `core/browser_client` 管：第一次调用会把它拉起来（约 2~25 秒），
之后指令一条条排队走。

和 `browser:*`（外部浏览器，MCP 那台 `mcp/browser_server.py` 直连 Edge 的 CDP）
怎么分工，写在每个工具说明的第一句——模型是按说明挑路的，说明不清楚它就乱用。

几条踩过的坑（`engines/webview/browser_host.py` 顶部有更细的）：
  · 刚 goto 完立刻截图会抓到空板，host 那边已经在轮询等第一帧；
  · 读正文取 `main`/`article`/`body` 里最长的那个，避开导航栏和页脚；
  · 点元素默认用 JS click，React/Vue 的受控组件要靠 fill 那套 native setter。
"""
from __future__ import annotations

import json

from core import browser_client
from core.tools._framework.registry import tool

_OPEN = ("这是壳自带的**内置浏览器**（独立 profile，不动你日常浏览器的账号）。"
         "打开网页、读正文、点一下、填个表这类活**优先用它**，不要先去找外部浏览器。")
_EXT = ("需要真浏览器行为、或多标签折腾时，才用外部那套 `browser:*`（直连本机 Edge）。")


def _call(op: str, timeout: float = 60.0, **kw) -> dict:
    """发一条指令给内置浏览器，失败一律变成一句人能读懂的话。"""
    if not browser_client.ui_available():
        raise RuntimeError("内置浏览器要图形界面才能开，这个环境没有桌面会话")
    try:
        return browser_client.CLIENT.call(op, timeout=timeout, **kw)
    except browser_client.BrowserError as e:
        raise RuntimeError(f"内置浏览器：{e}") from None


def _where(r: dict) -> str:
    return f"{r.get('title') or '（无标题）'}\n{r.get('url') or ''}"


@tool(
    "webview_open",
    _OPEN + "给一个网址（或搜索词）就在这里打开它，回标题和最终地址。"
    "打开之后用 webview_read 读正文，别用 fetch_page——那是另一条道，拿不到这页的实时状态。"
    + _EXT,
    {
        "type": "object",
        "properties": {
            "url": {"type": "string",
                    "description": "网址（带 http/https）或搜索词；搜索词会走默认搜索引擎"},
        },
        "required": ["url"],
    },
    group="webview",
    mode="read",
)
def webview_open(url: str) -> str:
    r = _call("goto", timeout=90, url=url)
    return "已打开：" + _where(r)


@tool(
    "webview_read",
    _OPEN + "把当前页面的正文读出来（会跳过导航栏/页脚，取 main/article/body 里最长的那块）。"
    "长页面分段读：先读一段，看返回的「共 N 字」再决定要不要接着读。",
    {
        "type": "object",
        "properties": {
            "max_chars": {"type": "number", "description": "这次最多读多少字，默认 4000"},
            "offset": {"type": "number", "description": "从第几个字开始读，默认 0；接着读时填上次读到的位置"},
            "selector": {"type": "string",
                         "description": "只读页面上某个元素里的文字（CSS 选择器，如 article、#content）。不填就自动挑正文"},
        },
    },
    group="webview",
    mode="read",
)
def webview_read(max_chars: float = 4000, offset: float = 0, selector: str = "") -> str:
    r = _call("text", timeout=40, max_chars=int(max_chars or 4000),
              offset=int(offset or 0), selector=selector or "")
    total = int(r.get("total") or 0)
    body = str(r.get("text") or "").strip()
    if not body:
        return "这页没读出正文（可能还在加载，或整页是 canvas/图片）。共 0 字。"
    head = f"共 {total} 字，这次读到 {int(offset)}~{int(offset) + len(body)}"
    if total > int(offset) + len(body):
        head += f"；后面还有 {total - int(offset) - len(body)} 字，接着读就把 offset 填 {int(offset) + len(body)}"
    return f"{head}\n\n{body}"


@tool(
    "webview_click",
    _OPEN + "点页面上一个东西：能给 CSS 选择器就给选择器，认得的文字也直接点。"
    "点完通常要等一下页面变化，再用 webview_read 看结果——不要连着盲点三次。",
    {
        "type": "object",
        "properties": {
            "selector": {"type": "string", "description": "CSS 选择器，如 button.submit、a[href*=login]"},
            "text": {"type": "string", "description": "按钮/链接上的文字，按可见文字精确匹配，找不到再退回包含匹配"},
        },
    },
    group="webview",
    mode="write",
)
def webview_click(selector: str = "", text: str = "") -> str:
    if not (selector or text):
        raise RuntimeError("要么给选择器，要么给要点的文字，两个都空就不知道点哪儿")
    r = _call("click", timeout=40, selector=selector or None, text=text or None)
    return f"点了 <{r.get('tag') or '?'}> 上的「{str(r.get('text') or '').strip()}」"


@tool(
    "webview_fill",
    _OPEN + "往输入框里填字（React/Vue 的受控组件也认，走的是 native setter + input/change 事件）。",
    {
        "type": "object",
        "properties": {
            "value": {"type": "string", "description": "要填进去的内容"},
            "selector": {"type": "string", "description": "输入框的 CSS 选择器"},
            "text": {"type": "string",
                     "description": "没有选择器时用：按 placeholder 或 name 里包含的这段字找输入框"},
        },
        "required": ["value"],
    },
    group="webview",
    mode="write",
)
def webview_fill(value: str, selector: str = "", text: str = "") -> str:
    r = _call("fill", timeout=40, value=str(value), selector=selector or None,
              text=text or None)
    return f"已填入 <{r.get('tag') or '?'}>：{value[:40]}{'…' if len(value) > 40 else ''}"


@tool(
    "webview_js",
    _OPEN + "在这个页面的上下文里跑一段 JS，把返回值（能 JSON 化就 JSON）带回来。"
    "拿结构化数据（价格、列表、链接集合）比用 read 硬抠文本更准。"
    "只读优先：别用它去点、去提交、去改人家页面上的东西。",
    {
        "type": "object",
        "properties": {
            "code": {"type": "string",
                     "description": "一段 JS 表达式或函数体（会被包进一个立即执行函数里 return）"},
        },
        "required": ["code"],
    },
    group="webview",
    mode="exec",
)
def webview_js(code: str) -> str:
    r = _call("eval", timeout=40, code=str(code or ""))
    v = r.get("value")
    try:
        text = json.dumps(v, ensure_ascii=False)
    except Exception:                     # noqa: BLE001  silent-ok: 化不成 JSON 就 str，给模型看原样
        text = str(v)
    return text if len(text) <= 6000 else text[:6000] + f"\n…（共 {len(text)} 字符，截断）"


@tool(
    "webview_shot",
    _OPEN + "给当前画面截一张图（存到 data/browser/shots），回图片的完整路径和尺寸。"
    "「点完没反应」时先截一张看清楚，别猜。",
    {
        "type": "object",
        "properties": {},
    },
    group="webview",
    mode="read",
)
def webview_shot() -> str:
    r = _call("shot", timeout=60)
    return f"截图：{r.get('path')}（{r.get('w')}×{r.get('h')}）"


@tool(
    "webview_nav",
    _OPEN + "后退 / 前进 / 刷新当前页。",
    {
        "type": "object",
        "properties": {
            "action": {"type": "string", "enum": ["back", "forward", "reload"],
                       "description": "back 后退、forward 前进、reload 刷新"},
        },
        "required": ["action"],
    },
    group="webview",
    mode="write",
)
def webview_nav(action: str) -> str:
    a = str(action or "").strip().lower()
    if a not in ("back", "forward", "reload"):
        raise RuntimeError("action 只能是 back / forward / reload")
    r = _call(a, timeout=60)
    return ("已" + {"back": "后退", "forward": "前进", "reload": "刷新"}[a]
            + "：" + _where(r))


@tool(
    "webview_state",
    _OPEN + "问一句「现在开着哪一页」：标题、地址、窗口是不是可见。换页之前先看一眼，别在错的页面上点。",
    {
        "type": "object",
        "properties": {},
    },
    group="webview",
    mode="read",
)
def webview_state() -> str:
    r = _call("state", timeout=20)
    vis = "窗口可见" if r.get("visible") else "窗口藏着"
    return _where(r) + f"\n{vis}"


@tool(
    "webview_show",
    _OPEN + "把浏览器窗口摆到前台（人要走过去自己点的时候用），或者收回去。",
    {
        "type": "object",
        "properties": {
            "visible": {"type": "boolean", "description": "true 摆到前台、false 收回，默认 true"},
        },
    },
    group="webview",
    mode="write",
)
def webview_show(visible: bool = True) -> str:
    _call("show" if visible else "hide", timeout=20)
    return "浏览器窗口已摆到前台" if visible else "浏览器窗口已收回"
