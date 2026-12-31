"""手机端「探测线上模型」：探得回来、探失败说得清、探测结果随保存入库。

不碰真模型：起一个假 /models 服务，回两条模型名；另配一个死端口和一个空地址，
验三件事——问得到、问不到时报错而不是悄悄吞、探测本身不落盘（要等「保存」）。
"""
import json
import shutil
import sys
import threading
import urllib.error
import urllib.parse
import http.cookiejar
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from core import attach, tools
from core.infra import config
from core.phone import PhoneServer, RemoteAgent                  # noqa: E402

checks = []
PHONE_PORT = 8796
MOCK_PORT = 8795


def check(name, ok, detail=""):
    checks.append(bool(ok))
    print(("  OK  " if ok else "  FAIL") + f" {name}" + (f" — {detail}" if detail else ""))


def _get(base, path, token=""):
    url = base + path
    if token:
        url += ("&" if "?" in path else "?") + "token=" + urllib.parse.quote(token)
    return urllib.request.urlopen(url, timeout=8)


def _open_page(base, token):
    """像手机浏览器那样走一遍：带票进首页 → 跟着 302 → cookie 落进罐子。

    S7b-4 之后 `/?token=` 只是**入场券**：直接 urlopen 会跟到不带票的 `/` 然后 401。
    """
    jar = http.cookiejar.CookieJar()
    opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(jar))
    return opener.open(base + "/?token=" + urllib.parse.quote(token), timeout=8)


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


class _Models(BaseHTTPRequestHandler):
    """假的 OpenAI 兼容口：只在 /models 回两条。"""

    def do_GET(self):
        if not self.path.rstrip("/").endswith("/models"):
            self.send_response(404)
            self.end_headers()
            return
        body = json.dumps({"object": "list", "data": [{"id": "m-a"}, {"id": "m-b"}]},
                          ensure_ascii=False).encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):      # 别刷屏
        pass


def main():
    work = ROOT / "data" / "phone-probe-test"
    shutil.rmtree(work, ignore_errors=True)
    work.mkdir(parents=True)

    mock = ThreadingHTTPServer(("127.0.0.1", MOCK_PORT), _Models)
    threading.Thread(target=mock.serve_forever, daemon=True).start()

    cfg = config.load()
    config.DATA_DIR = work
    cfg["work_dir"] = str(work)
    cfg["access"] = "full"
    mock_base = f"http://127.0.0.1:{MOCK_PORT}/v1"
    cfg["providers"] = {
        "mock": {"label": "测试口", "base_url": mock_base, "api_key": "k",
                 "model": "m-a", "models": ["m-a", "手写旧项"],
                 "temperature": 0.6, "request_timeout": 600},
        "dead": {"label": "死口", "base_url": "http://127.0.0.1:9/v1", "api_key": "k",
                 "model": "x", "models": ["x"],
                 "temperature": 0.6, "request_timeout": 600},
        "empty": {"label": "空口", "base_url": "", "api_key": "", "model": "y",
                  "models": ["y"], "temperature": 0.6, "request_timeout": 600},
    }
    cfg["provider"] = "mock"
    cfg["phone"] = {"enabled": True, "host": "127.0.0.1", "port": PHONE_PORT,
                    "token": "probe-token"}
    attach.DIR = work / "attachments"
    tools.configure(cfg)
    tools.load_all()
    config.save = lambda _cfg: None

    remote = RemoteAgent(cfg)

    # ── 1. 探测本身 ────────────────────────────────────────
    print("1. 探测：问得到 / 问不到 / 不落盘")
    try:
        remote.probe_models(provider="empty")
        check("空地址被拒", False)
    except ValueError as e:
        check("空地址被拒且说清填地址", "接口地址" in str(e), str(e))

    try:
        remote.probe_models(provider="dead")
        check("死端口报错而不是回空清单", False)
    except RuntimeError as e:
        check("死端口报错而不是回空清单", "问不到" in str(e), str(e))

    got = remote.probe_models(provider="mock")
    check("问到两条", got.get("names") == ["m-a", "m-b"], str(got.get("names")))
    check("探测带服务商名", got.get("provider") == "mock", str(got.get("provider")))
    check("合并后手写项不丢、顺序保序",
          got.get("merged") == ["m-a", "手写旧项", "m-b"], str(got.get("merged")))
    check("只报真正的新面孔", got.get("added") == ["m-b"], str(got.get("added")))
    check("探测不落盘（等保存）",
          cfg["providers"]["mock"]["models"] == ["m-a", "手写旧项"],
          str(cfg["providers"]["mock"]["models"]))

    got2 = remote.probe_models(provider="dead", base_url=mock_base, api_key="k")
    check("按传进来的地址探，不看旧配置", got2.get("names") == ["m-a", "m-b"],
          str(got2.get("names")))

    # ── 2. HTTP 层 ─────────────────────────────────────────
    print("2. HTTP：/api/models/probe")
    ps = PhoneServer(cfg)
    ps.remote = remote
    ps.start()
    base = f"http://127.0.0.1:{PHONE_PORT}"
    token = ps.token
    try:
        st, j = _post(base, "/api/models/probe", {"provider": "mock"}, token)
        check("探测 200", st == 200 and j.get("ok"), str((st, j)))
        check("应答带清单", j.get("names") == ["m-a", "m-b"], str(j.get("names")))
        check("应答带合并结果", j.get("merged") == ["m-a", "手写旧项", "m-b"],
              str(j.get("merged")))

        st, j = _post(base, "/api/models/probe", {"provider": "empty"}, token)
        check("空地址回 400", st == 400 and not j.get("ok"), str((st, j)))

        st, j = _post(base, "/api/models/probe", {"provider": "dead"}, token)
        check("问不到回 409 且带原因",
              st == 409 and "问不到" in str(j.get("error")), str((st, j)))

        # ── 3. 探测结果随「保存」入库 ─────────────────────────
        print("3. 保存：探测清单入库 / 不带清单时沿用原样")
        st, probe = _post(base, "/api/models/probe", {"provider": "mock"}, token)
        st, j = _post(base, "/api/settings/save", {
            "provider": "mock", "model": "m-b", "base_url": mock_base,
            "api_key": "k", "models": probe.get("merged"),
        }, token)
        check("带清单保存 200", st == 200 and j.get("ok"), str((st, j)))
        check("探测到的一并入清单",
              cfg["providers"]["mock"]["models"] == ["m-a", "手写旧项", "m-b"],
              str(cfg["providers"]["mock"]["models"]))

        st, j = _post(base, "/api/settings/save", {
            "provider": "mock", "model": "新模型", "base_url": mock_base,
            "api_key": "k", "models": [],
        }, token)
        check("不带清单保存 200", st == 200 and j.get("ok"), str((st, j)))
        now = cfg["providers"]["mock"]["models"]
        check("不带清单时沿用原清单并把新模型排头",
              now[0] == "新模型" and "m-a" in now and "手写旧项" in now, str(now))

        # ── 4. 页面钩子 ──────────────────────────────────────
        print("4. 页面：视口钉死；探测是已知缺口")
        # 首页走真实入口：票换 cookie 再 302 到 /v2（S9-8c 起 `/` 也落到同一张页）
        idx = _open_page(base, token).read().decode("utf-8")
        # v2 是「骨架 + js」，行为在外链脚本里，这里直接读盘取（比再打一次接口省事）
        appjs = (ROOT / "core" / "phone" / "static" / "v2" / "js"
                 / "app.js").read_text(encoding="utf-8")
        page = idx + appjs
        for mark in ("interactive-widget=resizes-content", "--vvh", "fixViewport",
                     "visualViewport"):
            check(f"页面含视口钩子 {mark}", mark in page, mark)
        # #25 已修：模型胶囊的弹层底部多一颗「探一下」，走 probe 换清单、不落盘。
        check("v2 接上了探测（#25 已修）", '"/api/models/probe"' in appjs)
        check("探测在模型弹层里，不是单独一页", "openModelSheet" in appjs
              and "探一下服务端" in appjs)
        check("探回来的清单只换本地（不写配置）",
              "probed = { names" in appjs and "/api/switch-model" in appjs
              and "config.save" not in appjs)
        check("换了家就作废上次那份清单", "probed = null" in appjs)
        check("探失败不吞：抛出来走 toast",
              '问不到清单' in appjs and "openModelSheet()" in appjs)
    finally:
        ps.stop()
        mock.shutdown()
        shutil.rmtree(work, ignore_errors=True)

    ok = all(checks)
    print(f"\n{'全绿' if ok else '有红'}：{sum(checks)}/{len(checks)}")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
