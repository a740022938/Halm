"""手机局域网接入层测试：鉴权、路由、事件订阅、闸门回送。

不真跑一轮对话（不连模型）：内核只构造不执行；HTTP 层验令牌、页面、
状态接口与闸门回送路由。真流式对话留真机验证。
"""
import base64
import http.cookiejar
import json
import shutil
import sys
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from core import attach, think, tools, tts
from core.infra import config
from core.phone import PhoneServer, RemoteAgent  # noqa: E402

checks = []
PORT = 8799


def check(name, ok, detail=""):
    checks.append(bool(ok))
    print(("  OK  " if ok else "  FAIL") + f" {name}" + (f" — {detail}" if detail else ""))


def _get(base, path, token=""):
    url = base + path
    if token:
        url += ("&" if "?" in path else "?") + "token=" + urllib.parse.quote(token)
    return urllib.request.urlopen(url, timeout=5)


def _open_page(base, token):
    """像手机浏览器那样走一遍：带票进首页 → 跟着 302 → cookie 存进罐子 → 落在 `/v2`。

    这一步是 S7b-4 之后的**正常入口**：地址栏最后是干净的 `/v2`，票在 cookie 里。
    S9-8c 老内联页下线后 `/` 也落到同一张页，但换票统一跳到 `/v2`。
    """
    jar = http.cookiejar.CookieJar()
    opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(jar))
    r = opener.open(base + "/?token=" + urllib.parse.quote(token), timeout=5)
    return r, jar


def _cookie(jar):
    return "; ".join(f"{c.name}={c.value}" for c in jar)


def _post(base, path, body, token):
    req = urllib.request.Request(
        base + path + "?token=" + urllib.parse.quote(token),
        data=json.dumps(body).encode("utf-8"),
        headers={"Content-Type": "application/json"}, method="POST")
    return urllib.request.urlopen(req, timeout=5)


def main():
    work = ROOT / "data" / "phone-test"
    bak = ROOT / "data" / "phone-test-bak"
    shutil.rmtree(work, ignore_errors=True)
    shutil.rmtree(bak, ignore_errors=True)
    work.mkdir(parents=True)

    cfg = config.load()
    # 会话库/下载/产物都指到临时库，避免测试读写真实 data/sessions 与 config.json
    config.DATA_DIR = work
    cfg["work_dir"] = str(work)
    cfg["access"] = "full"
    cfg["phone"] = {"enabled": True, "host": "127.0.0.1", "port": PORT, "token": "test-token"}
    attach.DIR = work / "attachments"
    tools.configure(cfg)
    tools.load_all()

    # ── 远程会话：事件订阅 / 缓冲 ──────────────────────────
    print("1. 远程会话事件订阅")
    remote = RemoteAgent(cfg)
    check("初始空闲", remote.busy is False)
    check("初始会话为空", remote.history() == [])

    got = []
    hist = remote.subscribe(lambda ev: got.append(ev))
    check("订阅先回填历史（空）", hist == [])
    remote._on_event({"type": "status", "text": "你好"})
    remote._on_event({"type": "note", "text": "自检结论"})
    check("事件推给订阅者", len(got) == 2, str(got))
    check("缓冲可回看", len(remote.events_history()) == 2)
    remote.unsubscribe(lambda ev: got.append(ev))  # 没注册过，不报错
    remote._on_event({"type": "delta", "text": "x"})
    check("退订不影响已订阅者", len(got) == 3)

    try:
        remote.send("   ")
        check("空文本被拒", False)
    except ValueError as e:
        check("空文本被拒", "说点什么" in str(e), str(e))

    # ── HTTP 服务 ──────────────────────────────────────────
    print("2. HTTP 鉴权与路由")
    ps = PhoneServer(cfg)
    ps.remote = remote
    ps.start()
    base = f"http://127.0.0.1:{PORT}"
    token = ps.token

    # 无令牌 → 401，且返回可读 HTML 而不是 JSON 下载体
    try:
        _get(base, "/")
        check("无令牌被拒", False)
    except urllib.error.HTTPError as e:
        ct = e.headers.get("Content-Type", "")
        body = e.read().decode("utf-8")
        check("无令牌被拒 401", e.code == 401, str(e.code))
        check("401 返回 HTML 提示页", "text/html" in ct and "失效" in body, ct)

    # 错令牌 → 401
    try:
        _get(base, "/", token="wrong")
        check("错令牌被拒", False)
    except urllib.error.HTTPError as e:
        check("错令牌被拒 401", e.code == 401, str(e.code))

    # POST 无令牌同样回 HTML 提示页
    try:
        req = urllib.request.Request(base + "/api/chat", data=b"{}",
                                     headers={"Content-Type": "application/json"}, method="POST")
        urllib.request.urlopen(req, timeout=5)
        check("POST 无令牌被拒", False)
    except urllib.error.HTTPError as e:
        ct = e.headers.get("Content-Type", "")
        check("POST 401 也是 HTML", e.code == 401 and "text/html" in ct, ct)

    # 对令牌：首页（走真实入口：换票 → 跳转 → 落在干净的 /v2）
    r, jar = _open_page(base, token)
    html = r.read().decode("utf-8")
    check("换票后地址落在不带参数的 /v2", r.geturl() == base + "/v2", r.geturl())
    check("罐子里拿到了会话票", any(c.name == "halm" for c in jar), [c.name for c in jar])
    check("首页 200 且含标题", r.status == 200 and "<title>Agent</title>" in html, str(r.status))
    check("骨架里有气泡流与输入框", 'id="feed"' in html and 'id="input"' in html)
    # 注入点都在 HTML 里（内容和行为在外链 js 里，另取一份验）
    for mark in ('id="taskList"', 'id="artList"', 'id="sessList"', 'id="engList"'):
        check(f"首页有 {mark} 容器", mark in html, mark)
    req = urllib.request.Request(
        base + "/v2/js/app.js", headers={"Cookie": _cookie(jar)})
    with urllib.request.urlopen(req, timeout=5) as resp:
        appjs = resp.read().decode("utf-8")
    check("app.js 走真接口取得（静态资源带 cookie）", len(appjs) > 20000, str(len(appjs)))
    for mark in ("task_phase", "acceptance", "guard", "task_done", "loadTasks",
                 "toggleTaskDetail"):
        check(f"app.js 含自治任务渲染钩子 {mark}", mark in appjs, mark)
    for mark in ('id="goalInput"', 'id="goalBtn"'):
        check(f"首页有派活框 {mark}", mark in html, mark)
    for mark in ("/api/auto/start", "/api/auto/resume",
                 "/api/auto/stop", "/api/auto/confirm", "/api/auto/task"):
        check(f"app.js 含自治任务入口钩子 {mark}", mark in appjs, mark)

    # token 在地址栏上：页面与所有应答都得压住 Referer，否则点开外链就把 token
    # 当 Referer 送给对方站点；正文链接必须 rel="noopener noreferrer"。
    check("首页压 Referer（meta）", '<meta name="referrer" content="no-referrer">' in html)
    check("首页应答带 Referrer-Policy",
          r.headers.get("Referrer-Policy") == "no-referrer",
          r.headers.get("Referrer-Policy"))
    check("正文外链不带 Referer",
          'rel="noopener noreferrer"' in (ROOT / "core" / "phone" / "static" / "v2"
                                          / "js" / "md.js").read_text(encoding="utf-8"))

    # 状态接口
    r = _get(base, "/api/state", token)
    state = json.loads(r.read().decode("utf-8"))
    check("状态接口返回 busy/history", "busy" in state and "history" in state, str(state))

    # 二维码 PNG（装了 qrcode 才出图，缺库回 404）
    r = _get(base, "/qr", token)
    png = r.read()
    ctype = r.headers.get("Content-Type", "")
    check("二维码 /qr 返回 PNG", r.status == 200 and ctype.startswith("image/png")
          and png[:8] == b"\x89PNG\r\n\x1a\n", ctype)

    # 404
    try:
        _get(base, "/nope", token)
        check("未知路由 404", False)
    except urllib.error.HTTPError as e:
        check("未知路由 404", e.code == 404, str(e.code))

    # 闸门回送路由（不联网，只验通道通）
    r = _post(base, "/api/approval", {"call_id": "c1", "allow": True}, token)
    check("审批回送 200", r.status == 200)
    r = _post(base, "/api/answer", {"call_id": "c2", "picks": ["甲"]}, token)
    check("提问回送 200", r.status == 200)
    r = _post(base, "/api/grant", {"call_id": "c3", "allow": False}, token)
    check("授权回送 200", r.status == 200)

    # ── 运行时设置 / 停止 / 新会话（打桩落盘，不写真实 config.json）──
    print("2a. 停止、切换、思考开关与新会话")
    saved_save = config.save
    config.save = lambda _cfg: None

    def _post_body(path, body):
        req = urllib.request.Request(
            base + path + "?token=" + urllib.parse.quote(token),
            data=json.dumps(body).encode("utf-8"),
            headers={"Content-Type": "application/json"}, method="POST")
        try:
            rr = urllib.request.urlopen(req, timeout=5)
            return rr.status, json.loads(rr.read().decode("utf-8"))
        except urllib.error.HTTPError as e:
            return e.code, json.loads(e.read().decode("utf-8"))

    st, j = _post_body("/api/stop", {})
    check("停止接口 200", st == 200 and j.get("ok"), str((st, j)))

    # ── 后端离线合成兜底（模型在才真合成，缺引擎回 409）──
    print("2a2. 后端 TTS 合成")
    if tts.available() == "":
        req = urllib.request.Request(
            base + "/api/tts?token=" + urllib.parse.quote(token),
            data=json.dumps({"text": "离线合成兜底测试。", "rate": "normal"}).encode("utf-8"),
            headers={"Content-Type": "application/json"}, method="POST")
        rr = urllib.request.urlopen(req, timeout=30)
        j = json.loads(rr.read().decode("utf-8"))
        check("后端合成 200 回音频 token", rr.status == 200 and j.get("ok") and j.get("file"), str(j))
        if j.get("file"):
            r = _get(base, "/file/" + j["file"], token)
            check("合成音频可下载且非空",
                  r.status == 200 and int(r.headers.get("Content-Length", 0)) > 0,
                  r.headers.get("Content-Type"))
    else:
        st, j = _post_body("/api/tts", {"text": "测试"})
        check("缺引擎 tts 回 409", st == 409, str((st, j)))

    st, j = _post_body("/api/switch-provider", {"name": "no-such"})
    check("非法服务商被拒 400", st == 400, str((st, j)))

    st, j = _post_body("/api/switch-provider", {"name": "deepseek"})
    check("切到 deepseek 200", st == 200 and j.get("ok") and j["settings"]["provider"] == "deepseek",
          str((st, j)))

    st, j = _post_body("/api/switch-model", {"model": "no-model"})
    check("非法模型被拒 400", st == 400, str((st, j)))

    ds_models = cfg["providers"]["deepseek"]["models"]
    st, j = _post_body("/api/switch-model", {"model": ds_models[0]})
    check("切模型 200 且回写", st == 200 and j.get("ok") and j["settings"]["model"] == ds_models[0],
          str((st, j)))

    # 思考档位（S9-7）：胶囊传的是一档，按服务商记在 ui.think 里
    st, j = _post_body("/api/thinking", {"value": "off"})
    check("思考关 200", st == 200 and think.tier_of(cfg) == "off", str((st, j)))
    st, j = _post_body("/api/thinking", {"value": "auto"})
    check("思考自动回写 auto", st == 200 and think.tier_of(cfg) == "auto", str((st, j)))
    st, j = _post_body("/api/thinking", {"value": "on"})
    check("思考开 200", st == 200 and think.tier_of(cfg) == "on", str((st, j)))
    st, j = _post_body("/api/thinking", {"value": "high"})
    check("思考高档不被抹成「开」", st == 200 and think.tier_of(cfg) == "high", str((st, j)))
    st, j = _post_body("/api/thinking", {"value": "乱写的"})
    check("认不出的档落自动", st == 200 and think.tier_of(cfg) == "auto", str((st, j)))

    # ── 会话落盘与多会话（共享 data/sessions 临时库）──────────
    print("2c. 会话持久化 / 多会话切换与删除")
    remote._agent.add_user("会话A的问题", None)
    remote._agent.session.add_assistant("会话A的答复")
    remote._save_session()
    sidA = remote._agent.session.id

    remote.new_session()
    remote._agent.add_user("会话B的问题", None)
    remote._agent.session.add_assistant("会话B的答复")
    remote._save_session()
    sidB = remote._agent.session.id

    metas = remote.list_sessions()
    check("落盘两条会话", len(metas) >= 2, str([m["title"] for m in metas]))

    remote.load_session(sidA)
    histA = remote.history()
    check("切回 A 历史含其问答",
          any("会话A" in m.get("content", "") for m in histA), str(histA))

    remote.delete_session(sidA)
    check("删除后列表不再有 A", not any(m["id"] == sidA for m in remote.list_sessions()))
    remote.load_session(sidB)

    # ── 设置草稿保存：一次性校验应用，留空 Key 不覆盖 ──────────
    print("2d. 设置草稿保存与校验")
    cur = remote.current()
    good = {
        "provider": cur["provider"],
        "model": cur["model"],
        "base_url": cur["base_url"] or "http://127.0.0.1:8080/v1",
        "api_key": "",                       # 留空保持不变
        "temperature": 0.7,
        "request_timeout": 300,
        "thinking": "on",
    }
    st, j = _post_body("/api/settings/save", good)
    p = cfg["providers"][cur["provider"]]
    check("草稿保存 200 且回填", st == 200 and j.get("ok") and j["settings"]["thinking"] is True,
          str((st, j)))
    check("温度/超时写进草稿", p.get("temperature") == 0.7 and p.get("request_timeout") == 300,
          str((p.get("temperature"), p.get("request_timeout"))))

    st, j = _post_body("/api/settings/save", {**good, "provider": "no-such"})
    check("非法服务商被拒 400", st == 400, str((st, j)))
    st, j = _post_body("/api/settings/save", {**good, "base_url": ""})
    check("空接口地址被拒 400", st == 400, str((st, j)))
    st, j = _post_body("/api/settings/save", {**good, "model": ""})
    check("空模型被拒 400", st == 400, str((st, j)))

    # 造一条会话消息再开新对话，确认被清空
    remote._agent.add_user("临时一条", None)
    st, j = _post_body("/api/new-session", {})
    check("新对话 200 且清空历史", st == 200 and j.get("ok") and remote.history() == [],
          str((st, j, remote.history())))

    config.save = saved_save

    # 附件上传 / 产物回传 / 路径脱敏
    print("2b. 附件上传与产物回传")
    png = base64.b64decode(
        "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk"
        "+M9QDwADhgGAWjR9awAAAABJRU5ErkJggg==")
    b64 = base64.b64encode(png).decode()

    r = _post(base, "/api/attach", {"files": [{"name": "t.png", "data": b64}]}, token)
    j = json.loads(r.read().decode())
    check("上传返回附件 id", j.get("ok") and len(j.get("images") or []) == 1, str(j))
    att_id = (j.get("images") or [""])[0]
    check("附件落盘在临时库", bool(attach.path_of(att_id)))

    r = _post(base, "/api/attach", {"files": [{"name": "x.exe", "data": b64}]}, token)
    j = json.loads(r.read().decode())
    check("非图片后缀被拒", j.get("images") == [], str(j))

    art = work / "out.png"
    art.write_bytes(png)
    tok = ps._register_file(art)
    check("放行根内产物注册成功", bool(tok), str(art))
    if tok:
        r = _get(base, f"/file/{tok}", token)
        check("产物文件回传 200 且字节一致",
              r.status == 200 and r.read() == png, str(r.status))
        check("同一文件复用同一个 token（历史回填不刷死链）",
              ps._register_file(art) == tok)
        check("下发带 Accept-Ranges", r.headers.get("Accept-Ranges") == "bytes",
              r.headers.get("Accept-Ranges"))

        # ── Range：手机播视频要能拖进度条 ──────────────────
        r = _get(base, f"/file/{tok}", token)
        rr = urllib.request.Request(base + f"/file/{tok}?token=" + token,
                                    headers={"Range": "bytes=0-9"})
        with urllib.request.urlopen(rr, timeout=5) as resp:
            part = resp.read()
            check("Range 0-9 回 206", resp.status == 206, str(resp.status))
            check("Range 只回请求的那几字节", part == png[:10] and len(part) == 10,
                  f"{len(part)} 字节")
            check("Range 带 Content-Range",
                  resp.headers.get("Content-Range") == f"bytes 0-9/{len(png)}",
                  resp.headers.get("Content-Range"))
        rr = urllib.request.Request(base + f"/file/{tok}?token=" + token,
                                    headers={"Range": "bytes=5-"})
        with urllib.request.urlopen(rr, timeout=5) as resp:
            part = resp.read()
            check("Range 5- 回剩余全部", resp.status == 206 and part == png[5:],
                  f"{len(part)}")
        rr = urllib.request.Request(base + f"/file/{tok}?token=" + token,
                                    headers={"Range": "bytes=-8"})
        with urllib.request.urlopen(rr, timeout=5) as resp:
            check("Range -8 回最后 8 字节", resp.read() == png[-8:], str(resp.status))
        rr = urllib.request.Request(base + f"/file/{tok}?token=" + token,
                                    headers={"Range": f"bytes={len(png) + 10}-"})
        try:
            urllib.request.urlopen(rr, timeout=5)
            check("越界 Range 回 416", False)
        except urllib.error.HTTPError as e:
            check("越界 Range 回 416", e.code == 416, str(e.code))
            check("416 带真长度", e.headers.get("Content-Range") == f"bytes */{len(png)}",
                  e.headers.get("Content-Range"))

    # ── 入场券换会话票：token 不再留在地址栏 ──────────────
    print("3. 入场券 → cookie 换票")
    class _NoRedirect(urllib.request.HTTPRedirectHandler):
        def redirect_request(self, *a, **k):
            return None

    opener = urllib.request.build_opener(_NoRedirect)
    try:
        opener.open(base + "/?token=" + urllib.parse.quote(token), timeout=5)
        check("带票进首页会先跳转", False)
    except urllib.error.HTTPError as e:
        check("带票进首页会先跳转", e.code == 302, str(e.code))
        check("跳到不带参数的 /v2", e.headers.get("Location") == "/v2",
              e.headers.get("Location"))
        ck = e.headers.get("Set-Cookie", "")
        check("发了会话 cookie", ck.startswith("halm="), ck[:24])
        check("cookie 是 HttpOnly", "HttpOnly" in ck, ck[:60])
        check("cookie 是 SameSite=Strict", "SameSite=Strict" in ck, ck[:60])
        sid = ck.split(";")[0].split("=", 1)[1]

    # 只带 cookie（地址栏干净）→ 首页 200，不再跳
    req = urllib.request.Request(base + "/", headers={"Cookie": f"halm={sid}"})
    with urllib.request.urlopen(req, timeout=5) as resp:
        html2 = resp.read().decode("utf-8")
        check("只带 cookie 直接出首页（/ 也落到 v2）",
              resp.status == 200 and "<title>Agent</title>" in html2, str(resp.status))
    req = urllib.request.Request(base + "/api/state", headers={"Cookie": f"halm={sid}"})
    with urllib.request.urlopen(req, timeout=5) as resp:
        st2 = json.loads(resp.read().decode("utf-8"))
        check("cookie 也能过接口鉴权", "busy" in st2, str(resp.status))
    req = urllib.request.Request(base + "/", headers={"Cookie": "halm=forged"})
    try:
        urllib.request.urlopen(req, timeout=5)
        check("伪造的 cookie 不认", False)
    except urllib.error.HTTPError as e:
        check("伪造的 cookie 不认 401", e.code == 401, str(e.code))

    sys_target = r"C:\Windows\win.ini"
    check("系统目录文件不注册", ps._register_file(sys_target) is None)

    ev = {"type": "artifact", "path": str(art), "name": "out.png",
          "kind": "image", "size": len(png)}
    rw = ps._rewrite(ev)
    check("artifact 换成 file token 且不下发绝对路径",
          bool(rw) and "file" in rw and "path" not in rw, str(rw))

    # 计划事件（普通轮 plan / 自治 task_plan）：非 artifact/image，原样透传、步骤结构不动
    plan_ev = {"type": "plan", "steps": [{"text": "第一步", "state": "doing"}],
               "progress": "0/1", "note": "先看目录"}
    rw = ps._rewrite(plan_ev)
    check("plan 事件原样透传、步骤保留",
          bool(rw) and rw["steps"] == plan_ev["steps"] and rw.get("note") == "先看目录", str(rw))
    task_plan_ev = {"type": "task_plan", "tid": "x",
                    "steps": [{"text": "第一步", "state": "todo"}], "acceptance": []}
    rw = ps._rewrite(task_plan_ev)
    check("task_plan 事件原样透传、步骤保留",
          bool(rw) and rw["steps"] == task_plan_ev["steps"], str(rw))

    # 自治任务四类事件：阶段/验收/护栏原样透传；终态产物换成 file token，不下发绝对路径
    for ev, name in (({"type": "task_phase", "tid": "a1", "state": "running",
                       "round": 2, "rework": 1, "note": "第 2 轮开跑"}, "task_phase"),
                     ({"type": "acceptance", "ok": False, "bad": ["缺 out.png"],
                       "evidence": [{"index": 0, "kind": "file", "ok": False,
                                     "bad": "缺 out.png"}]}, "acceptance"),
                     ({"type": "guard", "kind": "timeout", "remaining": 0,
                       "note": "已跑 600s 超上限"}, "guard")):
        rw = ps._rewrite(ev)
        check(f"{name} 事件原样透传", rw == ev, str(rw))
    done_ev = {"type": "task_done", "tid": "a1", "state": "done", "summary": "跑完了",
               "artifacts": [{"path": str(art), "name": "out.png",
                              "kind": "image", "size": len(png)}]}
    rw = ps._rewrite(done_ev)
    check("task_done 产物换成 file token",
          bool(rw) and rw["artifacts"] and isinstance(rw["artifacts"][0].get("file"), str)
          and rw["artifacts"][0]["file"] and rw["artifacts"][0].get("name") == "out.png",
          str(rw))
    check("task_done 不下发绝对路径",
          bool(rw) and str(art) not in json.dumps(rw, ensure_ascii=False), str(rw))

    # 历史回填：历史消息里的附件图 id / 产物路径同样换成 file token，不下发绝对路径
    hist_msgs = [
        {"role": "user", "content": "看这张", "images": [att_id]},
        {"role": "assistant", "content": "见图", "images": [att_id],
         "ui": {"arts": [{"path": str(art), "name": "out.png",
                           "kind": "image", "size": len(png)}]}},
        {"role": "assistant", "content": "孤儿图", "images": ["deadbeef00000000"]},
    ]
    wh = ps._wrap_history(hist_msgs)
    check("历史 user 附件 id 换成 token",
          len(wh[0].get("images") or []) == 1 and wh[0]["images"][0] != att_id, str(wh[0]))
    check("历史 assistant 回传图 id 换成 token",
          len(wh[1].get("images") or []) == 1 and wh[1]["images"][0] != att_id, str(wh[1]))
    ha = wh[1]["ui"]["arts"][0]
    check("历史产物路径换成 file token 且去掉绝对路径",
          bool(ha.get("file")) and "path" not in ha, str(ha))
    check("历史产物保留名称/类型",
          ha.get("name") == "out.png" and ha.get("kind") == "image", str(ha))
    check("打不开的孤儿附件被剥掉、不留 images",
          "images" not in wh[2] and "ui" not in wh[2], str(wh[2]))

    # 回传图（附件库）：IMAGE 事件换 token，文件可回传
    img_ev = {"type": "image", "images": [att_id]}
    rw = ps._rewrite(img_ev)
    check("image 事件附件 id 换成 token",
          bool(rw) and len(rw.get("images") or []) == 1
          and rw["images"][0] != att_id, str(rw))
    if rw:
        r = _get(base, f"/file/{rw['images'][0]}", token)
        check("回传图文件回传 200 且字节一致",
              r.status == 200 and r.read() == png, str(r.status))
    check("不认的附件 id 被拒", ps._register_att("ffffffffffffffff") is None)

    # ── 自治任务：入口路由与产物脱敏（打桩，不真跑模型）──
    print("2e. 自治任务入口")
    r = _get(base, "/api/auto", token)
    snap = json.loads(r.read().decode("utf-8"))
    check("自治快照有 current/active/recent",
          "current" in snap and "active" in snap and "recent" in snap, str(snap))
    check("当前无任务时 current 为空", snap["current"] is None, str(snap["current"]))

    st, j = _post_body("/api/auto/start", {"goal": "  "})
    check("空目标被拒 400", st == 400, str((st, j)))

    calls = {}

    def _fake_start(goal):
        calls["start"] = goal
        return {"id": "a20260101-000000-abcd", "title": "打桩任务", "goal": goal,
                "state": "planning", "round": 0, "rework": 0, "acceptance": [],
                "accepted": False, "summary": "", "artifacts": [], "updated": 0}

    def _fake_resume(tid):
        calls["resume"] = tid
        if tid != "a20260101-000000-abcd":
            raise ValueError("找不到这条任务账（可能已经被删了）")
        return {"id": tid, "title": "打桩任务", "goal": "g", "state": "running",
                "round": 2, "rework": 0, "acceptance": [], "accepted": True,
                "summary": "", "artifacts": [], "updated": 0}

    def _fake_confirm(acc):
        calls["confirm"] = acc
        raise RuntimeError("这条任务现在不在等验收标准")

    real_start, real_resume, real_confirm = (remote.auto_start, remote.auto_resume,
                                             remote.auto_confirm)
    remote.auto_start, remote.auto_resume, remote.auto_confirm = (
        _fake_start, _fake_resume, _fake_confirm)
    try:
        st, j = _post_body("/api/auto/start", {"goal": "把 out.png 生出来"})
        check("开任务 200 且目标递到位",
              st == 200 and j.get("ok") and calls.get("start") == "把 out.png 生出来",
              str((st, j)))

        st, j = _post_body("/api/auto/resume", {"tid": "a20260101-000000-abcd"})
        check("续跑 200 且带 tid",
              st == 200 and j.get("ok") and calls.get("resume") == "a20260101-000000-abcd",
              str((st, j)))

        st, j = _post_body("/api/auto/resume", {"tid": "a20200101-000000-zzzz"})
        check("续跑不存在的账 400 带原因",
              st == 400 and "找不到" in str(j.get("error")), str((st, j)))

        st, j = _post_body("/api/auto/confirm", {"acceptance": []})
        check("确认不在等待态回 409", st == 409, str((st, j)))
    finally:
        remote.auto_start, remote.auto_resume, remote.auto_confirm = (
            real_start, real_resume, real_confirm)

    st, j = _post_body("/api/auto/stop", {})
    check("停止（无任务）幂等 200", st == 200 and j.get("ok"), str((st, j)))

    # 空判据不许确认：否则一定会回炉到触顶（真机上就是这么暴露的）
    class _FakeRt:
        task = {"id": "a1", "state": "awaiting", "acceptance": []}

        def confirm_acceptance(self, acc):     # 不该被调到
            raise AssertionError("空判据不该进 confirm_acceptance")

        def stop(self):
            pass

    remote._rt = _FakeRt()
    try:
        try:
            remote.auto_confirm([])
            check("空判据被拒", False)
        except ValueError as e:
            check("空判据被拒", "至少" in str(e), str(e))
    finally:
        remote._rt = None

    view = ps._wrap_auto({"id": "x", "title": "t", "state": "done",
                          "artifacts": [{"path": str(art), "name": "out.png",
                                         "kind": "image", "size": len(png)}]})
    check("自治视图产物换 file token",
          bool(view["artifacts"]) and bool(view["artifacts"][0].get("file"))
          and "path" not in view["artifacts"][0], str(view))
    check("自治视图不下发绝对路径",
          str(art) not in json.dumps(view, ensure_ascii=False), str(view))

    # SSE：订阅后事件回流
    print("3. SSE 事件回流")
    es = _get(base, "/events", token)
    remote._on_event({"type": "note", "text": "回流测试"})
    line = es.readline().decode("utf-8").strip()
    check("SSE 收到 data 行", line.startswith("data: "), line[:60])
    es.close()

    # ── 任务详情：列表只给 meta，点进去才拿得到产物 ─────────
    print("4. 任务详情接口")
    from core.autonomous import task as auto_task
    auto_task._OVERRIDE_DIR = work / "auto"
    (work / "auto").mkdir(parents=True, exist_ok=True)
    art_file = work / "note.txt"
    art_file.write_text("手机端详情测试", encoding="utf-8")
    t = auto_task.new("写个 note.txt")
    auto_task.patch(t, artifacts=[{"path": str(art_file), "name": "note.txt", "tool": "write"}])
    auto_task.save(t)          # patch 只改内存，落盘要显式 save

    jar = http.cookiejar.CookieJar()
    opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(jar))
    opener.open(base + "/?token=" + urllib.parse.quote(token), timeout=5)

    d = json.loads(opener.open(base + "/api/auto/task?id=" + t["id"], timeout=5).read())
    check("详情带 id 与目标", d.get("id") == t["id"] and bool(d.get("goal")), str(d.get("goal"))[:40])
    arts = d.get("artifacts") or []
    check("详情带产物", len(arts) == 1, str(arts[:1]))
    check("产物路径换成 file token", bool(arts) and bool(arts[0].get("file")) and "path" not in arts[0],
          str(arts[:1]))
    check("不下发 evidence（命令原文 + 本机路径）", "evidence" not in d, str(sorted(d.keys())))
    check("响应正文不含绝对路径", str(art_file) not in json.dumps(d, ensure_ascii=False))
    check("产物 token 能取到文件",
          opener.open(base + "/file/" + arts[0]["file"], timeout=5).status == 200)

    for bad in ("../evil", "", "nope"):
        try:
            opener.open(base + "/api/auto/task?id=" + urllib.parse.quote(bad), timeout=5)
            check(f"坏 id 被拒：{bad or '(空)'}", False)
        except urllib.error.HTTPError as e:
            check(f"坏 id 被拒：{bad or '(空)'}", e.code == 404, str(e.code))
    auto_task._OVERRIDE_DIR = None

    ps.stop()

    ok = all(checks)
    print(f"\n手机接入测试 {sum(checks)}/{len(checks)}:", "通过" if ok else "失败")
    shutil.rmtree(work, ignore_errors=True)
    shutil.rmtree(bak, ignore_errors=True)
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
