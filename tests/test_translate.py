"""整篇文档翻译测试：translate_file / core/translate.py。

不真连模型——测试要能离线、几秒跑完。把 `_chat` 换成一个「照规矩翻」的假模型：
它认得 <<<n>>> 标记、按标记回段，于是分块/核对/回退这三层逻辑都能被确定性地核到。
另有一个「不听话的假模型」（把几段合成一段、编号吞掉），专门验退回逐段翻那条路。
"""
from __future__ import annotations

import os
import re
import shutil
import sys
import tempfile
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


MARK = re.compile(r"<<<(\d+)>>>\n(.*?)(?=<<<\d+>>>|\Z)", re.S)


def good_model(cfg, lang, user_text, timeout=180.0):
    """守规矩的假模型：标记原样带回，每段前面加「译·」。"""
    hits = MARK.findall(user_text)
    if not hits:
        return "[译]" + user_text.strip()
    return "\n".join(f"<<<{n}>>>\n[译]{body.strip()}" for n, body in hits)


def lazy_model(cfg, lang, user_text, timeout=180.0):
    """不守规矩的假模型：把整块当成一段回，编号也丢掉。"""
    body = MARK.sub("", user_text)
    return "[整块混译]" + body.strip()


def boom_model(cfg, lang, user_text, timeout=180.0):
    raise RuntimeError("引擎没起来")


def main():
    from core import translate
    from core.tools._framework import loader, registry
    from core.toolnames import ZH

    loader.load_builtin()
    print("1. 登记接线")
    t = registry.REGISTRY.get("translate_file")
    check("translate_file 已登记", t is not None)
    check("走 write 档（要落文件）", getattr(t, "mode", "") == "write", getattr(t, "mode", ""))
    check("挂在文本组", getattr(t, "group", "") == "text", getattr(t, "group", ""))
    check("有中文名", ZH.get("translate_file") == "译文档", ZH.get("translate_file"))
    check("给了长超时（整篇翻很慢）", (getattr(t, "timeout", 0) or 0) >= 600,
          getattr(t, "timeout", None))
    from core.agent import Agent
    check("产物卡认 out 参数", Agent.ARTIFACT_ARGS.get("translate_file") == "out",
          Agent.ARTIFACT_ARGS.get("translate_file"))

    print("2. 语言名")
    check("en → 英文", translate.lang_name("en") == "英文")
    check("zh → 中文（文件名里也用它）", translate.lang_name("zh") == "中文")
    check("直接写中文名也认", translate.lang_name("日文") == "日文")
    check("空着兜底中文", "中文" in translate.lang_name(""), translate.lang_name(""))

    print("3. 切块：代码块整段不碰")
    doc = ("# 标题\n\n第一段。\n\n```python\nprint('中文不进模型')\n```\n\n第二段。\n")
    blocks = translate.split_blocks(doc)
    check("切成 3 块（正文 / 代码 / 正文）", len(blocks) == 3, [b["kind"] for b in blocks])
    check("代码块原样保留", blocks[1]["kind"] == "code" and "print('中文不进模型')" in blocks[1]["body"])
    check("正文块标成 text", blocks[0]["kind"] == "text" and blocks[2]["kind"] == "text")

    paras = translate.paragraphs("甲\n\n乙\n\n丙")
    check("按空行切段、保住分隔符", paras[0] == "甲" and paras[1] == "\n\n" and paras[4] == "丙", paras)

    print("4. 分块与编号解析")
    many = [f"第{i}段" + "字" * 400 for i in range(12)]
    groups = translate._pack(many)
    check("每块不超过 CHUNK", all(sum(len(many[i]) for i in g) <= translate.CHUNK for g in groups),
          [sum(len(many[i]) for i in g) for g in groups])
    check("不丢段、不乱序", [i for g in groups for i in g] == list(range(12)), groups)
    ok_text = "<<<1>>>\n甲\n<<<2>>>\n乙"
    check("正常编号能拆回两段", translate._parse(ok_text, 2) == ["甲", "乙"], translate._parse(ok_text, 2))
    check("少一段 → 判失败", translate._parse("<<<1>>>\n甲", 2) is None)
    check("编号重复 → 判失败", translate._parse("<<<1>>>\n甲\n<<<1>>>\n乙", 2) is None)
    check("编号跳号 → 判失败", translate._parse("<<<1>>>\n甲\n<<<3>>>\n乙", 2) is None)

    print("5. 翻译主流程（假模型守规矩）")
    real_chat = translate._chat
    translate._chat = good_model
    try:
        res = translate.translate_text(doc, "en", {"provider": "x"})
        check("没报错", not res.get("error"), res.get("error"))
        check("正文翻了", "第一段" in res["text"] and "[译]" in res["text"], res["text"][:80])
        check("代码块原样带过去", "print('中文不进模型')" in res["text"])
        check("结构没坏（标题还在）", "# 标题" in res["text"] or "[译]# 标题" in res["text"], res["text"][:60])
        check("没有触发回退", res["falls"] == 0, res["falls"])
        check("报出段数", res["paras"] >= 3, res["paras"])
    finally:
        translate._chat = real_chat

    print("6. 假模型不守规矩 → 退回逐段翻，一段不丢")
    translate._chat = lazy_model
    try:
        res = translate.translate_text("甲段。\n\n乙段。\n\n丙段。", "en", {"provider": "x"})
        check("触发了回退", res["falls"] >= 1, res["falls"])
        check("三段都还在（一段没丢）",
              all(k in res["text"] for k in ("甲段", "乙段", "丙段")), res["text"])
    finally:
        translate._chat = real_chat

    print("7. 模型起不来 → 说清楚，不留半截文件")
    translate._chat = boom_model
    tmp = ROOT / "work" / f"trans-{os.getpid()}"
    tmp.mkdir(parents=True, exist_ok=True)
    try:
        src = tmp / "文.md"
        src.write_text("正文一段。", encoding="utf-8")
        res = translate.translate_file(src, "en", cfg={"provider": "x"})
        check("错误带原因", "引擎没起来" in (res.get("error") or ""), res.get("error"))
        check("没落半截译文", not (tmp / "文.英文.md").exists())
    finally:
        translate._chat = real_chat

    print("8. 落文件（假模型守规矩）")
    translate._chat = good_model
    try:
        src = tmp / "报告.md"
        src.write_text("# 前言\n\n第一段。\n\n第二段。\n", encoding="utf-8")
        out = translate.translate_file(src, "en", cfg={"provider": "x"})
        check("默认名字 = 原名.英文.md", Path(out["path"]).name == "报告.英文.md", out["path"])
        check("译文非空", Path(out["path"]).read_text(encoding="utf-8").strip() != "")
        check("原文没被动", "第一段" in src.read_text(encoding="utf-8"))
        n1 = len(Path(out["path"]).read_bytes())
        r2 = registry.REGISTRY["translate_file"].func(
            path=str(src), to="ja", out=str(tmp / "自定义.txt"))
        check("给了 out 就存到那儿", (tmp / "自定义.txt").is_file())
        check("回执里点了路径", str(tmp / "自定义.txt") in r2, r2[:120])
        check("回执带开头预览", "开头是" in r2, r2[-120:])
        check("out 写的是自定义文件，不是原文", n1 > 0 and (tmp / "自定义.txt").stat().st_size > 0)

        gbk = tmp / "国标.txt"
        gbk.write_bytes("这是国标编码的一段话。".encode("gbk"))
        r3 = registry.REGISTRY["translate_file"].func(path=str(gbk), to="en")
        check("gbk 文件也读得出来", "存到" in r3, r3[:120])

        big = translate.MAX_CHARS
        translate.MAX_CHARS = 10
        try:
            r4 = registry.REGISTRY["translate_file"].func(path=str(src), to="en")
            check("超上限明说、不硬跑", "超过" in r4, r4[:80])
        finally:
            translate.MAX_CHARS = big
    finally:
        translate._chat = real_chat

    print("9. 坏输入都给人话")
    r = registry.REGISTRY["translate_file"].func(path=str(tmp / "没有这个.md"), to="en")
    check("文件不存在", "不存在" in r, r[:60])
    docx = tmp / "报告.docx"
    docx.write_bytes(b"PK\x03\x04")
    r = registry.REGISTRY["translate_file"].func(path=str(docx), to="en")
    check("docx 不按纯文本硬翻，指路 doc_read", ".docx" in r and "doc_read" in r, r[:100])

    print("10. 端到端：真 HTTP + 真 SSE（本地假模型服务）")
    # 本机模型没起的时候也得能验：起一个只会 SSE 应答的小服务，把整条
    # 「拼请求 → 解析流 → 拆块 → 落文件」走一遍。这一层验的是接线，不是模型水平。
    import json
    import threading
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

    class H(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def do_POST(self):
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            user = [m for m in body["messages"] if m["role"] == "user"][-1]["content"]
            hits = MARK.findall(user)
            text = ("\n".join(f"<<<{n}>>>\n[EN]{b.strip()}" for n, b in hits)
                    if hits else "[EN]" + user.strip())
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.end_headers()
            for piece in (text[:20], text[20:]):
                if not piece:
                    continue
                self.wfile.write(("data: " + json.dumps(
                    {"choices": [{"delta": {"content": piece}}]}) + "\n\n").encode())
            self.wfile.write(("data: " + json.dumps(
                {"choices": [], "usage": {"prompt_tokens": 10, "completion_tokens": 10}})
                + "\n\n").encode())
            self.wfile.write(b"data: [DONE]\n\n")

    srv = ThreadingHTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    port = srv.server_address[1]
    cfg = {"provider": "mock", "providers": {"mock": {
        "label": "假服务", "base_url": f"http://127.0.0.1:{port}/v1", "model": "mock",
        "api_key": "sk-mock", "temperature": 0.0, "request_timeout": 20, "thinking": False,
        "name": "local"}}}
    tmp2 = ROOT / "work" / f"trans-e2e-{os.getpid()}"
    tmp2.mkdir(parents=True, exist_ok=True)
    try:
        f = tmp2 / "端到端.md"
        f.write_text("# 标题\n\n第一段。\n\n第二段。\n\n```py\nx = 1\n```\n", encoding="utf-8")
        out = translate.translate_file(f, "en", cfg=cfg)
        check("走真 HTTP 链路翻完", not out.get("error"), out.get("error"))
        txt = Path(out["path"]).read_text(encoding="utf-8") if out.get("path") else ""
        check("模型回的 [EN] 真落进译文", "[EN]" in txt, txt[:80])
        check("代码块没被送去翻", "x = 1" in txt and "[EN]x = 1" not in txt, txt[-60:])
        check("编号对得上、没回退", out.get("falls") == 0, out.get("falls"))
    finally:
        srv.shutdown()
        shutil.rmtree(tmp2, ignore_errors=True)

    shutil.rmtree(tmp, ignore_errors=True)

    print(f"\n文档翻译测试 {PASS + FAIL}/{PASS + FAIL}，通过 {PASS}，失败 {FAIL}")
    return 0 if FAIL == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
