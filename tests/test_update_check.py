"""壳自己查新版（#54）：比版本、挑资产、换通道、核摘要、说清楚为什么不装。

用户口径（2027-01-01）：「增加一个 Halm 自动检测更新功能，比如开启自动更新/手动更新，
新版要去哪里检测你来搞定」。

这一支全部打桩，不打外网、不碰真配置。验这些：
    1. 版本比的是数值不是字符串：`1.1.10` 比 `1.1.9` 新；
    2. 只有「上游有安装包」才给下载入口；没挂包要明说；
    3. 上游不通时，把「试了哪几条路、每条为什么不通」带回来——不是一句「检查失败」；
    4. 下载：体积不对不落地、摘要对不上不放过、**没摘要只核体积并如实说**；
    5. 自动更新按 `update.due()` 一天最多一次，关掉就一次都不查；
    6. 装是唯一动用户机器的地方：文件不在就起不来；
    7. 设置里真有「更新」这一页，且保存时不会把 `last_check` 冲掉。
"""
import json
import os
import sys
import tempfile
import time
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from core.infra import config, update                              # noqa: E402

checks = []


def chk(name, ok, detail=""):
    checks.append(bool(ok))
    print(("  OK  " if ok else "  FAIL") + f" {name}" + (f" — {detail}" if detail else ""))


print("— 1. 版本比的是数值 —")
chk("v1.1.10 比 1.1.9 新（字符串比会反）", update.newer("v1.1.10", "1.1.9"))
chk("同版本不算新", not update.newer("v1.1.3", "1.1.3"))
chk("旧版不算新", not update.newer("1.1.2", "1.1.3"))
chk("v 前缀与 -beta 尾巴都认", update.ver_of("v2.0.1-beta") == (2, 0, 1),
    str(update.ver_of("v2.0.1-beta")))
chk("取不到版本号回空", update.ver_of("latest") == (), str(update.ver_of("latest")))
chk("空上游永远不算新", not update.newer("", "1.1.3"))

print("\n— 2. 挑资产 —")
A = [{"name": "Halm-Setup-1.1.4.exe", "browser_download_url": "u1", "size": 100,
      "digest": "sha256:abcd"},
     {"name": "notes.zip", "browser_download_url": "u2", "size": 9}]
got = update.pick(A)
chk("挑 setup 那只 exe", got.get("name") == "Halm-Setup-1.1.4.exe", str(got))
chk("摘要原样带出来", got.get("digest") == "sha256:abcd", str(got.get("digest")))
chk("没有 exe 就挑不到", update.pick([{"name": "a.zip", "browser_download_url": "u"}]) == {})
chk("资产为空不炸", update.pick([]) == {} and update.pick(None) == {})

print("\n— 3. 上游不通：每一条路的原因都要留下 —")


class _FakeResp:
    """像 HTTPResponse 那样按块读、且**读完就到底**（不会无限返回同一段）。"""

    def __init__(self, body: bytes):
        self._b = body
        self._i = 0

    def read(self, n=-1):
        if n is None or n < 0:
            out = self._b[self._i:]
            self._i = len(self._b)
            return out
        out = self._b[self._i:self._i + n]
        self._i += len(out)
        return out

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


BODY = {"tag_name": "v9.9.9", "body": "改了这些", "html_url": "https://x/p",
        "assets": A}


def _stub_get(payload):
    def _g(url, timeout=8.0, **kw):
        if isinstance(payload, Exception):
            raise payload
        if callable(payload):
            return payload(url)
        return _FakeResp(json.dumps(payload).encode())
    return _g


_orig = update._get
update._get = _stub_get(BODY)
res = update.check("1.1.3")
chk("上游通：认得出新版", res["ok"] and res["newer"] and res["latest"] == "9.9.9", str(res)[:120])
chk("带出安装包与体积", (res["asset"] or {}).get("size") == 100, str(res["asset"]))
update._get = _stub_get(OSError("timed out"))
bad = update.check("1.1.3")
chk("上游全不通：不算通", not bad["ok"])
chk("三条通道各留一句原因", bad["error"].count("：") >= 3, bad["error"][:200])
chk("错误里点出哪几条路", all(k in bad["error"] for k in ("直连", "gh-proxy", "gitmirror")),
    bad["error"][:200])

# 直连挂、第二个通 —— 换通道这件事本身要验
_seen = []


def _flaky(url):
    _seen.append(url)
    if url == update.API:
        raise OSError("连不上（模拟）")
    return _FakeResp(json.dumps(BODY).encode())


update._get = _stub_get(_flaky)
ok2 = update.check("1.1.3")
chk("直连挂了会换下一条通道", ok2["ok"] and len(_seen) >= 2, str(_seen))
chk("记下是走的哪条通道", "gh-proxy" in (ok2.get("source") or ""), ok2.get("source"))

# 新版有了但这次没挂安装包：要说清，别默默给个不能点的按钮
update._get = _stub_get({"tag_name": "v9.9.9", "assets": []})
nopack = update.check("1.1.3")
chk("没挂安装包时如实说", nopack["newer"] and not nopack["asset"]
    and "没挂安装包" in (nopack.get("error") or ""), nopack.get("error"))

print("\n— 4. 下载与校验 —")
TMP = Path(tempfile.mkdtemp(prefix="halm-upd-"))
PAY = b"halm" * 3000
sha = __import__("hashlib").sha256(PAY).hexdigest()


def _data_get(url, timeout=8.0, **kw):
    def _open():
        return _FakeResp(PAY)
    return _FakeResp(PAY)


update._get = _data_get
ok_dl = update.download({"name": "Halm-Setup-9.9.9.exe", "url": "https://h/x.exe",
                         "size": len(PAY), "digest": "sha256:" + sha}, dest_dir=TMP)
chk("下完落地", ok_dl["ok"] and Path(ok_dl["path"]).is_file(), str(ok_dl)[:120])
chk("摘要一致", ok_dl["sha256"] == sha and ok_dl["checked"] is True, str(ok_dl)[:120])
chk("体积写对了", Path(ok_dl["path"]).stat().st_size == len(PAY))
try:
    Path(ok_dl["path"]).unlink()
except OSError:
    pass

bad_size = update.download({"name": "Halm-Setup-9.9.9.exe", "url": "https://h/x.exe",
                            "size": len(PAY) + 999}, dest_dir=TMP)
chk("体积不对就不认（不许静默装半个包）", not bad_size["ok"] and "体积" in bad_size["error"],
    bad_size["error"][:120])
chk("半截文件不留在数据目录里",
    not list(TMP.glob("*.part")) and not list(TMP.glob("*.exe")), str(list(TMP.iterdir())))

bad_sha = update.download({"name": "Halm-Setup-9.9.9.exe", "url": "https://h/x.exe",
                           "size": len(PAY), "digest": "sha256:" + "0" * 64}, dest_dir=TMP)
chk("摘要对不上就拦下", not bad_sha["ok"] and "摘要" in bad_sha["error"], bad_sha["error"][:120])

nosha = update.download({"name": "Halm-Setup-9.9.9.exe", "url": "https://h/x.exe",
                         "size": len(PAY)}, dest_dir=TMP)
chk("上游没摘要：只核体积，且如实标出来", nosha["ok"] and nosha["checked"] is False,
    str(nosha)[:120])

no_url = update.download({"name": "x.exe"}, dest_dir=TMP)
chk("没地址直接说", not no_url["ok"] and "地址" in no_url["error"], no_url["error"])

print("\n— 5. 自动更新一天最多一次 —")
now = time.time()
chk("刚查过不查", not update.due({"update": {"auto": True, "last_check": now}}, now=now))
chk("隔了一天就查", update.due({"update": {"auto": True, "last_check": now - 86400 - 1}},
                            now=now))
chk("关掉就一次都不查", not update.due({"update": {"auto": False, "last_check": 0}}, now=now))
chk("没配过这条也算开着（老配置）", update.due({}, now=now))

print("\n— 6. 装：只认真文件 —")
chk("文件不在就起不来", update.install(TMP / "没有.exe") is False)
chk("目录当文件也不行", update.install(TMP) is False)

print("\n— 7. 设置里真有这一页，且存档不冲 last_check —")
# 不构造整个 SettingsDialog：它构造时要扫模型目录、探活服务商，跑起来几十秒起步。
# 这里只验「这一页真的挂上了、保存时整段带上」，所以直接读源码 + 单独造那一个页。
from PySide6.QtWidgets import QApplication                            # noqa: E402
app = QApplication([])
from ui.dialogs.update_page import UpdatePanel                        # noqa: E402

_src = (ROOT / "ui" / "dialogs" / "settings.py").read_text(encoding="utf-8")
chk("设置里 import 了更新页", "from ui.dialogs.update_page import UpdatePanel" in _src)
chk("挂成了「更新」这一页", 'addTab(self.update_page, "更新")' in _src)
_i = _src.find('addTab(self.update_page, "更新")')
chk("更新页排在最后一张（低频不抢位置）",
    _i > _src.find('addTab(page_storage, "存储")') > 0, f"storage@{_src.find('addTab(page_storage')} update@{_i}")
chk("保存时整段带上 update", '"update": self.update_page.update_values()' in _src)
chk("整段带上的理由写在注释里（只回 auto 会冲掉 last_check）",
    "last_check 冲掉" in _src)

cfg_t = {**config.load(), "update": {"auto": False, "last_check": 123.0}}
pane = UpdatePanel(cfg_t)
chk("开关跟着配置走（关着就关着）", pane.sw.isChecked() is False)
vals = {"update": pane.update_values()}
chk("last_check 没被冲掉", vals["update"].get("last_check") == 123.0, str(vals.get("update")))
chk("开关的改动进得去", vals["update"].get("auto") is False, str(vals.get("update")))
pane.sw.setChecked(True)
chk("打开之后回来也是开着的", pane.update_values()["auto"] is True)
chk("默认就是开着自动查（新装的机器）",
    (config.DEFAULTS.get("update") or {}).get("auto") is True,
    str(config.DEFAULTS.get("update")))
chk("检测源写死在自己的 Release 上",
    "a740022938/Halm" in update.API and "releases/latest" in update.API, update.API)
chk("页面上的版本就是壳的版本", config.APP_VERSION in pane.ver_now.text(),
    pane.ver_now.text())
pane.close()
update._get = _orig

fails = checks.count(False)
print(f"\n{len(checks) - fails}/{len(checks)} 通过")
sys.exit(1 if fails else 0)
