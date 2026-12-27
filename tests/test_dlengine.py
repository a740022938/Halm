"""内核（yt-dlp.exe）检测/升级的纯逻辑测试 —— 不联网、不替换真内核。

原则和别的一致：网络和磁盘都换成假的，只测「判断」本身。
真内核文件存在时顺手验一下 `--version` 读得出来；不存在就跳过那条，不假绿。
"""
import os
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from core import dlengine as de                                   # noqa: E402

N = [0, 0]


def ok(cond, label):
    N[0] += 1
    N[1] += 1 if cond else 0
    print(("  ok  " if cond else "  FAIL ") + label)


def eq(got, want, label):
    ok(got == want, "%s（要 %r，来的是 %r）" % (label, want, got))


def fake_exe(path, size, magic=b"MZ"):
    """造一个假 exe：开头两字节是魔数，其余凑到指定大小。"""
    with open(path, "wb") as f:
        f.write(magic)
        f.write(b"\0" * max(0, size - len(magic)))
    return path


print("— 版本号 —")
eq(de.version_key("2026.12.12"), (2026, 12, 12), "正式版拆成数字元组")
eq(de.version_key("2025.01.15") < de.version_key("2026.12.12"), True, "能比大小")
eq(de.version_key("2026.01.01.dev0"), None, "dev 版不参与比大小")
eq(de.version_key("2026.01.01rc1"), None, "rc 版不参与比大小")
eq(de.version_key(""), None, "空版本号返回 None")
eq(de.version_key("nightly"), None, "没数字的返回 None")

print("— 位置 —")
p = de.kernel_path()
ok(os.path.basename(p).startswith("yt-dlp"), "内核文件名是 yt-dlp")
ok(p.replace("\\", "/").endswith("engines/freedl/tools/yt-dlp.exe"), "内核在 engines/freedl/tools 下")
ok(os.path.dirname(os.path.dirname(p)).replace("\\", "/").endswith("engines/freedl"), "引擎块按名字收在 engines/freedl")

print("— 本机内核 —")
if os.path.isfile(p):
    v = de.local_version()
    ok(v.startswith("20"), "真内核能报版本（读到 %r）" % v)
    ok(de.kernel_size().endswith(("MB", "GB")), "内核体积读得出来（%s）" % de.kernel_size())
else:
    print("  --  没有真内核文件，跳过版本/体积两条")
    eq(de.local_version(), "", "没有文件时版本是空串，不当成 0")

print("— 下载校验（全走 file:// 假文件）—")
tmp = tempfile.mkdtemp(prefix="dlengine-")
dest = os.path.join(tmp, "yt-dlp.exe")
src_small = fake_exe(os.path.join(tmp, "small.exe"), 1024 * 1024)
got, why = de._download_exe(dest, "file:///" + src_small.replace("\\", "/"), timeout=5)
eq(got, False, "1MB 的假 exe 被拒（太小）")
ok("不是有效 exe" in why, "拒绝理由说清楚了是文件不对")
ok(not os.path.exists(dest + ".new"), "失败后临时文件不留残渣")
ok(not os.path.exists(dest), "失败后目标文件没被碰")

bad = fake_exe(os.path.join(tmp, "bad.exe"), 6 * 1024 * 1024, magic=b"ZZ")
got, why = de._download_exe(dest, "file:///" + bad.replace("\\", "/"), timeout=5)
eq(got, False, "6MB 但魔数不对的也拒")
ok(not os.path.exists(dest), "第二次失败也没碰目标文件")

good = fake_exe(os.path.join(tmp, "good.exe"), 6 * 1024 * 1024)
got, why = de._download_exe(dest, "file:///" + good.replace("\\", "/"), timeout=5)
eq(got, True, "6MB 且魔数 MZ 的通过")
eq(os.path.getsize(dest), 6 * 1024 * 1024, "目标文件就是新下载那份")
ok(not os.path.exists(dest + ".new"), "成功后临时文件也清掉了")

got, why = de._download_exe(dest, "file:///" + os.path.join(tmp, "no-such.exe").replace("\\", "/"), timeout=5)
eq(got, False, "源不存在时返回失败而不是抛异常")
ok("下载失败" in why, "失败理由带「下载失败」前缀")

print("— check() 的实话 —")
real_kernel = de.KERNEL
de.KERNEL = os.path.join(tmp, "not-here.exe")
de._CACHE["checked"] = 0.0          # 别吃到上面留下的缓存，这条要真的去问一次
r = de.check(force_net=True)
eq(r["ok"], True, "内核不在时仍然给一句实话（ok=True，不是崩）")
eq(r.get("install"), True, "内核不在 → 标记成「要装」而不是「要升」")
eq(r["cur"], "", "本机版本是空串，不冒充版本号")
eq(r["can_upgrade"], bool(r["new"]), "有最新版号就能装；查不到就是不能装")

print("— 没内核也能装（建目录）—")
de.KERNEL = os.path.join(tmp, "deep", "engines", "tools", "yt-dlp.exe")
_real_dl = de._download_exe
de._download_exe = lambda dest, url, timeout=180, deadline=600: (True, "假下载")
okk, why = de.upgrade()
eq(okk, True, "本机没有内核时 upgrade 不拒，直接装")
ok(os.path.isdir(os.path.dirname(de.KERNEL)), "顺手把 engines/tools 目录建出来了")
de._download_exe = _real_dl
de.KERNEL = real_kernel

print("— 体积话术 —")
eq(de.readable_size(0), "0 B", "0 字节")
eq(de.readable_size(1536), "1.5 KB", "KB 保留一位")
eq(de.readable_size(22.6 * 1024 * 1024), "22.6 MB", "MB 保留一位")

print("\n内核检测测试 %d/%d" % (N[1], N[0]))
sys.exit(0 if N[1] == N[0] else 1)
