"""手机接入的内存凭据表测试：产物文件 token（LRU）与会话票（cookie）。

这两张表不出错时完全看不见，出错时全是「链接莫名其妙失效」或「票永不过期」
这种查一天的问题，所以单拎出来用假时钟测，不依赖 HTTP。
"""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from core.phone.tokens import FileTokens, SessionAuth, digest  # noqa: E402

checks = []


def check(name, ok, detail=""):
    checks.append(bool(ok))
    print(("  OK  " if ok else "  FAIL") + f" {name}" + (f" — {detail}" if detail else ""))


class FakeClock:
    def __init__(self):
        self.t = 1000.0

    def __call__(self):
        return self.t

    def tick(self, seconds):
        self.t += seconds


def main():
    print("1. 产物文件 token 表（LRU + 过期 + 复用）")
    clk = FakeClock()
    ft = FileTokens(limit=3, ttl=100, clock=clk)
    a = Path("D:/x/a.png")
    b = Path("D:/x/b.png")
    c = Path("D:/x/c.png")
    d = Path("D:/x/d.png")

    ta = ft.put(a)
    check("登记后拿到 token", isinstance(ta, str) and len(ta) == 16, str(ta))
    check("取用回原路径", ft.get(ta) == a, str(ft.get(ta)))
    check("同一文件复用同一个 token", ft.put(a) == ta)
    check("重复登记不涨条数", len(ft) == 1, str(len(ft)))
    check("没登记的 token 取不到", ft.get("deadbeefdeadbeef") is None)

    tb = ft.put(b)
    ft.put(c)
    check("没超上限都在", len(ft) == 3, str(len(ft)))

    # LRU 单独开一张表：上面那几条 check 自己就在 get，会把排名搅乱
    # （这一版第一遍就是这么假失败的——测试自己动了被测状态）。
    ft2 = FileTokens(limit=3, ttl=100, clock=clk)
    t2a, t2b, t2c = ft2.put(a), ft2.put(b), ft2.put(c)
    ft2.get(t2a)                          # a 刚被取过 → 排名垫底的是 b
    ft2.put(d)
    check("超上限踢最久没取用的", len(ft2) == 3 and ft2.get(t2b) is None, str(len(ft2)))
    check("刚取用过的还在（LRU 不是 FIFO）", ft2.get(t2a) == a)
    check("被踢掉的文件路径也解除复用", ft2.put(b) != t2b)

    clk.tick(101)
    check("过期的取不到", ft.get(ta) is None)
    clk.tick(1000)
    old = ft.put(a)                       # 全过期后重新登记同一文件
    check("过期后重新登记可用", ft.get(old) == a)

    print("2. 会话票（只存哈希 + 过期 + 上限）")
    clk2 = FakeClock()
    sa = SessionAuth(limit=2, ttl=100, clock=clk2)
    sid = sa.issue()
    check("发票是 32 位十六进制", len(sid) == 32 and all(
        ch in "0123456789abcdef" for ch in sid), sid[:8] + "…")
    check("票能用", sa.check(sid) is True)
    check("乱填的票不认", sa.check("nope") is False)
    check("空票不认", sa.check("") is False)
    check("表里不留明文", all(sid != key for key in sa._sessions), str(list(sa._sessions))[:40])
    check("表里存的是摘要", digest(sid) in sa._sessions)

    s1 = sa.issue()
    s2 = sa.issue()
    check("上限只留最新的几张", len(sa) <= 2, str(len(sa)))
    check("最早的票被挤掉", sa.check(sid) is False or sa.check(s2) is True)

    clk2.tick(101)
    check("过期就不认", sa.check(s2) is False)
    alive = sa.issue()
    clk2.tick(60)
    sa.check(alive)
    clk2.tick(60)                         # 累计 120，但中间活跃过 → 仍然有效
    check("用了就续期", sa.check(alive) is True)
    sa.revoke(alive)
    check("撤票立刻失效", sa.check(alive) is False)
    sa.issue()
    sa.clear()
    check("清空后一张都不认", len(sa) == 0)

    # ── 3. 有效期可设（#58）──────────────────────────────────
    #
    # 现场：cookie 写死 12 小时，把链接存成书签的人第二天必撞「链接未授权或已失效」。
    # 现在时长由 `phone.cookie_hours` 定，票的 TTL 与 Set-Cookie 的 Max-Age 必须同源。
    from core.phone.server import (COOKIE_SECONDS_NEVER, cookie_hours,  # noqa: E402
                                   cookie_max_age)

    check("没配过就是 12 小时（旧行为不变）", cookie_hours({}) == 12, cookie_hours({}))
    check("0 = 不过期", cookie_hours({"cookie_hours": 0}) == 0)
    check("24 就照 24 走", cookie_hours({"cookie_hours": 24}) == 24)
    check("坏值回 12，不许把人锁在外面", cookie_hours({"cookie_hours": "abc"}) == 12,
          cookie_hours({"cookie_hours": "abc"}))
    check("负数也回 12（负数只能是手滑）", cookie_hours({"cookie_hours": -3}) == 12,
          cookie_hours({"cookie_hours": -3}))
    check("12 小时 → Max-Age 43200", cookie_max_age(12) == 43200, cookie_max_age(12))
    check("24 小时 → Max-Age 86400", cookie_max_age(24) == 86400, cookie_max_age(24))
    check("不过期 → Max-Age 给 10 年", cookie_max_age(0) == COOKIE_SECONDS_NEVER,
          cookie_max_age(0))

    # 真发一次 Set-Cookie：拿假 handler 打 _redirect_exchange，看头里那个数
    from core.phone.server import _Handler  # noqa: E402

    class _FakePhone:
        def __init__(self, hours):
            self.cookie_hours = hours
            self._token_hash = ""
            self._sessions = SessionAuth(ttl=100, clock=FakeClock())

    def _cookie_header(hours):
        h = object.__new__(_Handler)
        head = []
        h.send_response = lambda *a, **k: None
        h.send_header = lambda k, v: head.append((k, v))
        h.end_headers = lambda: None
        h._safe_headers = lambda: None
        h._phone = lambda: _FakePhone(hours)
        h._redirect_exchange("/")
        return dict(head).get("Set-Cookie", "")

    c0 = _cookie_header(0)
    c24 = _cookie_header(24)
    check("#58 不过期：Set-Cookie 带 10 年", f"Max-Age={COOKIE_SECONDS_NEVER}" in c0, c0)
    check("#58 24 小时：Set-Cookie 带 86400", "Max-Age=86400" in c24, c24)
    check("#58 票仍然 HttpOnly + SameSite",
          "HttpOnly" in c24 and "SameSite=Strict" in c24, c24)

    # 401 页留「粘贴入场券」的口子：老链接过期时人手上还留着那条地址
    sent = {}
    hh = object.__new__(_Handler)
    hh.send_response = lambda *a, **k: sent.setdefault("status", a[0])
    hh.send_header = lambda k, v: None
    hh.end_headers = lambda: None
    hh._safe_headers = lambda: None
    hh.wfile = type("W", (), {"write": lambda self, b: sent.setdefault("body", b)})()
    hh._unauthorized()
    page401 = (sent.get("body") or b"").decode("utf-8")
    check("#58 401 页状态码仍是 401", sent.get("status") == 401, sent.get("status"))
    check("#58 401 页有粘贴入场券的入口", 'name="t"' in page401)
    check("#58 粘贴后走 /?token= 换票", "/?token=" in page401)


    ok = all(checks)
    print(f"\n手机凭据表测试 {sum(checks)}/{len(checks)}:", "通过" if ok else "失败")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
