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
_parts = ["m-00001-of-00002.gguf", "m-00002-of-00002.gguf"]
_entry = {"path": "m", "size": 300, "parts": _parts}
_scfg = {"hf_auto_dir": True, "hf_dir": _shard, "download_dir": _shard,
         "models_manifest": os.path.join(_shard, "no-such-manifest.json")}


def _write(rel, n):
    """按相对路径造文件，返回真路径。"""
    p = os.path.join(_shard, *rel.split("/"))
    os.makedirs(os.path.dirname(p), exist_ok=True)
    with open(p, "wb") as fp:
        fp.write(b"x" * n)
    return p


# 落点形状走 local_dest 自己算，测试里不再手拼——拼出来的路径一改规则就和实现对不上，
# 那种测试是「把实现抄一遍」，抄错了照样绿。
eq(os.path.relpath(fhf.local_dest(_scfg, _repo, _parts[0]), _shard).replace("\\", "/"),
   "incoming/Foo__Bar-GGUF/" + _parts[0], "清单没登记的一律进 incoming，不猜类型")

_st = fhf.local_state(_scfg, _repo, _entry)
eq((_st["exists"], _st["done"], _st["size"]), (False, False, 0), "一片都没有：没齐")

_write("incoming/Foo__Bar-GGUF/" + _parts[0], 100)
_st = fhf.local_state(_scfg, _repo, _entry)
eq((_st["exists"], _st["done"], _st["size"]), (False, False, 100),
   "只下一片：认得出那 100 字节，仍算没齐")

_write("incoming/Foo__Bar-GGUF/" + _parts[1], 200)
_st = fhf.local_state(_scfg, _repo, _entry)
eq((_st["exists"], _st["done"], _st["size"]), (True, True, 300), "两片齐了：exists/done 都为真")

_write("incoming/Foo__Bar-GGUF/" + _parts[1], 50)
_st = fhf.local_state(_scfg, _repo, _entry)
eq((_st["exists"], _st["done"]), (True, False), "第二片短了一截：在，但不算齐")

# 上一版的落点（没有类型那一层）下过的：换规则不该让它显示成没下过
shutil.rmtree(os.path.join(_shard, "incoming"), ignore_errors=True)
for _p in _parts:
    _write("Foo__Bar-GGUF/" + _p, 150)
_st = fhf.local_state(_scfg, _repo, _entry)
eq((_st["exists"], _st["done"], _st["size"]), (True, True, 300),
   "上一版形状（没有类型层）下的也认")

# 人手工把 incoming 里的挪到对的类型目录：清单还没登记，也不能显示成「未下载」
shutil.rmtree(os.path.join(_shard, "Foo__Bar-GGUF"), ignore_errors=True)
for _p in _parts:
    _write("vae/Foo__Bar-GGUF/" + _p, 150)
_st = fhf.local_state(_scfg, _repo, _entry)
eq((_st["exists"], _st["done"], _st["size"]), (True, True, 300),
   "人工归到 vae/ 之后也认得出（不用先改清单）")

_flat = tempfile.mkdtemp(prefix="freedl-flat-")
for _p in _parts:
    with open(os.path.join(_flat, _p), "wb") as fp:
        fp.write(b"x" * 150)
_st = fhf.local_state(_scfg, "Foo/Baz-GGUF", _entry, flat_root=_flat)
eq((_st["exists"], _st["done"]), (True, True), "新仓库还没归档：平铺在下载目录的那份认得出来")

# 归档处残缺、平铺处完整（升级前下过一回的场景）：该认平铺那份
_write("Foo__Qux-GGUF/" + _parts[0], 100)
_st = fhf.local_state(_scfg, "Foo/Qux-GGUF", _entry, flat_root=_flat)
eq((_st["exists"], _st["done"], _st["size"]), (True, True, 300),
   "归档处残缺、平铺处完整：取更全的那份")

shutil.rmtree(_shard, ignore_errors=True)
shutil.rmtree(_flat, ignore_errors=True)

print("— 类型落位（清单说了算，不靠猜）—")
_mdir = tempfile.mkdtemp(prefix="freedl-manifest-")
_mpath = os.path.join(_mdir, "models.manifest.json")
with open(_mpath, "w", encoding="utf-8") as fp:
    json.dump({"models": [
        {"match": "_vae", "kind": "vae"},                  # 限制性强的写在前面
        {"match": "bar-gguf", "kind": "diffusion_models"},
        {"match": "写歪了也要能跳过", "kind": "不存在的类型"},
        {"kind": "loras"},                                 # 没有 match 的条目忽略
    ]}, fp, ensure_ascii=False)
fhf._manifest_cache.clear()
_mcfg = {"hf_auto_dir": True, "hf_dir": _mdir, "models_manifest": _mpath}

eq(fhf.kind_of(_mcfg, "Foo/Bar-GGUF", "x.gguf"), "diffusion_models", "清单命中就按清单落")
eq(fhf.kind_of(_mcfg, "Foo/H3", "minimax_h3_image_vae_fp16.safetensors"), "vae",
   "先命中先赢：vae 不会被主模型那条抢走")
eq(fhf.kind_of(_mcfg, "Foo/Unknown", "mystery.gguf"), "incoming", "清单没写的一律 incoming")
eq(len(fhf.load_manifest(_mcfg)), 2, "写歪的、没 match 的条目跳过，不拖累别的")
eq(os.path.relpath(fhf.local_dest(_mcfg, "Foo/Bar-GGUF", "x.gguf"), _mdir).replace("\\", "/"),
   os.path.join("diffusion_models", "Foo__Bar-GGUF", "x.gguf").replace("\\", "/"),
   "落点是 <根>/<类型>/<作者__仓库>/<原路径>")
shutil.rmtree(_mdir, ignore_errors=True)
fhf._manifest_cache.clear()

print("— 数据目录只认 job 那一份规则（db 不许自己算） —")
# 病根现场：13g 修了 job 的落点，db 还是模块级常量、只认 FREEDL_DATA。
# 从 app 目录起服务，库就落到 app/freedl.db——任务历史读成空的，看着像「历史全没了」，
# 打包成 exe 后更是把数据写进程序目录。这里钉住「落点跟 job 走」。
_fdb = _load("freedl_db", os.path.join(fd.INNER_APP, "db.py"))
eq(os.path.abspath(_fdb.db_path()), os.path.join(os.path.abspath(fd.INNER_DATA), "freedl.db"),
   "db_path() 落在 data/freedl，不落到 app 目录")
eq(os.path.dirname(os.path.abspath(_fdb.history_json())),
   os.path.dirname(os.path.abspath(_fdb.db_path())), "history.json 跟库同一处")
ok(not os.path.isfile(os.path.join(fd.INNER_APP, "freedl.db")),
   "app 目录下没有旁支库（那是落点漂了才会出现的东西）")

print("— 归位：移文件 + 写清单，两件事一次做完 —")
_sh = tempfile.mkdtemp(prefix="freedl-assign-")
_mp2 = os.path.join(_sh, "models.manifest.json")
_acfg = {"hf_auto_dir": True, "hf_dir": _sh, "models_manifest": _mp2}


def _put(rel, n):
    p = os.path.join(_sh, *rel.split("/"))
    os.makedirs(os.path.dirname(p), exist_ok=True)
    with open(p, "wb") as fp:
        fp.write(b"y" * n)
    return p


_put("incoming/Foo__Bar-GGUF/m-00001-of-00002.gguf", 60)
_put("incoming/Foo__Bar-GGUF/m-00002-of-00002.gguf", 40)
_r = fhf.assign_repo(_acfg, "Foo/Bar-GGUF", "vae")
eq(_r["ok"], True, "归到 vae：成功")
eq(sorted(_r["moved"]), ["m-00001-of-00002.gguf", "m-00002-of-00002.gguf"], "两个文件都挪了")
ok(os.path.isfile(os.path.join(_sh, "vae", "Foo__Bar-GGUF", "m-00001-of-00002.gguf")), "文件真到了 vae/")
ok(not os.path.isdir(os.path.join(_sh, "incoming", "Foo__Bar-GGUF")), "暂存区的空壳清掉了")
eq(_r["manifest"], "added", "清单里新长了一条")
_man = json.load(open(_mp2, encoding="utf-8"))
eq([x["kind"] for x in _man["models"] if x["match"] == "foo/bar-gguf"], ["vae"], "清单记的是仓库全名小写")
_st = fhf.local_state(_acfg, "Foo/Bar-GGUF", {"path": "m", "size": 100,
                                              "parts": ["m-00001-of-00002.gguf", "m-00002-of-00002.gguf"]})
eq((_st["exists"], _st["done"], _st["kind"]), (True, True, "vae"), "归完立刻认得出，且类型跟着清单走")

# 同一个仓库改归到别处：清单是「改一条」不是「再加一条」，否则越点越长
_r2 = fhf.assign_repo(_acfg, "Foo/Bar-GGUF", "loras")
eq(_r2["ok"], True, "再归到 loras：成功")
eq(_r2["manifest"], "updated", "清单是更新不是追加")
_man2 = json.load(open(_mp2, encoding="utf-8"))
eq(len([x for x in _man2["models"] if x["match"] == "foo/bar-gguf"]), 1, "同一仓库只有一条")

# 类型给错是人的错，不是程序该猜的：直接拒
eq(fhf.assign_repo(_acfg, "Foo/Bar-GGUF", "瞎写的类型").get("ok"), False, "不存在的类型拒绝")
eq(fhf.assign_repo({}, "Foo/Bar-GGUF", "vae").get("ok"), False, "没配模型根拒绝")
eq(fhf.assign_repo(_acfg, "No/Such", "vae").get("ok"), False, "暂存区没有这份仓库拒绝")

# 目标处已有同名文件：不覆盖，报出来交给人判断
_put("incoming/Foo__Qux-GGUF/x.gguf", 10)
_put("vae/Foo__Qux-GGUF/x.gguf", 999)
_r3 = fhf.assign_repo(_acfg, "Foo/Qux-GGUF", "vae")
eq(_r3["ok"], False, "一个都没挪成：不报成功")
eq(_r3["skipped"], ["x.gguf"], "点名说是同名没覆盖")
eq(os.path.getsize(os.path.join(_sh, "vae", "Foo__Qux-GGUF", "x.gguf")), 999, "原有文件没被覆盖")

# 排版是硬要求：清单要进库、要人 review。归一次位就整份重排，以后没人看得懂 diff。
_reald = os.path.join(str(shellcfg.ROOT), "config", "models.manifest.json")
_dcopy = os.path.join(_sh, "manifest-roundtrip.json")
shutil.copyfile(_reald, _dcopy)
ok(fhf._dump_manifest(json.load(open(_dcopy, encoding="utf-8"))).encode("utf-8")
   == open(_dcopy, "rb").read(), "原样读进来再写出去，字节不变（排版不会被改写）")

shutil.rmtree(_sh, ignore_errors=True)
fhf._manifest_cache.clear()

# S10-6：后端是壳拉起的独立进程，两条都只在「真起过一次进程」时才暴露，
# 所以钉成静态断言——错了不会报错，只会留一张浏览器页 + 一个孤儿进程占 18787。
from core import freedl as _fd                                         # noqa: E402

_cmd = _fd._server_cmd()
ok("--no-browser" in _cmd, "壳拉起的后端带 --no-browser（不然会自己弹一张 Edge）")
ok(callable(getattr(_fd, "stop", None)), "core.freedl 有 stop()：退出时能收掉后端")
_mw = open(os.path.join(ROOT, "ui", "shell", "main_window.py"), encoding="utf-8").read()
ok("_freedl.stop()" in _mw, "关闭主窗时会调 freedl.stop()（否则 Halm 关了、下载器还在跑）")

print("\nFreeDL 内置结构测试 %d/%d" % (N[1], N[0]))
sys.exit(0 if N[1] == N[0] else 1)
