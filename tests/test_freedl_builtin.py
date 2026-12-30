"""FreeDL 内置（壳自带）的结构测试：代码/数据/内核三块归位、端口只有一个权威源。

这里只验「摆对了没有」，不验下载功能——那部分在 test_freedl.py。
服务是否活着只做一次幂等检查：已经起着的话，`ensure()` 应该立刻返回 True，
不应该再拉一个进程起来抢同一扇门。
"""
import importlib.util
import json
import os
import shutil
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
from core.infra import config as shellcfg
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

print("— 目录自愈（不靠环境变量）—")
import importlib                                                    # noqa: E402

sys.path.insert(0, fd.INNER_APP)
import job as fjob                                                  # noqa: E402

# 抹掉壳传的那两个变量，模拟「打包成 exe 单跑」和「手工从 app 起」这两条路：
# 它们以前会静默读一份不存在的 config.json → 全默认 → 模型下到系统盘（本机踩过）。
_saved_env = {k: os.environ.pop(k, None) for k in ("FREEDL_DATA", "FREEDL_ROOT")}
importlib.reload(fjob)
eq(os.path.abspath(fjob.BASE), os.path.abspath(fd.INNER_DATA), "没设环境变量也认出数据目录")
eq(os.path.abspath(fjob.ROOT), os.path.abspath(fd.INNER_ENGINE), "也认出引擎目录（POT/yt-dlp 靠它）")
eq(os.path.abspath(fjob.HOST), os.path.abspath(ROOT), "认出宿主根")
ok(bool(fjob.pot_exe()), "POT 可执行文件按引擎目录找得到")
for _k, _v in _saved_env.items():                                   # 还原，别影响后面几节
    if _v is not None:
        os.environ[_k] = _v

print("— 模型落点规则 —")
eq(os.path.abspath(fjob.model_root({})), os.path.join(os.path.abspath(ROOT), "models"),
   "配置留空 → 落壳内 models")
eq(os.path.abspath(fjob.model_root({"hf_dir": os.path.join("Z:", "nope", "models")})),
   os.path.join(os.path.abspath(ROOT), "models"), "配了个不存在的盘 → 回退壳内")
eq(os.path.abspath(fjob.model_root({"hf_dir": os.path.abspath(fd.INNER_DATA)})),
   os.path.abspath(fd.INNER_DATA), "配了个能用的位置 → 就用它，不硬改")

print("— 分片模型算不算「下好了」—")
import hf as fhf                                                    # noqa: E402

_shard = tempfile.mkdtemp(prefix="freedl-shard-")
_repo = "Foo/Bar-GGUF"
_sub = os.path.join(_shard, "Foo__Bar-GGUF")
os.makedirs(_sub)
_parts = ["m-00001-of-00002.gguf", "m-00002-of-00002.gguf"]
_entry = {"path": "m", "size": 300, "parts": _parts}
_scfg = {"hf_auto_dir": True, "hf_dir": _shard, "download_dir": _shard}

_st = fhf.local_state(_scfg, _repo, _entry)
eq((_st["exists"], _st["done"], _st["size"]), (False, False, 0), "一片都没有：没齐")

with open(os.path.join(_sub, _parts[0]), "wb") as fpp:
    fpp.write(b"x" * 100)
_st = fhf.local_state(_scfg, _repo, _entry)
eq((_st["exists"], _st["done"], _st["size"]), (False, False, 100),
   "只下一片：认得出那 100 字节，仍算没齐")

with open(os.path.join(_sub, _parts[1]), "wb") as fpp:
    fpp.write(b"x" * 200)
_st = fhf.local_state(_scfg, _repo, _entry)
eq((_st["exists"], _st["done"], _st["size"]), (True, True, 300), "两片齐了：exists/done 都为真")

with open(os.path.join(_sub, _parts[1]), "wb") as fpp:
    fpp.write(b"x" * 50)
_st = fhf.local_state(_scfg, _repo, _entry)
eq((_st["exists"], _st["done"]), (True, False), "第二片短了一截：在，但不算齐")

_flat = tempfile.mkdtemp(prefix="freedl-flat-")
for _p in _parts:
    with open(os.path.join(_flat, _p), "wb") as fpp:
        fpp.write(b"x" * 150)
_st = fhf.local_state(_scfg, "Foo/Baz-GGUF", _entry, flat_root=_flat)
eq((_st["exists"], _st["done"]), (True, True), "新仓库还没归档：平铺在下载目录的那份认得出来")

# 归档处留了半截、平铺处是完整的（升级前下过一回的场景）：该认平铺那份
_st = fhf.local_state(_scfg, _repo, _entry, flat_root=_flat)
eq((_st["exists"], _st["done"], _st["size"]), (True, True, 300),
   "归档处残缺、平铺处完整：取更全的那份")

shutil.rmtree(_shard, ignore_errors=True)
shutil.rmtree(_flat, ignore_errors=True)

print("\nFreeDL 内置结构测试 %d/%d" % (N[1], N[0]))
sys.exit(0 if N[1] == N[0] else 1)
