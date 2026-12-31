"""会话票落盘测试（待修 #23）：服务重启后旧 cookie 仍然能用。

为什么值得单开一支：开发期每改一次手机端代码就要重启一次服务，票只在内存的话
**每次都得重扫一次码**。这条改动动的是鉴权面，所以两侧都要锁死——

1. 票表落盘后，重启（新进程 / 新 `SessionAuth`）旧票仍然有效；
2. 反向：吊销、过期、纯内存模式（不传 store）该失效的仍然失效，
   不能因为「想让人少扫码」把会话票变成永久通行证。
"""
import http.cookiejar
import json
import shutil
import sys
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from core import tools  # noqa: E402
from core.infra import config  # noqa: E402
from core.phone import PhoneServer  # noqa: E402
from core.phone.tokens import SessionAuth, digest  # noqa: E402

checks = []
PORT = 8798


def check(name, ok, detail=""):
    checks.append(bool(ok))
    print(("  OK  " if ok else "  FAIL") + f" {name}" + (f" — {detail}" if detail else ""))


def _jar_opener():
    return urllib.request.build_opener(
        urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()))


def _exchange(opener, base, token):
    """像手机那样换票：带票进首页 → 302 → cookie 落进罐子。"""
    return opener.open(base + "/?token=" + urllib.parse.quote(token), timeout=5)


def main():
    work = Path(tempfile.mkdtemp(prefix="halm-ticket-"))
    store = work / "phone" / "tickets.json"

    # ── 1. 纯单元：落盘 / 读回 / 吊销 / 过期 ─────────────────
    print("1. SessionAuth 落盘语义")
    a = SessionAuth(store=store)
    sid = a.issue()
    check("发票即落盘", store.exists(), str(store))
    raw = store.read_text(encoding="utf-8")
    check("文件里只有哈希，没有明文票", sid not in raw and digest(sid) in raw)
    check("读得回：重启后旧票仍有效", SessionAuth(store=store).check(sid))

    b = SessionAuth(store=store)
    b.revoke(sid)
    check("吊销后当场失效", b.check(sid) is False)
    check("吊销也落盘：再重启仍失效", SessionAuth(store=store).check(sid) is False)

    short = SessionAuth(store=work / "phone" / "short.json", ttl=0.01)
    s2 = short.issue()
    time.sleep(0.05)
    check("过期票当场不通过", short.check(s2) is False)
    check("过期票读回时被丢掉", SessionAuth(store=work / "phone" / "short.json",
                                        ttl=0.01).check(s2) is False)

    check("文件不存在也能构造", len(SessionAuth(store=work / "phone" / "none.json")) == 0)
    (work / "phone" / "broken.json").write_text("{不是 json", encoding="utf-8")
    broken = SessionAuth(store=work / "phone" / "broken.json")
    check("坏文件读回不炸、票表为空", len(broken) == 0)
    sid3 = broken.issue()
    check("坏文件之后还能正常发票", broken.check(sid3))

    mem = SessionAuth()
    sid4 = mem.issue()
    check("纯内存模式（不传 store）不落盘",
          sid4 not in store.read_text(encoding="utf-8"))
    check("纯内存模式重启即失效（默认行为没变）", SessionAuth().check(sid4) is False)

    # ── 2. 端到端：真服务重启后旧 cookie 仍然能用 ─────────────
    print("2. 重启后旧 cookie 仍然能用")
    cfg = config.load()
    config.DATA_DIR = work
    cfg["work_dir"] = str(work)
    cfg["access"] = "full"
    cfg["phone"] = {"enabled": True, "host": "127.0.0.1", "port": PORT,
                    "token": "ticket-test"}
    tools.configure(cfg)
    tools.load_all()
    store.unlink(missing_ok=True)          # 从干净票表开始

    base = f"http://127.0.0.1:{PORT}"
    first = PhoneServer(cfg)
    first.start()
    jar = _jar_opener()
    _exchange(jar, base, first.token)
    check("换票后能拿到 /api/state",
          jar.open(base + "/api/state", timeout=5).status == 200)
    check("重启前票文件已落盘", store.exists(), str(store))
    first.stop()

    second = PhoneServer(cfg)
    second.start()
    try:
        check("重启后用旧 cookie 仍 200",
              jar.open(base + "/api/state", timeout=5).status == 200)
    except urllib.error.HTTPError as e:
        check("重启后用旧 cookie 仍 200", False, str(e.code))

    fresh = _jar_opener()
    try:
        fresh.open(base + "/api/state", timeout=5)
        check("没票的新客户端仍 401", False)
    except urllib.error.HTTPError as e:
        check("没票的新客户端仍 401", e.code == 401, str(e.code))

    # 换了入场券 token 也不该让旧票活着乱用：旧票是独立凭据，这里只确认
    # 「重启」不失效，而「吊销」失效——上面第 1 段已经锁过。
    second.stop()

    ok = all(checks)
    print(f"\n会话票落盘测试 {sum(checks)}/{len(checks)}:", "通过" if ok else "失败")
    shutil.rmtree(work, ignore_errors=True)
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
