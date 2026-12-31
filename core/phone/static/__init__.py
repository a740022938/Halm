"""手机端静态资源位：老页内联、新页真资源，两份并存。

老的 `page.py` 是一张整页（HTML/CSS/JS 全内联）。当年的理由是「一跳加载、断网也能开、
服务端不依赖任何 CDN」——那会儿只有一个聊天窗，成立。

S9 起新页走 `v2/`：`index.html` + `css/` + `js/`，服务端按文件吐、带 ETag，浏览器能
分片缓存（改一行只重下那一块）；配色从 `core/tokens.py` 生成（`css/tokens.css`，见
`scripts/dev/gen_phone_tokens.py`），手机和桌面只有一份颜色来源。

**为什么先并存而不直接拆老页**：老页压着 8 支测试、约 380 项断言。一次只改一件事，
新页跑绿、真机验过之后再把 `/` 指过去（S9-4）。
"""
from __future__ import annotations

from pathlib import Path

from core.phone.static.page import PAGE

V2 = Path(__file__).resolve().parent / "v2"

__all__ = ["PAGE", "V2", "MIME", "v2_page", "v2_asset"]

# 浏览器要的：只放行这几种，别的一律不吐（不给 .py / .pem 之类任何机会）
MIME = {
    ".html": "text/html; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".js": "text/javascript; charset=utf-8",
    ".json": "application/manifest+json; charset=utf-8",
    ".webmanifest": "application/manifest+json; charset=utf-8",
    ".svg": "image/svg+xml",
    ".png": "image/png",
    ".ico": "image/x-icon",
}


def v2_page() -> str:
    """新页整份 HTML。读盘失败就让异常上去——那是部署错了，不该静默给半张页面。"""
    return (V2 / "index.html").read_text(encoding="utf-8")


def v2_asset(rel: str) -> tuple[bytes, str] | None:
    """读一个 v2 资源，返回 (内容, mime)；不认的一律 None。

    两道闸：
    - 路径必须落在 `v2/` 里面（`..` 穿越、绝对路径都挡掉）；
    - 后缀必须在 MIME 白名单里，且确实是个文件。
    """
    name = (rel or "").strip().lstrip("/")
    if not name:
        return None
    base = V2.resolve()
    try:
        p = (base / name).resolve()
    except (OSError, ValueError):
        return None
    if p == base or base not in p.parents:
        return None
    ctype = MIME.get(p.suffix.lower())
    if not ctype or not p.is_file():
        return None
    try:
        return p.read_bytes(), ctype
    except OSError:
        return None
