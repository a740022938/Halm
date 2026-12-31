"""手机局域网接入层：本地 HTTP 服务 + 独立远程会话 + 手机单页。

三块各管一件事：
- `server.py`  接入（HTTP + SSE + token 鉴权 + 路由）；
- `remote.py`  会话（独立 Agent + 独立 Session，单轮串行）；
- `static/`    页面（手机端单页 `v2/`，真静态资源）；
- `netutil.py` 局域网地址与二维码，服务层与界面共用，所以留在包根。
"""
from __future__ import annotations

from core.phone.remote import RemoteAgent
from core.phone.server import PhoneServer
from core.phone.static import v2_asset, v2_page

__all__ = ["PhoneServer", "RemoteAgent", "v2_page", "v2_asset"]
