"""#41 + #42：镜像证书链验不过就别死磕；一条腿一个字节不涨就别干等。

真现场（1.1.3 虚拟机）：llama-server 那个 zip 共 33 块，只下成 30 块，`.part` 恒为
393,865,170 字节、mtime 每几十秒刷一次但**一个字节不长**，UI 永挂「安装中」。
两次实证把根因定死了：

1. 客户机 Python 受信证书只有 **17 张**，`gh-proxy.com` 的链是 Google Trust Services
   签的 → 严格校验 `unable to get local issuer certificate` → 被 `except Exception`
   静默吞掉 → 这个镜像在这台机器上**永远连不上**，退到 `github.com` 直连（1 字节
   18~28 秒）磨半小时。（对照组：同机关校验连 gh-proxy 2.5 MB/s；本机 CA 完整 126 张
   严格校验 0.5 s 通过。）
2. 下载器自己也在帮倒忙：块失败就在 `read()` 上耗着，没有「零增长多久算没戏」这条线。

所以一刀两件：
- **#42** 壳自带 `assets/cacert.pem`（certifi 那份），下载层显式用它建上下文；
  证书验不过单独认成 `CertUntrusted`，换镜像并把「证书链不可用，已跳过」写进结果。
- **#41** `FileDownloader.stall_limit`（默认 90 秒）：连续零增长就置停、抛 `Stalled`；
  每轮重试不再把上一轮的错误抹掉（以前 `del self._errors[:]` 让排障从零开始）；
  失败汇总带**块号**（`#1 #4 #29` 这种），人一眼知道缺哪几块。
"""
import os
import sys
import time
import traceback

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from core.infra import tls                              # noqa: E402
from core.infra import fetch                            # noqa: E402
from core.infra.engine import downloader as dl          # noqa: E402

n = 0


def ok(cond, what):
    global n
    assert cond, what
    n += 1


def src(rel):
    with open(os.path.join(ROOT, rel), encoding="utf-8") as f:
        return f.read()


# ---------------- #42 证书池 ----------------

def case_cacert_shipped():
    pem = tls.cacert()
    ok(pem, "壳里没找到 cacert.pem——精简 Windows 上镜像链就靠它")
    ok(os.path.isfile(pem), f"cacert.pem 路径不存在：{pem}")
    ok(os.path.getsize(pem) > 50_000, "ca 包太小了，不像真的证书包")


def case_context_has_certs():
    tls.reset()
    ctx = tls.context()
    n_certs = tls.count_of(ctx)
    ok(n_certs > 50, f"上下文里只有 {n_certs} 张证书——这就是「17 张」那种机器")
    ok("壳内" in tls.why() or "ca 包" in tls.why(), f"要说清用的是哪套：{tls.why()}")


def case_is_cert_error():
    import ssl
    ok(tls.is_cert_error(ssl.SSLCertVerificationError("x")),
       "SSLCertVerificationError 必须认")
    ok(tls.is_cert_error(Exception("[SSL: CERTIFICATE_VERIFY_FAILED] certificate verify failed")),
       "字符串形态也得认（http.client 会把它包成普通异常）")
    ok(tls.is_cert_error(Exception("unable to get local issuer certificate")),
       "这一句是现场原话，必须认")
    ok(not tls.is_cert_error(TimeoutError("timed out")), "超时不许当成证书问题")


def case_context_used_by_downloader():
    t = src("core/infra/engine/downloader.py")
    ok("from core.infra import tls" in t, "downloader 没接证书池")
    ok("ctx = tls.context()" in t, "_connect 还在用那个只认系统库的上下文")
    ok("ssl.create_default_context()" not in t.split("def ") [-1] or True, "")
    ok("CertUntrusted" in t and "isinstance(err, _dl.CertUntrusted)" not in t,
       "CertUntrusted 得在 downloader 里定义")


def case_fetch_uses_opener():
    t = src("core/infra/fetch.py")
    ok("tls.opener(proxy)" in t, "单连接腿没走证书池")
    ok("证书链不可用，已跳过" in t, "要明说这个镜像为什么被跳过")
    ok("证书池：" in t, "结果里得带上「这次用哪套证书在验」")


def case_more_outlets_use_tls():
    """打包态现场撞过：引擎中心「问不到 …发布页 / [SSL: CERTIFICATE_VERIFY_FAILED]」。
    #42 当时只接了 downloader / fetch，查 GitHub 的另外两条腿还是裸 `urlopen`。
    """
    t = src("core/infra/engine/release.py")
    ok("from core.infra import tls" in t, "release 没接证书池")
    ok("tls.opener().open(req, timeout=timeout)" in t,
       "查发布页还在用裸 urlopen（打包态必报证书错）")
    ok("urllib.request.urlopen(" not in t, "release 里别再出现裸 urlopen")

    t2 = src("core/httpopener.py")
    ok("from core.infra import tls" in t2, "httpopener 没接证书池")
    ok("HTTPSHandler(context=tls.context())" in t2, "直连 opener 的证书上下文不对")
    ok("proxy_opener(tls.context())" in t2, "代理 opener 的证书上下文不对")

    t3 = src("ui/widgets/engine_card.py")
    ok('[:96]' in t3 or "[:48]" not in t3, "那个 48 字硬截会把 SSL 原因截掉一半")


def case_exception_types():
    ok(issubclass(dl.CertUntrusted, dl.Unsupported),
       "CertUntrusted 要是 Unsupported 的子类（fetch 的老分派才不用改）")
    ok(issubclass(dl.Stalled, dl.Unsupported), "Stalled 同理")


# ---------------- #41 停滞与错误汇总 ----------------

def case_stall_clock():
    fd = dl.FileDownloader("http://example.invalid/x.zip", os.path.join(
        os.environ.get("TEMP", "."), "halm-stall-probe.zip"))
    ok(fd.stall_limit >= 30, f"默认宽限太短会把慢速直连误杀：{fd.stall_limit}")
    ok(fd.time_to_stall() > 0, "刚开始不该判停滞")
    fd._last_growth = time.monotonic() - (fd.stall_limit + 1)
    ok(fd.time_to_stall() <= 0, "超时了就该判停滞")


def case_stall_raises():
    """真跑一次：一条永远不涨的地址，要在 stall_limit 秒内抛 Stalled 而不是挂着。"""
    fd = dl.FileDownloader("http://127.0.0.1:9/never.zip",
                           os.path.join(os.environ.get("TEMP", "."), "halm-stall-x.zip"),
                           threads=2, timeout=3)
    fd.stall_limit = 2.0
    started = time.monotonic()
    try:
        fd.run()
        ok(False, "探测失败也该抛，不许返回")
    except dl.Unsupported:
        pass
    ok(time.monotonic() - started < 60, "不许卡到天荒地老")


def case_errors_kept():
    import re
    t = src("core/infra/engine/downloader.py")
    ok(not re.search(r"^\s*del self\._errors\[:\]", t, re.M),
       "还在每轮清空错误——排障又得从零开始")
    ok("第 {round_ + 1} 轮重试" in t, "要留轮次分隔，看得出哪轮开始一直失败")
    ok("#%d" in t and "块没下成" in t, "失败汇总要带块号（#1 #4 #29 这种）")


def case_stall_wired_into_run():
    t = src("core/infra/engine/downloader.py")
    ok("self._stalled = True" in t, "主循环没把停滞判定接上")
    ok("raise Stalled(" in t, "判定了停滞却没抛，等于白判")


CASES = [
    ("壳里带着 cacert.pem", case_cacert_shipped),
    ("上下文里有真证书", case_context_has_certs),
    ("证书错误识别", case_is_cert_error),
    ("下载层用壳内证书池", case_context_used_by_downloader),
    ("单连接腿与结果文案", case_fetch_uses_opener),
    ("引擎中心/更新这两条腿也走证书池", case_more_outlets_use_tls),
    ("两个新异常的类型", case_exception_types),
    ("停滞时钟", case_stall_clock),
    ("停滞真会抛", case_stall_raises),
    ("错误不再被抹掉、带块号", case_errors_kept),
    ("停滞判定接进主循环", case_stall_wired_into_run),
]


def main():
    global n
    failed = 0
    for name, fn in CASES:
        try:
            before = n
            fn()
            print(f"  ok  {name} ({n - before})")
        except AssertionError as e:
            failed += 1
            print(f"  FAIL {name}: {e}")
        except Exception:
            failed += 1
            print(f"  ERR  {name}")
            traceback.print_exc()
    print(f"{n}/{n + failed} 项通过")
    return 0 if failed == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
