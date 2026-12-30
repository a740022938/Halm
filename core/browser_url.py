"""地址栏里敲的东西 → 能真打开的 URL。

**为什么单独一个文件、不留在 host.py 里。** host.py 一 import 就把整个
QtWebEngine 拖进来（它要拿 QUrl 做百分号编码），于是这段「敲 bing 还是补
https」的小逻辑就没法离线测——为了测三个字符串分支出动 662 MB 的浏览器包
不划算。这里只用标准库，测试直接 import。

规则（照浏览器的习惯，不做花活）：
- 空的 → `about:blank`
- 已经带 scheme（http/https/file/data/about）→ 原样
- `host:端口` 这种（`localhost:8080`、`127.0.0.1:8189/queue`）→ 补 `http://`
  （这类八成是本地服务，本地服务默认没有证书，补 https 反而打不开）
- 带空格，或者没有点（`怎么修马桶`、`张三 微博`）→ 当搜索词，走 bing
- 其余（`example.com`）→ 补 `https://`
"""
import re
from urllib.parse import quote

SCHEMES = ("http://", "https://", "file://", "data:", "about:")
SEARCH = "https://www.bing.com/search?q="
_PORTY = re.compile(r"^[A-Za-z0-9.\-]+:\d{1,5}(/.*)?$")


def norm_url(url: str) -> str:
    u = (url or "").strip()
    if not u:
        return "about:blank"
    if u.lower().startswith(SCHEMES):
        return u
    if _PORTY.match(u):
        return "http://" + u
    if " " in u or "." not in u:
        return SEARCH + quote(u, safe="")
    return "https://" + u
