"""模型来源可扩展（S7m-2c-9）：别的盘上的模型也能摆进来用。

验六件事：
    1. `roots()`：`models_dir` 永远是第一根，`model_roots` 排后面且去重、去空、
       带空格的路径不被切碎；
    2. `scan()`：限深、跳过 downloads/cache 这类目录、**多分片折叠成一项**（只留第一片、
       记下总片数）、按根的顺序再按名字排；
    3. `resolve()`：绝对路径直通 → 全名 → 不带后缀的 stem → 片段唯一命中 →
       片段多命中时先排旁挂件（mmproj/vae/lora…）再取最大的 → 认不出原样返回；
    4. `brief()` / `_fmt_size()`：给界面用的那一行；
    5. `type=="model"` 这一项能过 `params` 的校验与拼装，`build_args` 里 arg 和值成对；
    6. 真件：`EngineProcess._values()` 把存着的短名换成真路径（起进程时唯一会做的事），
       且 `EngineHost._roots_for` 的优先级是 显式 roots > 显式 models > 配置。
"""
import os
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from core.infra.engine import models as md            # noqa: E402
from core.infra.engine import params as pm            # noqa: E402
from core.infra.engine.host import EngineHost         # noqa: E402
from core.infra.engine.manifest import load as load_mf  # noqa: E402
from core.infra.engine.registry import Registry       # noqa: E402
from core.infra.engine.runtime import EngineProcess   # noqa: E402

checks = []


def chk(name, ok, detail=""):
    checks.append(bool(ok))
    print(("  OK  " if ok else "  FAIL") + f" {name}" + (f" — {detail}" if detail else ""))


TMP = Path(tempfile.mkdtemp(prefix="halm_models_"))
A = TMP / "rootA"
B = TMP / "root B"
(A / "系列" / "版本").mkdir(parents=True)
(B / "子").mkdir(parents=True)


def touch(p: Path, mb: int = 1) -> Path:
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_bytes(b"\0" * (mb * 1024 * 1024))
    return p


# ---- 1. roots ----
print("— 认哪几个目录 —")
_SHARD1 = touch(A / "系列" / "版本" / "Big-00001-of-00002.gguf", 2)
_SHARD2 = touch(A / "系列" / "版本" / "Big-00002-of-00002.gguf", 2)
_SMALL = touch(A / "小模型.gguf", 1)
_FLUX = touch(B / "子" / "flux1-fill-dev.safetensors", 3)
_MMPROJ = touch(A / "系列" / "版本" / "mmproj-Big.gguf", 1)
_JUNK = touch(A / "downloads" / "下到一半.gguf", 1)
_DEEP = touch(A / "1" / "2" / "3" / "4" / "太深.gguf", 1)

cfg = {"models_dir": str(A), "model_roots": [str(A), str(B), "  ", ""], "extra_roots": []}
rs = md.roots(cfg)
chk("models_dir 是第一根", str(rs[0]) == str(A), rs)
chk("model_roots 里重复的、空的都不要", [str(r) for r in rs] == [str(A), str(B)], rs)
chk("没给 cfg 也能读（读的是真配置）", isinstance(md.roots(), list) and len(md.roots()) >= 1)

# ---- 2. scan ----
print()
print("— 扫出来什么 —")
got = md.scan(rs)
names = [m["stem"] for m in got]
chk("多分片只列一行", names.count("Big") == 1, names)
_first = next(m for m in got if m["stem"] == "Big")
chk("留的是第一片", _first["path"].endswith("00001-of-00002.gguf"), _first["path"])
chk("记着总片数", _first["shards"] == 2, _first["shards"])
chk("分片大小是这一片的大小（不是两片相加）",
    1_900_000 < _first["size"] < 2_200_000, _first["size"])
chk("downloads 里的半截不扫", all("下到一半" not in m["name"] for m in got), names)
chk("太深的不扫（默认挖三层）", all("太深" not in m["name"] for m in got), names)
chk("旁挂件照扫（mmproj 是给人看的，解析时才排）",
    any(m["stem"] == "mmproj-Big" for m in got), names)
chk("换根后带空格的目录也认", str(next(m for m in got if m["stem"] == "flux1-fill-dev")["root"])
    == str(B), [m["root"] for m in got])
_order = [(m["root_i"], m["stem"]) for m in got]
chk("按根序、再按名字排", _order == sorted(_order), _order)
chk("条目字段齐", set(got[0]) >= {"path", "name", "stem", "size", "size_text", "root",
                                 "root_i", "folder", "shards"}, sorted(got[0]))
chk("size_text 是人话（带单位）", any(u in got[0]["size_text"] for u in ("KB", "MB", "GB")),
    got[0]["size_text"])

# ---- 3. resolve ----
print()
print("— 把名字变成路径 —")
chk("绝对路径直通", md.resolve(str(_SMALL), rs) == str(_SMALL))
chk("全名命中", md.resolve("小模型.gguf", rs) == str(_SMALL), md.resolve("小模型.gguf", rs))
chk("不带后缀的名字也命中", md.resolve("小模型", rs) == str(_SMALL))
chk("片段命中第一片", md.resolve("Big-00001", rs) == str(_SHARD1))
chk("给了第二片也纠回第一片（llama 只吃第一片）",
    md.resolve("Big-00002-of-00002.gguf", rs) == str(_SHARD1), md.resolve("Big-00002", rs))
chk("片段多命中时排掉旁挂件、取大的",
    md.resolve("Big", rs) == str(_SHARD1), md.resolve("Big", rs))
chk("mmproj 自己点名还是要它",
    md.resolve("mmproj-Big", rs) == str(_MMPROJ), md.resolve("mmproj-Big", rs))
chk("认不出就原样还回来", md.resolve("没有这个模型.gguf", rs) == "没有这个模型.gguf")
chk("空值还给空", md.resolve("", rs) == "")

# ---- 4. brief / 大小 ----
print()
print("— 给界面的那一行 —")
_b = md.brief(str(_SMALL))
chk("brief 有名字与大小", _b.get("stem") == "小模型" and _b.get("size_text"), _b)
chk("_fmt_size 三档",
    md._fmt_size(1024) == "1.0 KB" and md._fmt_size(1024 ** 2) == "1.0 MB"
    and md._fmt_size(3 * 1024 ** 3) == "3.0 GB",
    [md._fmt_size(1024), md._fmt_size(1024 ** 2), md._fmt_size(3 * 1024 ** 3)])

# ---- 5. params 里的 model 类型 ----
print()
print("— 参数里的一项 —")
_p = pm.parse([{"key": "model", "label": "模型", "type": "model", "arg": "-m",
                "default": "小模型.gguf"}], owner="demo")
chk("model 类型能过校验", _p[0].type == "model" and _p[0].arg == "-m")
chk("脏值 coerce 成字符串", pm.coerce(_p[0], 123) == "123", pm.coerce(_p[0], 123))
chk("空值不拼（让清单默认兜着）",
    pm.build_args(_p, {"model": ""}, ["--host", "x"]) == ["--host", "x"],
    pm.build_args(_p, {"model": ""}, ["--host", "x"]))
chk("有值就成对拼", pm.build_args(_p, {"model": "a.gguf"}, []) == ["-m", "a.gguf"],
    pm.build_args(_p, {"model": "a.gguf"}, []))

# ---- 6. 真件：起进程前把短名换成真路径 ----
print()
print("— 起进程前那一刻 —")
# #52：清单不再预设模型名（原来默认值是作者机那个 Qwen4 无审查权重），所以这里
# 换成「自己的假模型目录」来验关键时刻的行为：没选模型就点启动时，要自动落到
# 扫到的第一个，而不是拼出没有 -m 的命令行。
_real = ROOT / "core" / "infra" / "engine" / "manifests" / "llama-server.json"
_M = TMP / "起进程"
_M.mkdir(parents=True, exist_ok=True)
(_M / "demo-model.gguf").write_bytes(b"GGUF")
_mf = load_mf(_real, root=ROOT, models=str(_M))
reg = Registry(ROOT / "core" / "infra" / "engine" / "manifests").load(root=ROOT, models=str(_M))
e = reg.get("llama-server")
proc = EngineProcess(e, roots=[_M])       # 不给 manager、不给 values：全走清单默认
_vals = proc._values()
chk("清单没预设模型时，自动用扫到的第一个",
    _vals.get("model") == str(_M / "demo-model.gguf"), _vals.get("model"))
chk("那条路径真的在盘上", os.path.isfile(_vals.get("model") or ""), _vals.get("model"))
chk("命令里因此有 -m（不会拼出一条没有模型的启动命令）",
    "-m" in (proc.command() or []) or proc.command() is None, proc.command())

proc2 = EngineProcess(e, roots=[_M], values={"model": "demo-model"})
_v2 = proc2._values()
chk("换一个短名也认得出来（demo-model）",
    "demo-model" in (_v2.get("model") or "") and os.path.isfile(_v2.get("model") or ""),
    _v2.get("model"))
chk("存的仍是短名、只是拼命令行时换（values 没被改）",
    proc2.values.get("model") == "demo-model", proc2.values)

_empty = TMP / "空目录"
_empty.mkdir(exist_ok=True)
proc3 = EngineProcess(e, roots=[_empty])
chk("一个模型都没扫到时保持空（由界面说「还没检测到模型」）",
    not (proc3._values().get("model") or ""), proc3._values().get("model"))

chk("roots 优先：显式给了就用给的",
    EngineHost._roots_for(None, [TMP / "x"]) == [TMP / "x"],
    EngineHost._roots_for(None, [TMP / "x"]))
chk("只给 models 时它就是唯一根",
    EngineHost._roots_for(str(TMP / "y"), None) == [TMP / "y"])
chk("都没给就读配置（首根是 models_dir）",
    str(EngineHost._roots_for(None, None)[0]) == str(Path(
        md.roots()[0])))

# ---- 7. 按引擎类型筛后缀（2c-11） ----
print()
print("— 按引擎类型筛后缀 —")
chk("llm 只吃 .gguf", md.suffixes_for("llm") == (".gguf",), md.suffixes_for("llm"))
chk("image 认得 safetensors", ".safetensors" in (md.suffixes_for("image") or ()),
    md.suffixes_for("image"))
chk("没登记的类型不筛（None）", md.suffixes_for("other") is None, md.suffixes_for("other"))
chk("大小写/空格不影响", md.suffixes_for(" LLM ") == (".gguf",), md.suffixes_for(" LLM "))
_llm = md.scan([A, B], suffixes=md.suffixes_for("llm"))
_img = md.scan([A, B], suffixes=md.suffixes_for("image"))
_all = md.scan([A, B])
chk("llm 那台的下拉里没有 safetensors",
    not any(x["name"].lower().endswith(".safetensors") for x in _llm),
    [x["name"] for x in _llm])
chk("image 那台的下拉里有那份 flux",
    any(x["name"].endswith("flux1-fill-dev.safetensors") for x in _img),
    [x["name"] for x in _img])
chk("不给 suffixes 时还是全收", len(_all) > len(_llm), f"全 {len(_all)} / llm {len(_llm)}")

print()
if not all(checks):
    print(f"有失败（{checks.count(False)} 个）")
    raise SystemExit(1)
print(f"全绿：{len(checks)} 项")
