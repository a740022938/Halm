"""FreeDL 内置（壳自带）的结构测试：代码/数据/内核三块归位、端口只有一个权威源。

这里只验「摆对了没有」，不验下载功能——那部分在 test_freedl.py。
服务是否活着只做一次幂等检查：已经起着的话，`ensure()` 应该立刻返回 True，
不应该再拉一个进程起来抢同一扇门。
"""
import importlib.util
import json
import os
import sys
import tempfile
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from core import dlengine, mcpcfg                                      # noqa: E402


def _load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


fd = _load("fdl_server_t", os.path.join(ROOT, "mcp", "freedl_server.py"))

N = [0, 0]


def ok(cond, label):
    N[0] += 1
    N[1] += 1 if cond else 0
    print(("  ok  " if cond else "  FAIL ") + label)


def eq(got, want, label):
    ok(got == want, "%s（要 %r，来的是 %r）" % (label, want, got))


print("— 三块归位 —")
ok(os.path.isdir(fd.INNER_APP), "代码在壳里：" + os.path.relpath(fd.INNER_APP, ROOT))
eq(os.path.abspath(fd.INNER_APP),
   os.path.join(ROOT, "mcp", "freedl", "app"), "代码落在 mcp/freedl/app")
ok(os.path.isfile(os.path.join(fd.INNER_APP, "server.py")), "服务入口 server.py 在")
ok(os.path.isfile(os.path.join(fd.INNER_APP, "index.html")), "自带的网页 index.html 在")
eq(os.path.abspath(fd.INNER_DATA), os.path.join(ROOT, "data", "freedl"), "数据落在 data/freedl")
ok(os.path.isfile(os.path.join(fd.INNER_DATA, "config.json")), "配置文件在数据目录里")
ok(os.path.isfile(os.path.join(fd.INNER_DATA, "freedl.db")), "任务库跟着过来了（历史不丢）")
ok(os.path.isdir(fd.INNER_ENGINE), "引擎块在 engines/freedl")

print("— 内核 —")
k = dlengine.kernel_path()
ok(os.path.isfile(k), "内核文件在：" + os.path.relpath(k, ROOT))
ok(os.path.abspath(os.path.dirname(os.path.dirname(k))).startswith(os.path.abspath(fd.INNER_ENGINE)),
   "内核就在 engines/freedl 底下（dlengine 和转接层说的是一处）")
ok(os.path.isdir(os.path.join(fd.INNER_ENGINE, "tools", "ffmpeg", "bin")), "ffmpeg 也在引擎块里")

print("— 端口只有一个权威源 —")
with open(os.path.join(fd.INNER_DATA, "config.json"), encoding="utf-8-sig") as f:
    cfg = json.load(f)
eq(fd.PORT, cfg.get("port"), "转接层的 PORT 等于 config.json 里的 port")
eq(fd.data_dir(), fd.INNER_DATA, "没设 FREEDL_HOME 时数据目录就是壳内那份")
ok(fd.PORT != 8787, "壳内副本不占 8787（那是用户自己那份 FreeDL 的门）")
eq(fd.BASE, "http://127.0.0.1:%d" % fd.PORT, "BASE 跟着 PORT 走")

print("— 插头身份 —")
from core import config as shellcfg                                   # noqa: E402
spec = (mcpcfg.servers_of(shellcfg.load()) or {}).get("freedl") or {}
eq(spec.get("owner"), "shell", "配置里标成壳自带")
ok(mcpcfg.looks_builtin("freedl", spec), "形状上也认成壳自带")
ok("mcp/freedl_server.py" in " ".join(spec.get("args") or []), "命令跑的是仓库里的转接层")
ok(spec.get("args", [""])[0] == "{shell}/mcp/freedl_server.py", "路径用 {shell} 占位，换盘不废")
ok(not spec.get("deps"), "不再挂「外部服务」那条依赖（服务由壳自己拉）")

print("— 拉起锁（别重复起服务）—")
lock_dir = tempfile.mkdtemp(prefix="freedl-lock-")
fd.data_dir = lambda: lock_dir
eq(fd._claim_start(), True, "第一下抢到锁")
eq(fd._claim_start(), False, "同秒第二下抢不到（不重复拉进程）")
fd._release_start()
eq(fd._claim_start(), True, "释放后又能抢")
old = time.time() - 600
os.utime(fd._start_mark(), (old, old))
eq(fd._claim_start(), True, "十分钟前的标记当过期，可以重抢")
fd._release_start()

print("— 已在跑就不重复拉 —")
if fd.ping():
    t0 = time.time()
    okk, why = fd.ensure()
    dt = time.time() - t0
    eq(okk, True, "服务已在时 ensure 仍然成功")
    ok(dt < 3.0, "而且没再拉一个进程（%.2fs）" % dt)
else:
    print("  --  服务当前没起，跳过幂等这一条（自启另有实测）")

print("\nFreeDL 内置结构测试 %d/%d" % (N[1], N[0]))
sys.exit(0 if N[1] == N[0] else 1)
