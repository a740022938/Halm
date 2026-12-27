"""邮件：出草稿（.eml）、读邮件文件、真发（SMTP）。

为什么要拆成三件、而不是一个大 `send_mail`：
  - **出草稿**是零风险的：写成一个标准 .eml，任何邮件客户端/网页邮箱都能打开、改成你要的样子再发。
    没有授权码也能用这一半——这也是大多数时候真正想要的（写好了我再看一遍）。
  - **真发**是外发动作，必须走确认闸门；而且它依赖账号（SMTP 地址 + 授权码）。
  - **读邮件**只吃本地 .eml 文件，不连任何服务器。

授权码不是登录密码：QQ/163/企业邮都有单独的「SMTP 授权码」，忘了就在邮箱设置里生成一个。
"""
from __future__ import annotations

import mimetypes
import re
import smtplib
import ssl
from email.message import EmailMessage
from email.utils import formatdate, make_msgid
from pathlib import Path

DEFAULTS = {
    "host": "",            # 如 smtp.qq.com
    "port": 465,           # 465 走 SSL，587 走 STARTTLS，25 明文
    "user": "",            # 登录名，通常就是邮箱地址
    "password": "",        # 授权码（不是登录密码）
    "sender": "",          # 发件人地址；空就跟着 user
    "ssl": True,           # 465 必须 True
    "starttls": True,      # ssl=false 时是否 STARTTLS（587 要开，25 一般关）
}

_BAD = re.compile(r'[\\/:*?"<>|\r\n\t]')


def settings(cfg: dict | None) -> dict:
    """取邮件配置，缺的用默认值补上（老配置里没有 mail 段也照常工作）。"""
    got = dict(DEFAULTS)
    got.update(((cfg or {}).get("mail") or {}))
    got["port"] = int(got.get("port") or 465)
    got["sender"] = (got.get("sender") or got.get("user") or "").strip()
    return got


def configured(cfg: dict | None) -> str:
    """能用返回空串；不能返回一句人话（说清缺哪一项、去哪儿填）。"""
    s = settings(cfg)
    miss = []
    if not s["host"]:
        miss.append("服务器地址（如 smtp.qq.com）")
    if not s["user"]:
        miss.append("登录账号")
    if not s["password"]:
        miss.append("授权码（不是登录密码，邮箱设置里生成）")
    if miss:
        return ("邮件还没配发信账号，缺：" + "、".join(miss)
                + "。填到 config/config.json 的 mail 段（host / port / user / password / sender）。"
                "没有授权码也能用另一半：让我出草稿（.eml），你打开邮件客户端或网页邮箱粘进去发。")
    return ""


def _extra_list(attach) -> list[str]:
    if not attach:
        return []
    if isinstance(attach, (list, tuple)):
        items = [str(x) for x in attach]
    else:
        items = re.split(r"[;\n]", str(attach))
    return [x.strip().strip('"') for x in items if x.strip()]


def build(to: str, subject: str, body: str, attach=None, cc: str = "",
          bcc: str = "", sender: str = "", html: bool = False) -> EmailMessage:
    """拼一封标准邮件（RFC 5322）。附件按后缀猜类型，中文文件名照原样带上。"""
    m = EmailMessage()
    m["Subject"] = subject or "(无主题)"
    m["From"] = sender or ""
    m["To"] = to or ""
    if cc:
        m["Cc"] = cc
    if bcc:
        m["Bcc"] = bcc
    m["Date"] = formatdate(localtime=True)
    m["Message-ID"] = make_msgid()
    if html:
        m.set_content("（这是一封 HTML 邮件，用支持 HTML 的客户端查看）", charset="utf-8")
        m.add_alternative(body or "", subtype="html", charset="utf-8")
    else:
        m.set_content(body or "", charset="utf-8")
    for p in _extra_list(attach):
        f = Path(p)
        ctype, _enc = mimetypes.guess_type(f.name)
        maintype, subtype = (ctype or "application/octet-stream").split("/", 1)
        m.add_attachment(f.read_bytes(), maintype=maintype, subtype=subtype, filename=f.name)
    return m


def safe_name(subject: str, limit: int = 40) -> str:
    s = _BAD.sub("", (subject or "").strip())[:limit].strip() or "无主题"
    return s


def write_draft(m: EmailMessage, out: Path) -> Path:
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_bytes(bytes(m))
    return out


def read_eml(path) -> dict:
    """读一封 .eml：头 + 正文（纯文本优先，没有就退回 HTML 去标签）。"""
    from email import message_from_bytes, policy
    raw = Path(path).read_bytes()
    msg = message_from_bytes(raw, policy=policy.default)
    text = ""
    if msg.is_multipart():
        plain = msg.get_body(preferencelist=("plain",))
        if plain is not None:
            text = plain.get_content()
        else:
            htm = msg.get_body(preferencelist=("html",))
            if htm is not None:
                text = re.sub(r"<[^>]+>", "", htm.get_content())
    else:
        ctype = msg.get_content_type()
        if ctype == "text/plain":
            text = msg.get_content()
        elif ctype == "text/html":
            text = re.sub(r"<[^>]+>", "", msg.get_content())
        else:
            text = ""
    names = [p.get_filename() for p in msg.iter_attachments()]
    return {
        "subject": str(msg.get("Subject") or ""),
        "from": str(msg.get("From") or ""),
        "to": str(msg.get("To") or ""),
        "cc": str(msg.get("Cc") or ""),
        "date": str(msg.get("Date") or ""),
        "text": text,
        "attachments": [n for n in names if n],
    }


def send(m: EmailMessage, cfg: dict | None, timeout: float = 30.0) -> str:
    """真发。返回空串表示成功，否则一句人话。"""
    err = configured(cfg)
    if err:
        return err
    s = settings(cfg)
    to_list = [x.strip() for x in re.split(r"[,;]", str(m["To"] or "")) if x.strip()]
    for key in ("Cc", "Bcc"):
        to_list += [x.strip() for x in re.split(r"[,;]", str(m.get(key) or "")) if x.strip()]
    if not to_list:
        return "没有收件人，发不出去。"
    try:
        if s["ssl"]:
            srv = smtplib.SMTP_SSL(s["host"], s["port"], timeout=timeout,
                                   context=ssl.create_default_context())
        else:
            srv = smtplib.SMTP(s["host"], s["port"], timeout=timeout)
        try:
            srv.ehlo()
            if not s["ssl"] and s["starttls"] and s["port"] != 25:
                srv.starttls(context=ssl.create_default_context())
                srv.ehlo()
            srv.login(s["user"], s["password"])
            srv.send_message(m, from_addr=s["sender"], to_addrs=to_list)
        finally:
            try:
                srv.quit()
            except Exception:                       # silent-ok: 信已经发出去了，QUIT 没握上手不算失败
                pass
    except smtplib.SMTPAuthenticationError:
        return ("登录被拒：授权码不对，或者这家邮箱要单独开 SMTP 服务（网页版设置里开启后重新生成授权码）。")
    except UnicodeEncodeError:
        # 授权码/账号里混进了中文标点或别的字符串时，smtplib 在 base64 这一步才会炸，
        # 报的是 'ascii' codec 这种看不懂的话——这里替它说人话
        return "登录信息里有非 ASCII 字符（像是粘进了中文或空格），检查账号和授权码是不是原样复制的。"
    except smtplib.SMTPConnectError as e:
        return f"连不上发信服务器 {s['host']}:{s['port']}：{e}"
    except (OSError, smtplib.SMTPException) as e:
        return f"发信失败：{type(e).__name__}: {e}"
    return ""
