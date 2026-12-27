# -*- coding: utf-8 -*-
"""迅雷云盘分享解析模块。

为什么需要它：
  迅雷云盘分享页（pan.xunlei.com/s/<id>）不是文件本体，页面是一套前端渲染；
  真正的文件要走 api-pan.xunlei.com 的分享接口列出文件、再取下载直链。
  本模块只负责「分享链接 → 文件清单 / 下载直链」，真正的多线程下载仍交
  dlfile.FileDownloader，不另起下载内核。

登录态（本地存 config.json，复用 hf_token 那套脱敏、不出明文的模式）：
  xl_cookie    浏览器整串 Cookie（sessionid / deviceid / userid …）
  xl_captcha   浏览器 localStorage 里 captcha 项的 token 字段（ck0.-…，设备签名令牌）
  xl_pass_token 浏览器 localStorage 的 xlpan_pass_token（分享访问令牌）
  xl_client_id 前端应用标识，默认 Xqp0kJBXWhwaTpB6，一般不用改

接口契约（2026-12-16 在已登录分享页实测）：
  列文件  GET /drive/v1/share/detail?share_id=&parent_id=&pass_code_token=
                          &device_id=&captcha_token=&client_id=
          —— 后端复刻可成功，根目录是文件夹，带 parent_id 进一层取文件。
  取直链  GET /drive/v1/share/file_info?file_id=&share_id=&pass_code=&pass_code_token=
                          &space=&device_id=&usage=PLAY
          —— 该接口受前端设备签名头（service-device-sign）+ captcha 二次校验保护，
             纯后端搬运现成令牌仍会 captcha_invalid / client_id not match，
             签名头需浏览器 SDK 现签，当前后端只留骨架与兜底报错，
             原始直链暂由浏览器侧取得后走「直链直通」入口下载。

凭证先留接口：未配置时给出明确提示；接口报错按失败原因翻成人话。
"""
import json
import re
import urllib.parse
import urllib.request

API_BASE = "https://api-pan.xunlei.com"
API_TIMEOUT = 25
UA = "FreeDL/1.0 (pan-adapter)"
DEFAULT_CLIENT_ID = "Xqp0kJBXWhwaTpB6"

class PanError(Exception):
    """可直接展示给用户的网盘解析错误（人话）。"""


def _cfg():
    try:
        import job
        return job.load_cfg()
    except Exception:
        return {}


def _cookie():
    return str(_cfg().get("xl_cookie") or "").strip()


def _captcha():
    return str(_cfg().get("xl_captcha") or "").strip()


def _pass_token():
    """分享访问令牌 pass_code_token（浏览器 localStorage 的 xlpan_pass_token）。

    实测它由前端在打开分享页时换得并存本地，后端无法自行换取，只能搬运现成值。
    """
    return str(_cfg().get("xl_pass_token") or "").strip()


def _client_id():
    return str(_cfg().get("xl_client_id") or DEFAULT_CLIENT_ID).strip() or DEFAULT_CLIENT_ID


def _device_id():
    """device_id 从 Cookie 的 deviceid= 项里取；取不到就留空，接口会再报。"""
    ck = _cookie()
    m = re.search(r"(?:^|;\s*)deviceid=([^;]+)", ck)
    return urllib.parse.unquote(m.group(1).strip()) if m else ""


def _require_credentials():
    """下载前校验必备凭证，缺哪样说哪样。"""
    missing = []
    if not _cookie():
        missing.append("浏览器 Cookie")
    if not _captcha():
        missing.append("验证码令牌（captcha token）")
    if not _pass_token():
        missing.append("分享访问令牌（pass_token）")
    if missing:
        raise PanError("未配置迅雷登录凭证：请在「设置」里粘贴 " + "、".join(missing))


def _headers():
    h = {"User-Agent": UA, "Accept": "application/json", "Referer": API_BASE + "/"}
    if _cookie():
        h["Cookie"] = _cookie()
    return h


def _get_json(path, query=None):
    qs = urllib.parse.urlencode(query or {}, doseq=True)
    url = API_BASE + path + ("?" + qs if qs else "")
    req = urllib.request.Request(url, headers=_headers())
    try:
        with urllib.request.urlopen(req, timeout=API_TIMEOUT) as r:
            raw = r.read().decode("utf-8")
    except urllib.error.HTTPError as e:
        body = ""
        try:
            body = e.read().decode("utf-8")
        except Exception:
            pass
        raise PanError(_http_error(e.code, body))
    except Exception as e:
        raise PanError("连接迅雷云盘失败：%s" % str(e)[:120])
    try:
        return json.loads(raw)
    except Exception:
        raise PanError("解析迅雷返回失败（响应不是 JSON）")


def _http_error(code, body):
    low = (body or "").lower()
    if "captcha_invalid" in low or "captcha_token" in low or "client_id" in low:
        return "登录凭证已失效或不匹配，请重新从浏览器复制 Cookie 和验证码令牌"
    if code in (401, 403) or "unauthorized" in low or "sessionid" in low:
        return "登录态已失效，请重新在设置里粘贴迅雷 Cookie"
    if "device_id" in low:
        return "缺少设备标识：Cookie 里需要带 deviceid"
    return "迅雷接口返回 HTTP %d" % code


def _raise_if_error(data):
    if isinstance(data, dict) and data.get("error"):
        desc = str(data.get("error_description") or data.get("error") or "解析失败")
        raise PanError(desc[:160])


def is_share(url):
    """是不是迅雷云盘分享链接。"""
    try:
        p = urllib.parse.urlsplit((url or "").strip())
    except Exception:
        return False
    host = (p.hostname or "").lower()
    return host == "pan.xunlei.com" and p.path.startswith("/s/")


def parse_share(url):
    """解析分享链接 → {share_id, pass_code}；非迅雷分享返回 None。"""
    if not is_share(url):
        return None
    p = urllib.parse.urlsplit((url or "").strip())
    parts = [x for x in p.path.split("/") if x]
    if len(parts) < 2 or parts[0] != "s":
        return None
    q = urllib.parse.parse_qs(p.query)
    return {
        "share_id": parts[1],
        "pass_code": (q.get("pwd") or [""])[0],
    }


def _deep_first(obj, keys):
    """在嵌套 dict 里按候选键名找第一个非空字符串。"""
    stack = [obj]
    while stack:
        cur = stack.pop()
        if isinstance(cur, dict):
            for k in keys:
                v = cur.get(k)
                if isinstance(v, str) and v:
                    return v
            stack.extend(cur.values())
        elif isinstance(cur, list):
            stack.extend(cur[:5])
    return ""


def _common_query(share_id, pass_code):
    """detail / file_info 都要带的鉴权 query。"""
    return {
        "share_id": share_id,
        "device_id": _device_id(),
        "captcha_token": _captcha(),
        "client_id": _client_id(),
        "pass_code_token": _pass_token(),
    }


def list_files(share_id, pass_code, parent_id=""):
    """列出分享（或某文件夹）里的条目，返回 [{id, name, size, mime, ext, is_dir}]。

    parent_id 为空 = 分享根目录；文件夹条目带 is_dir=True，可再带它的 id 进来展开。
    """
    _require_credentials()
    q = _common_query(share_id, pass_code)
    q.update({"parent_id": parent_id, "limit": 50, "scene": "NORMAL"})
    data = _get_json("/drive/v1/share/detail", q)
    _raise_if_error(data)
    files = data.get("files") or []
    out = []
    for f in files:
        if f.get("trashed"):
            continue
        is_dir = f.get("kind") == "drive#folder"
        out.append({
            "id": str(f.get("id") or ""),
            "name": str(f.get("name") or ""),
            "size": int(f.get("size") or 0),
            "mime": str(f.get("mime_type") or ""),
            "ext": str(f.get("file_extension") or "").lower().lstrip("."),
            "is_dir": is_dir,
        })
    return out


def _extract_link(data):
    """从 file_info 响应里提取下载直链（字段名待实测对齐，先按候选键兜底）。"""
    if not isinstance(data, dict):
        return ""
    direct = _deep_first(data, ("web_content_link", "download_url", "webLink",
                               "web_link", "content_url", "download", "link"))
    if direct:
        return direct
    links = data.get("links")
    if isinstance(links, dict):
        for k in ("download_url", "web_content_link", "url", "web_link", "link"):
            if isinstance(links.get(k), str) and links[k]:
                return links[k]
    medias = data.get("medias") or []
    if medias and isinstance(medias[0], dict):
        for k in ("url", "download_url", "play_url", "web_content_link"):
            if isinstance(medias[0].get(k), str) and medias[0][k]:
                return medias[0][k]
    return ""


def resolve_link(share_id, pass_code, file_id):
    """取单个文件的下载直链，返回 {url, name, size}。

    注意：file_info 受前端设备签名头保护，后端直连当前会 captcha_invalid；
    这里保留请求骨架，等签名头方案补齐即可打通。失败时给人话引导。
    """
    _require_credentials()
    q = {
        "pass_code_token": _pass_token(),
        "space": "",
        "file_id": file_id,
        "share_id": share_id,
        "pass_code": pass_code,
        "device_id": _device_id(),
        "usage": "PLAY",
    }
    data = _get_json("/drive/v1/share/file_info", q)
    _raise_if_error(data)
    url = _extract_link(data)
    if not url:
        raise PanError("没从文件信息里取到下载地址；可在浏览器预览后复制直链，走直链直通下载")
    name = str(data.get("name") or "")
    size = int(data.get("size") or 0)
    return {"url": url, "name": name, "size": size}
