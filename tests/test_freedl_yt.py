"""FreeDL 的 YouTube 增强链路：PO Token / JS 运行时 / 避开 SABR。

验的是「参数有没有拼对、内核有没有挑对」，纯逻辑、不联网。
背景：YouTube 现在对带登录态的请求强制要 PO Token，网页 client 又只给 SABR 流。
缺任何一件，yt-dlp 都不报错，只返回一堆 storyboard —— 界面看起来一切正常，
下回来却是空的。这套断言就是防这个「静默降级」。

跑法：venv\\Scripts\\python.exe tests\\test_freedl_yt.py
"""
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
APP = os.path.join(ROOT, "mcp", "freedl", "app")

# job.py 靠这两个环境变量定位数据 / 引擎（不设就会退到源码目录）
os.environ.setdefault("FREEDL_DATA", os.path.join(ROOT, "data", "freedl"))
os.environ.setdefault("FREEDL_ROOT", os.path.join(ROOT, "engines", "freedl"))
sys.path.insert(0, APP)

import job  # noqa: E402

N = {"ok": 0, "all": 0}


def ok(cond, label):
    N["all"] += 1
    N["ok"] += 1 if cond else 0
    print(("  ok  " if cond else "  FAIL ") + label)


def eq(got, want, label):
    ok(got == want, "%s（要 %r，来的是 %r）" % (label, want, got))


print("— 认出 YouTube —")
for u in ["https://www.youtube.com/watch?v=x", "https://youtu.be/x",
          "https://m.youtube.com/watch?v=x", "https://www.youtube-nocookie.com/embed/x"]:
    ok(job.is_youtube(u), u + " 算 YouTube")
for u in ["https://www.bilibili.com/video/BV1", "https://vimeo.com/1", "", None]:
    ok(not job.is_youtube(u), "%r 不算 YouTube" % (u,))

print("— 参数拼装 —")
a = job.youtube_args("https://youtu.be/5hf04rCNOO0")
joined = " ".join(a)
ok("--plugin-dirs" in a, "带 --plugin-dirs（插件要能被 yt-dlp 找到）")
ok("--js-runtimes" in a, "带 --js-runtimes（n 签名要能解）")
ok(any(str(x).startswith("deno:") for x in a), "JS 运行时指到 deno 的绝对路径")
ok("youtubepot-bgutilhttp:base_url=" in joined, "POT 服务地址进了 extractor-args")
ok("default,-web" in joined, "排除 web client（它被 YouTube 强制 SABR）")
ok("fetch_pot=always" in joined, "fetch_pot=always（干脆把 gvs 用的 token 也取上）")
eq(job.youtube_args("https://www.bilibili.com/video/BV1"), [],
   "非 YouTube 一条 YouTube 参数都不加")

print("— 三件套位置 —")
ok(job.pot_exe().endswith("bgutil-pot.exe"), "POT 内核：" + (job.pot_exe() or "缺失"))
ok(os.path.isdir(job.pot_plugin_dir()),
   "插件目录铺成 yt-dlp 认的形状：" + (job.pot_plugin_dir() or "缺失"))
ok(job.deno_exe().endswith("deno.exe"), "Deno：" + (job.deno_exe() or "缺失"))
ok(job.pot_alive() or True, "（POT 服务在不在跑不影响本文件）")

print("— cookies 只读：yt-dlp 收尾会写回原件 —")
_src = (job.load_cfg() or {}).get("cookies_file") or ""
if _src and os.path.isfile(_src):
    _before = (os.path.getsize(_src), os.path.getmtime(_src))
    _cp = job.cookie_copy(_src)
    ok(bool(_cp) and os.path.abspath(_cp) != os.path.abspath(_src), "拿到的是副本，不是原件")
    ok(os.path.getsize(_cp) == _before[0], "副本内容和原件一样大")
    job.cleanup_cookie_copies()
    ok(not os.path.exists(_cp), "用完副本被清掉，不留垃圾")
    eq((os.path.getsize(_src), os.path.getmtime(_src)), _before, "原件一个字节都没动")
else:
    ok(True, "（本机没配 cookies_file，跳过）")

print("— 无扩展名直链不被当成视频 —")
eq(job.safe_basename("https://m.example.com/ubuntu/SHA256SUMS"), "SHA256SUMS",
   "裸文件名也取得到（direct_filename 认不出时兜底）")
ok(job._looks_like_file("https://m.example.com/ubuntu/SHA256SUMS"),
   "SHA256SUMS 判成文件，不交给 yt-dlp 存成 .unknown_video")
ok(job.direct_filename("https://m.example.com/a/file.mp4") is not None,
   "带扩展名的仍走原来的直链判定")
ok(not job._looks_like_file("https://m.example.com/"), "目录首页不算文件")

print("— find_ytdlp：自带优先 —")
own = os.path.join(ROOT, "engines", "freedl", "tools", "yt-dlp.exe")
if os.path.isfile(own):
    eq(job.find_ytdlp(), [own], "自带 exe 在就用自带，PATH 里有别的也不换")
else:
    ok(True, "（本机没有自带 exe，跳过）")

print("— build_args 真的落到命令里 —")


class _J:
    url = "https://youtu.be/5hf04rCNOO0"
    kind = "video"
    opts = {}
    threads = 0
    file = ""


args = job.build_args(_J())
ok("--plugin-dirs" in args, "YouTube 下载命令带 --plugin-dirs")
ok("--js-runtimes" in args, "YouTube 下载命令带 --js-runtimes")
ok(args[-1] == _J.url, "URL 仍然排在最后（参数顺序不能被挤坏）")

_J.url = "https://www.bilibili.com/video/BV1"
args2 = job.build_args(_J())
ok("--plugin-dirs" not in args2, "非 YouTube 不带 --plugin-dirs")
ok("--js-runtimes" not in args2, "非 YouTube 不带 --js-runtimes")

print("— 升级分发 —")
for t in ("pot", "deno"):
    ok(callable(getattr(job, "_update_" + t, None)), "_update_%s 在（接口能按 target 分派）" % t)
ok("target" in job.do_update.__code__.co_varnames[:2], "do_update 收 target，默认还是 yt-dlp")

print("— 装组件：落到正式文件不许靠一次改名 —")
import tempfile as _tf
import shutil as _sh
_src_dir = _tf.mkdtemp()
_src = os.path.join(_src_dir, "a.bin")
open(_src, "wb").write(b"x" * 64)
_dst_dir = _tf.mkdtemp()
_dst = os.path.join(_dst_dir, "bgutil-pot.exe")
_ok, _why = job._swap_in(_src, _dst)
ok(_ok and os.path.getsize(_dst) == 64, "正常情况一把落盘（%s）" % (_why or "无异常"))

# 冒充「刚下来的 exe 被安全中心攥着」：头两次拷贝拒绝访问，第三次放行
_real_copy = job.shutil.copyfile
_n = {"c": 0}


def _flaky(s, d):
    _n["c"] += 1
    if _n["c"] <= 2:
        raise PermissionError(13, "拒绝访问")
    return _real_copy(s, d)


job.shutil.copyfile = _flaky
os.remove(_dst)
_ok, _why = job._swap_in(_src, _dst, tries=5)
ok(_ok, "被锁两次也能重试着落盘（来了 %d 次）" % _n["c"])
ok(os.path.exists(_dst), "重试成功后文件在")
job.shutil.copyfile = lambda s, d: (_ for _ in ()).throw(PermissionError(13, "拒绝访问"))
_ok, _why = job._swap_in(_src, _dst, tries=2)
ok(not _ok, "一直锁着就如实报失败")
ok("安全中心" in _why or "受控文件夹" in _why, "失败文案指得出该动哪儿：" + _why[:60])
job.shutil.copyfile = _real_copy
_sh.rmtree(_src_dir, ignore_errors=True)
_sh.rmtree(_dst_dir, ignore_errors=True)

_src_job = open(os.path.join(APP, "job.py"), encoding="utf-8").read()
ok("tempfile.mkstemp" in _src_job, "临时文件落在 %TEMP%（tempfile）不在目标目录里写新 exe")
ok(_src_job.count("ok, why = _swap_in(") == 2, "两条下载路都不再直接 os.replace 成品")

print("\nFreeDL YouTube 链路 %d/%d" % (N["ok"], N["all"]))
sys.exit(0 if N["ok"] == N["all"] else 1)
