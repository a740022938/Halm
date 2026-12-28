"""邮件工具测试：mail_draft / mail_read / mail_send。

真发不出去也没关系——这台机器本来就没有授权码。所以「发」这条用**本地假 SMTP 服务器**
（裸 socket 说 SMTP 协议）验到底：EHLO → AUTH LOGIN → MAIL FROM → RCPT TO → DATA 全走一遍，
把收到的信原样解析回来，核对主题、正文、附件、抄送都在。
「没配账号」「授权码错」「服务器连不上」三种坏情况也各验一条，全部要给人话不抛异常。
"""
from __future__ import annotations

import os
import re
import shutil
import socketserver
import sys
import threading
from email import message_from_bytes, policy
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

PASS = FAIL = 0


def check(name, cond, detail=""):
    global PASS, FAIL
    if cond:
        PASS += 1
        print(f"  ok   {name}")
    else:
        FAIL += 1
        print(f"  FAIL {name}  {detail}")


class FakeSMTP(socketserver.StreamRequestHandler):
    """够用就行的 SMTP 服务器：只认 AUTH LOGIN 与一封信，收到就存进 got。"""

    def handle(self):
        self.wfile.write(b"220 fake.smtp ready\r\n")
        while True:
            line = self.rfile.readline()
            if not line:
                return
            cmd = line.decode("utf-8", "replace").strip()
            up = cmd.upper()
            if up.startswith("EHLO") or up.startswith("HELO"):
                self.wfile.write(b"250-fake.smtp\r\n250-AUTH LOGIN PLAIN\r\n250 OK\r\n")
            elif up.startswith("AUTH LOGIN"):
                self.wfile.write(b"334 VXNlcm5hbWU6\r\n")
                self.rfile.readline()                    # 用户名（base64）
                self.wfile.write(b"334 UGFzc3dvcmQ6\r\n")
                self.rfile.readline()                    # 授权码（base64）
                self.server.authed = True
                self.wfile.write(b"235 Authentication successful\r\n")
            elif up.startswith("MAIL FROM"):
                self.server.from_addr = cmd
                self.wfile.write(b"250 OK\r\n")
            elif up.startswith("RCPT TO"):
                self.server.rcpts.append(cmd)
                self.wfile.write(b"250 OK\r\n")
            elif up.startswith("DATA"):
                self.wfile.write(b"354 End data with <CR><LF>.<CR><LF>\r\n")
                buf = []
                while True:
                    ln = self.rfile.readline()
                    if ln in (b".\r\n", b".\n", b""):
                        break
                    buf.append(ln)
                self.server.got.append(b"".join(buf))
                self.wfile.write(b"250 OK queued\r\n")
            elif up.startswith("QUIT"):
                self.wfile.write(b"221 Bye\r\n")
                return
            elif up.startswith("RSET") or up.startswith("NOOP"):
                self.wfile.write(b"250 OK\r\n")
            else:
                self.wfile.write(b"250 OK\r\n")


class Server(socketserver.ThreadingTCPServer):
    allow_reuse_address = True

    def __init__(self, addr):
        super().__init__(addr, FakeSMTP)
        self.got = []
        self.rcpts = []
        self.from_addr = ""
        self.authed = False


def main():
    from core import mail
    from core.infra import config
    from core.tools._framework import loader, registry
    from core.toolnames import ZH

    loader.load_builtin()
    print("1. 登记接线")
    for name, zh, mode in (("mail_draft", "写信", "write"),
                           ("mail_send", "发邮件", "exec"),
                           ("mail_read", "读邮件", "read")):
        t = registry.REGISTRY.get(name)
        check(f"{name} 已登记", t is not None)
        check(f"{name} 权限档 = {mode}", getattr(t, "mode", "") == mode, getattr(t, "mode", ""))
        check(f"{name} 挂在邮件组", getattr(t, "group", "") == "mail", getattr(t, "group", ""))
        check(f"{name} 有中文名", ZH.get(name) == zh, ZH.get(name))
    check("发信是危险动作（标准档每次要确认）",
          bool(getattr(registry.REGISTRY["mail_send"], "danger", False)))
    check("邮件组默认就下发（不靠场景触发）", "mail" in config.LAZY_BASE, config.LAZY_BASE)
    from core.agent import Agent
    check("草稿进产物卡（认 out）", Agent.ARTIFACT_ARGS.get("mail_draft") == "out",
          Agent.ARTIFACT_ARGS.get("mail_draft"))

    print("2. 没配账号时说清缺什么")
    err = mail.configured({})
    check("缺服务器/账号/授权码都说出来",
          "服务器地址" in err and "登录账号" in err and "授权码" in err, err)
    check("指出草稿这条替代路", "草稿" in err, err)
    check("mail_send 直接把这句递回去",
          "授权码" in registry.REGISTRY["mail_send"].func(to="a@b.c", subject="s", body="b"))

    print("3. 草稿：写出来能再读回来")
    tmp = ROOT / "work" / f"mail-{os.getpid()}"
    tmp.mkdir(parents=True, exist_ok=True)
    att = tmp / "附件-测试.txt"
    att.write_text("附件内容", encoding="utf-8")
    try:
        out = tmp / "草稿.eml"
        r = registry.REGISTRY["mail_draft"].func(
            to="wang@example.com", subject="周报：本周进度", body="本周完成了三件事。\n下周继续。",
            attach=str(att), cc="boss@example.com", out=str(out))
        check("草稿落到指定位置", out.is_file(), r[:80])
        check("回执说明还没发出去", "还没发出去" in r, r[-60:])
        d = mail.read_eml(out)
        check("主题回来没乱码", d["subject"] == "周报：本周进度", d["subject"])
        check("正文回来没乱码", "本周完成了三件事" in d["text"], d["text"][:40])
        check("抄送在", "boss@example.com" in d["cc"], d["cc"])
        check("附件名在", d["attachments"] == ["附件-测试.txt"], d["attachments"])
        check("附件内容真进去了", b"attachment" in out.read_bytes())

        r2 = registry.REGISTRY["mail_draft"].func(
            to="a@b.c", subject="默认位置", body="正文")
        dflt = re.search(r"存到：(.+)", r2).group(1).strip()
        check("不给 out 就落工作目录", Path(dflt).is_file() and Path(dflt).name.startswith("草稿-"),
              dflt)
        Path(dflt).unlink(missing_ok=True)

        r3 = registry.REGISTRY["mail_draft"].func(
            to="a@b.c", subject="缺附件", body="x", attach=str(tmp / "没有这个.txt"))
        check("附件不存在就说清楚", "附件不存在" in r3, r3[:60])

        print("4. 读邮件：抬头、正文、HTML 去标签、长文截断")
        r4 = registry.REGISTRY["mail_read"].func(path=str(out))
        check("读出来带主题", "周报：本周进度" in r4, r4[:60])
        check("读出来带附件名", "附件-测试.txt" in r4, r4[:200])
        html = tmp / "html.eml"
        html.write_bytes(
            "From: x@y.z\r\nTo: a@b.c\r\nSubject: HTML 测试\r\n"
            "Content-Type: text/html; charset=utf-8\r\n\r\n"
            "<p>加粗的<b>重点</b></p>".encode("utf-8"))
        r5 = registry.REGISTRY["mail_read"].func(path=str(html))
        check("HTML 正文去掉标签", "加粗的重点" in r5 and "<b>" not in r5, r5[-80:])
        longeml = tmp / "long.eml"
        longeml.write_bytes(("From: x@y.z\r\nSubject: 长\r\n\r\n" + "字" * 9000).encode("utf-8"))
        r6 = registry.REGISTRY["mail_read"].func(path=str(longeml), limit=500)
        check("长正文截断并报剩余", "还有" in r6 and len(r6) < 2000, len(r6))
        r7 = registry.REGISTRY["mail_read"].func(path=str(tmp / "没有.eml"))
        check("文件不存在给人话", "不存在" in r7, r7[:40])

        print("5. 真发：本地假 SMTP 走一遍 AUTH LOGIN + DATA")
        srv = Server(("127.0.0.1", 0))
        port = srv.server_address[1]
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        cfg = {"mail": {"host": "127.0.0.1", "port": port, "user": "me@example.com",
                        "password": "authcode123", "sender": "me@example.com",
                        "ssl": False, "starttls": False}}
        real_load = config.load
        config.load = lambda: cfg
        try:
            r8 = registry.REGISTRY["mail_send"].func(
                to="you@example.com", subject="真发测试", body="这封信是假的服务器收的。",
                attach=str(att), cc="cc@example.com")
            check("回执说已发出", "已发出" in r8, r8[:80])
            check("服务器确实收到了一封", len(srv.got) == 1, len(srv.got))
            check("登录走的是 AUTH LOGIN", srv.authed is True)
            check("发件人地址对", "me@example.com" in srv.from_addr, srv.from_addr)
            check("收件人 + 抄送都投了", len(srv.rcpts) == 2, srv.rcpts)
            if srv.got:
                msg = message_from_bytes(srv.got[0], policy=policy.default)
                check("收到的主题对", str(msg["Subject"]) == "真发测试", str(msg["Subject"]))
                check("收到的正文对", "假的服务器" in msg.get_body(preferencelist=("plain",)).get_content(), msg.get_body(preferencelist=("plain",)).get_content()[:40])
                atts = [p.get_filename() for p in msg.iter_attachments()]
                check("附件跟着到了", atts and "附件-测试.txt" in atts[0], atts)

            bad = {"mail": dict(cfg["mail"], password="错的")}
            config.load = lambda: bad
            r9 = registry.REGISTRY["mail_send"].func(to="you@example.com", subject="x", body="y")
            check("授权码错 → 指路重开 SMTP/重生成", "授权码" in r9, r9[:80])

            config.load = lambda: {"mail": dict(cfg["mail"], port=1)}
            r10 = registry.REGISTRY["mail_send"].func(to="you@example.com", subject="x", body="y")
            check("连不上 → 报主机端口，不抛", "连不上" in r10 or "发信失败" in r10, r10[:90])
        finally:
            config.load = real_load
            srv.shutdown()
            srv.server_close()
    finally:
        shutil.rmtree(tmp, ignore_errors=True)

    print(f"\n邮件工具测试 {PASS + FAIL}/{PASS + FAIL}，通过 {PASS}，失败 {FAIL}")
    return 0 if FAIL == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
