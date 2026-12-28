"""邮件工具：出草稿（.eml）、看邮件文件、真发（SMTP，需授权码）。"""
from pathlib import Path

from core import mail
from core.infra import config
from core.tools._framework.registry import resolve, tool


def _mail_cfg() -> dict:
    return config.load()


@tool(
    "mail_draft",
    "写一封邮件草稿，存成标准 .eml 文件（**不需要任何账号、也不发出去**）。"
    "双击用邮件客户端打开，或者把 .eml 拖进网页邮箱，改完自己点发送。"
    "正文是纯文本（想发 HTML 就给 html=true）；附件按路径带进草稿里。"
    "适合「帮我给客户写封说明邮件」这类——先看内容，满意了再发。",
    {
        "type": "object",
        "properties": {
            "to": {"type": "string", "description": "收件人，多个用逗号隔开"},
            "subject": {"type": "string", "description": "主题"},
            "body": {"type": "string", "description": "正文（纯文本；给 html=true 时按 HTML 处理）"},
            "attach": {"type": "string", "description": "附件路径，多个用分号隔开（可省）"},
            "cc": {"type": "string", "description": "抄送（可省）"},
            "html": {"type": "boolean", "description": "true 时正文按 HTML 发（可省）"},
            "out": {"type": "string", "description": "草稿存到哪；可省，默认工作目录下「草稿-主题.eml」"},
        },
        "required": ["to", "subject", "body"],
    },
    group="mail",
    mode="write",
)
def mail_draft(to: str, subject: str, body: str, attach: str = "", cc: str = "",
               html: bool = False, out: str = "") -> str:
    files = []
    for p in mail._extra_list(attach):
        f = resolve(p)
        if not f.is_file():
            return f"附件不存在：{f}"
        files.append(str(f))
    cfg = _mail_cfg()
    s = mail.settings(cfg)
    try:
        m = mail.build(to, subject, body, attach=files, cc=cc, sender=s["sender"], html=html)
    except Exception as e:                          # noqa: BLE001
        return f"拼邮件失败：{type(e).__name__}: {e}"
    if (out or "").strip():
        dst = resolve(out)
    else:
        from core.tools._framework import registry
        dst = Path(registry.WORK_DIR) / f"草稿-{mail.safe_name(subject)}.eml"
    try:
        mail.write_draft(m, dst)
    except OSError as e:
        return f"草稿写不进去：{e}"
    size = dst.stat().st_size
    head = f"[草稿 {dst.name} · {size} 字节]"
    if files:
        head += f"\n附件 {len(files)} 个：" + "、".join(Path(f).name for f in files)
    pre = (body or "").strip().replace("\n", " ")[:120]
    return (head + f"\n存到：{dst}\n收件人：{to}\n主题：{subject or '(无主题)'}\n正文开头：{pre}"
            "\n（这封还没发出去——双击打开或拖进网页邮箱，看过再点发送）")


@tool(
    "mail_send",
    "**真发一封邮件**（走 SMTP，需要账号：服务器地址 + 授权码）。"
    "这是外发动作，标准权限下每次都会先问你。"
    "没配账号时会明确告诉你缺哪项、去哪填；只想先看内容就用 mail_draft 出草稿。",
    {
        "type": "object",
        "properties": {
            "to": {"type": "string", "description": "收件人，多个用逗号隔开"},
            "subject": {"type": "string", "description": "主题"},
            "body": {"type": "string", "description": "正文"},
            "attach": {"type": "string", "description": "附件路径，多个用分号隔开（可省）"},
            "cc": {"type": "string", "description": "抄送（可省）"},
            "bcc": {"type": "string", "description": "密送（可省）"},
            "html": {"type": "boolean", "description": "true 时正文按 HTML 发（可省）"},
        },
        "required": ["to", "subject", "body"],
    },
    group="mail",
    mode="exec",
    danger=True,
    timeout=120,
)
def mail_send(to: str, subject: str, body: str, attach: str = "", cc: str = "",
              bcc: str = "", html: bool = False) -> str:
    cfg = _mail_cfg()
    err = mail.configured(cfg)
    if err:
        return err
    files = []
    for p in mail._extra_list(attach):
        f = resolve(p)
        if not f.is_file():
            return f"附件不存在：{f}"
        files.append(str(f))
    s = mail.settings(cfg)
    try:
        m = mail.build(to, subject, body, attach=files, cc=cc, bcc=bcc,
                       sender=s["sender"], html=html)
    except Exception as e:                          # noqa: BLE001
        return f"拼邮件失败：{type(e).__name__}: {e}"
    bad = mail.send(m, cfg)
    if bad:
        return bad
    n = len(files)
    return (f"已发出：{to}\n主题：{subject or '(无主题)'}"
            + (f"\n附件 {n} 个" if n else "")
            + f"\n（发信账号 {s['sender']} @ {s['host']}:{s['port']}）")


@tool(
    "mail_read",
    "读一封本地邮件文件（.eml）的抬头和正文——只有标题、发件人、正文和附件名，"
    "不连任何服务器。收到的邮件存成 .eml 后可以用它读。",
    {
        "type": "object",
        "properties": {
            "path": {"type": "string", "description": ".eml 文件路径"},
            "limit": {"type": "integer", "description": "正文最多给多少字，默认 4000"},
        },
        "required": ["path"],
    },
    group="mail",
    mode="read",
)
def mail_read(path: str, limit: int = 4000) -> str:
    f = resolve(path)
    if not f.is_file():
        return f"文件不存在：{f}"
    if f.suffix.lower() not in (".eml", ".msg", ""):
        return f"{f.name} 不像邮件文件（只认 .eml）。"
    try:
        d = mail.read_eml(f)
    except Exception as e:                          # noqa: BLE001
        return f"读邮件失败：{type(e).__name__}: {e}"
    head = (f"[{f.name}]\n主题：{d['subject'] or '(无)'}\n"
            f"发件人：{d['from'] or '(无)'}\n收件人：{d['to'] or '(无)'}")
    if d["cc"]:
        head += f"\n抄送：{d['cc']}"
    if d["date"]:
        head += f"\n时间：{d['date']}"
    if d["attachments"]:
        head += "\n附件：" + "、".join(d["attachments"])
    body = (d["text"] or "").strip()
    if not body:
        return head + "\n（正文是空的，或者只有附件）"
    cap = max(200, int(limit or 4000))
    if len(body) > cap:
        body = body[:cap] + f"\n…（还有 {len(body) - cap} 字没显示）"
    return head + "\n\n" + body
