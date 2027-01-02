"""手机链接有效期（#58）：时长由人定，票的 TTL 与 Set-Cookie 必须同源。

现场（2027-01-02）：手机点旧书签 → 「链接未授权或已失效」。token 没坏、服务没坏，
是 cookie 写死 `Max-Age=43200`（12 小时），过了就得回电脑重扫。人把链接存进书签
本来是最自然的用法，代码却替他定了一个「第二天失效」的期限。

修法：`config.phone.cookie_hours`（默认 12、`0`=不过期、坏值回 12），桌面弹窗给
下拉（12 小时 / 24 小时 / 7 天 / 30 天 / 不过期 / 自定义小时），改完**当场生效**
（配置 + 内存里的票 TTL + 后面发出去的 Max-Age 一起改），不必重启壳。

这个测试不起服务、不动真配置：配置读写用假的替身，服务对象只装计时器要的那几个字段。
"""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from core.phone.server import (  # noqa: E402
    COOKIE_HOURS_DEFAULT, COOKIE_SECONDS_NEVER, PhoneServer, cookie_hours, cookie_max_age,
)
from core.phone.tokens import SessionAuth  # noqa: E402

checks = []


def check(name, ok, detail=""):
    checks.append(bool(ok))
    print(("  OK  " if ok else "  FAIL") + f" {name}" + (f" — {detail}" if detail else ""))


# ---------- 1. 口径 ----------

check("默认 12 小时", cookie_hours({}) == COOKIE_HOURS_DEFAULT == 12)
check("0 是哨兵：不过期", cookie_hours({"cookie_hours": 0}) == 0)
check("7 天 = 168 小时照收", cookie_hours({"cookie_hours": 168}) == 168)
check("空串算坏值 → 12", cookie_hours({"cookie_hours": ""}) == 12)
check("None 算坏值 → 12", cookie_hours({"cookie_hours": None}) == 12)
check("配得过大按 10 年封顶", cookie_hours({"cookie_hours": 10 ** 9}) == 24 * 365 * 10,
      cookie_hours({"cookie_hours": 10 ** 9}))
check("秒数换算", cookie_max_age(12) == 43200 and cookie_max_age(168) == 604800)

# ---------- 2. 改口径要当场生效（票 TTL 一起改）----------

srv = object.__new__(PhoneServer)
srv.cookie_hours = 12
srv._sessions = SessionAuth(ttl=43200)
check("改 24：返回真的生效值", srv.set_cookie_hours(24) == 24)
check("改 24：票的 TTL 跟着变（不然浏览器还留票、服务端先判过期）",
      srv._sessions.ttl == 86400, srv._sessions.ttl)
check("改 0：票的 TTL 给 10 年", srv.set_cookie_hours(0) == 0
      and srv._sessions.ttl == COOKIE_SECONDS_NEVER, srv._sessions.ttl)
check("改坏值：回 12，不把人锁在外面", srv.set_cookie_hours("x") == 12
      and srv._sessions.ttl == 43200, srv._sessions.ttl)

# ---------- 3. 桌面弹窗：能选、能改、文案说清什么时候重扫 ----------

import ui.dialogs.phone as ph  # noqa: E402

labels = [h for _l, h in ph.HOUR_CHOICES]
check("下拉里有 12 / 24 / 7 天 / 30 天", [12, 24, 168, 720] == labels[:4], labels)
check("下拉里有「不过期」（0）", 0 in labels, labels)
check("下拉里有「自定义」", -1 in labels, labels)
check("12 小时的文案直接说多久要重扫", "12 小时后要重扫" in ph._hours_text(12),
      ph._hours_text(12))
check("整天的文案说「天」", "7 天后要重扫" in ph._hours_text(168), ph._hours_text(168))
check("不过期的文案不吓人", "不过期" in ph._hours_text(0), ph._hours_text(0))

# 改配置：用替身，别把真配置写坏
saved = {}


class _FakeConfig:
    def __init__(self):
        self.cfg = {"phone": {"port": 8765, "token": "t"}}

    def load(self):
        return dict(self.cfg) if isinstance(self.cfg, dict) else self.cfg

    def save(self, cfg):
        saved.update(cfg)


class _FakeHost:
    pass


real_cfg = ph.config
ph.config = _FakeConfig()
try:
    host = _FakeHost()
    host.phone_server = srv
    got = ph._apply_hours(host, 24)
    check("弹窗改完落到配置里", saved.get("phone", {}).get("cookie_hours") == 24,
          saved.get("phone"))
    check("弹窗改完落到在跑的服务上", srv.cookie_hours == 24, srv.cookie_hours)
    check("返回的是真生效的小时数", got == 24, got)

    host2 = _FakeHost()                      # 服务没起（用户关着手机接入）
    host2.phone_server = None
    got2 = ph._apply_hours(host2, 168)
    check("服务没起时也能存配置（下次起壳照它走）",
          saved.get("phone", {}).get("cookie_hours") == 168 and got2 == 168,
          saved.get("phone"))
finally:
    ph.config = real_cfg

src = (ROOT / "ui" / "dialogs" / "phone.py").read_text(encoding="utf-8")
check("弹窗里真有下拉与自定义小时框", "QComboBox" in src and "QSpinBox" in src)
check("弹窗把「什么时候要重扫」写在二维码下面", "_hours_text" in src and "lay.addWidget(life)" in src)

print()
if all(checks):
    print(f"手机链接有效期测试：{len(checks)} 通过 / 0 失败")
else:
    print(f"失败 {checks.count(False)} 项 / 共 {len(checks)}")
    sys.exit(1)
