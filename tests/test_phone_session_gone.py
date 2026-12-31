"""「这条会话不在了」不能被当成连接断了。

之前 store.load 会把 FileNotFoundError 直接抛出去，HTTP 层只捕 ValueError/RuntimeError，
结果是服务端直接断开连接、手机只显「重连中…」，用户既不知道是哪条会话的锅，也不知道下一步干嘛。
这里钉住三件事：读不到说人话、坏文件说人话、手机端接口回 400 而不是断连。
"""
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

from core import attach, tools
from core.infra import config, store
from core.phone import PhoneServer, RemoteAgent  # noqa: E402

checks = []
PORT = 8794


def check(name, ok, detail=""):
    checks.append(bool(ok))
    print(("  OK  " if ok else "  FAIL") + f" {name}" + (f" — {detail}" if detail else ""))


def _post(base, path, body, token):
    req = urllib.request.Request(
        base + path + "?token=" + urllib.parse.quote(token),
        data=json.dumps(body).encode("utf-8"),
        headers={"Content-Type": "application/json"}, method="POST")
    try:
        r = urllib.request.urlopen(req, timeout=8)
        return r.status, json.loads(r.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read().decode("utf-8"))


def main():
    work = ROOT / "data" / "phone-gone-test"
    shutil.rmtree(work, ignore_errors=True)
    (work / "sessions").mkdir(parents=True)

    cfg = config.load()
    config.DATA_DIR = work              # 会话库跟着指到临时库，别碰真实 data/sessions
    cfg["work_dir"] = str(work)
    cfg["access"] = "full"
    cfg["phone"] = {"enabled": True, "host": "127.0.0.1", "port": PORT,
                    "token": "gone-token"}
    attach.DIR = work / "attachments"
    tools.configure(cfg)
    tools.load_all()
    config.save = lambda _cfg: None

    # ── 1. 读不到就说人话 ───────────────────────────────────
    print("1. store.load：没有这条 / 文件坏了，都给 ValueError")
    try:
        store.load("20200101-000000-dead")
        check("不存在的会话不是抛 OSError", False)
    except ValueError as e:
        check("不存在的会话给 ValueError", "找不到这条会话" in str(e), str(e))
    except OSError as e:                       # 这就是修之前的毛病
        check("不存在的会话给 ValueError", False, f"还在抛 OSError：{e}")

    broken = work / "sessions" / "20200101-000001-bad1.json"
    broken.write_text("{ 这不是 json", encoding="utf-8")
    try:
        store.load("20200101-000001-bad1")
        check("坏文件有专门说辞", False)
    except ValueError as e:
        check("坏文件有专门说辞", "坏了" in str(e), str(e))

    # ── 2. 手机端接口：400 + 原因，而不是断连 ─────────────────
    print("2. /api/session/load：回 400 与一句原因")
    remote = RemoteAgent(cfg)
    ps = PhoneServer(cfg)
    ps.remote = remote
    ps.start()
    base = f"http://127.0.0.1:{PORT}"
    token = ps.token
    try:
        st, j = _post(base, "/api/session/load", {"sid": "20200101-000000-dead"}, token)
        check("不存在 → 400 而不是断连", st == 400, str(st))
        check("原因说清是「找不到」", "找不到这条会话" in str(j.get("error")), str(j))
        check("应答是正常 JSON（连接没被掐）", isinstance(j, dict) and "ok" in j, str(j))

        st, j = _post(base, "/api/session/load", {"sid": "有些/非法字符"}, token)
        check("非法编号回 400", st == 400 and "编号" in str(j.get("error")), str((st, j)))

        # ── 3. 页面：失败后按磁盘重画列表 ──────────────────────
        print("3. 页面：失败口令改成 toast + 重拉清单（v2 口径）")
        # 换票之后地址落在不带参数的 `/`：必须带 cookie 罐子跟一遍 302，
        # 否则跟到 `/` 时手里没票，直接 401（S7b-4 之后这是唯一正常入口）。
        jar = http.cookiejar.CookieJar()
        opener = urllib.request.build_opener(
            urllib.request.HTTPCookieProcessor(jar))
        html = opener.open(
            base + "/?token=" + urllib.parse.quote(token), timeout=8
        ).read().decode("utf-8")
        # v2 的会话列表吃 /api/state 里的 sessions，省掉单独一趟 /api/sessions
        appjs = (ROOT / "core" / "phone" / "static" / "v2" / "js"
                 / "app.js").read_text(encoding="utf-8")
        check("首页有会话列表容器", 'id="sessList"' in html)
        check("切会话失败报人话", '"切不过去"' in appjs)
        check("报完人话重拉一遍清单", "toast((e && e.message) || \"切不过去\");"
              in appjs and "refreshState();" in appjs)
        # 老页那句「再拉一次清单」在 v2 里由 refreshState 承担：
        # 它一次把 sessions / personas / 引擎状态都收回来，不用单独打 /api/sessions
        check("v2 用 refreshState 代替老页 refreshSessions",
              "function refreshState" in appjs and "function refreshSessions" not in appjs)
    finally:
        ps.stop()
        shutil.rmtree(work, ignore_errors=True)

    ok = all(checks)
    print(f"\n{'全绿' if ok else '有红'}：{sum(checks)}/{len(checks)}")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
