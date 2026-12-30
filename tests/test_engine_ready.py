"""引擎就位自检（S7m-2c-13n）：引擎装了 ≠ 能干活。

验八件事：
    1. `looks_like_file()`：认得 .gguf/.safetensors 这些后缀，带空格/空值不认；
    2. `wanted()`：type=model 的、key 叫 vae/llm 的、默认值本身就长得像文件的，都收；
       同一个值挂两处只留一条；没填默认值的（让人现场选）不算缺；
    3. 清单里没这台 → kind=manifest，说「清单里没有」而不是「没装」；
    4. 装了、exe 在、模型全在 → ok=True；
    5. 去掉一个模型 → kind=models，`missing_text` 点名到标签和文件名；
    6. 只有版本目录、没指针（或者指针指了个不在的 exe）→ kind=engine，
       文案是「解压不完整」，不是「没装」；
    7. 环境型（binary 空 + runtime）缺环境 → 说「运行环境还没装」，
       **不许**拿版本目录的 exe 去判，说出「解压不完整」这种错话；
    8. 空表会自动读一遍清单（`REGISTRY` 是空壳，调用方不一定先 load 过）。
"""
import json
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from core.infra.engine import ready as rd                          # noqa: E402
from core.infra.engine.manager import EngineManager                # noqa: E402
from core.infra.engine.registry import Registry                    # noqa: E402

checks = []


def chk(name, ok, detail=""):
    checks.append(bool(ok))
    print(("  OK  " if ok else "  FAIL") + f" {name}" + (f" — {detail}" if detail else ""))


TMP = Path(tempfile.mkdtemp(prefix="halm_ready_"))
MODELS = TMP / "models"
ENS = TMP / "engines"
MANS = TMP / "manifests"
for d in (MODELS, ENS, MANS):
    d.mkdir(parents=True, exist_ok=True)


def touch(p: Path, kb: int = 8) -> Path:
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_bytes(b"\0" * (kb * 1024))
    return p


def write_manifest(name: str, body: dict) -> None:
    (MANS / f"{name}.json").write_text(json.dumps(body, ensure_ascii=False), encoding="utf-8")


# ---- 1. looks_like_file ----
print("— 什么算「一个模型文件」 —")
chk("认 .gguf", rd.looks_like_file("a.gguf"))
chk("认 .safetensors", rd.looks_like_file("vae.safetensors"))
chk("大写后缀也认", rd.looks_like_file("X.SafeTensors"))
chk("数字不认", not rd.looks_like_file(4))
chk("一句话不认", not rd.looks_like_file("木桌上的一颗红苹果"))
chk("空不认", not rd.looks_like_file(""))
chk("开关不认", not rd.looks_like_file("true"))

# ---- 2. wanted ----
print("— 这台引擎要哪些文件 —")
MODEL = touch(MODELS / "h3.gguf", 16)
VAE = touch(MODELS / "h3-vae.safetensors", 4)
LLM = touch(MODELS / "qwen.gguf", 8)
MF = {
    "name": "fake", "label": "假引擎", "kind": "image", "binary": "fake-server.exe",
    "port": 8899, "args": ["--listen"], "stop": "kill",
    "params": [
        {"key": "steps", "label": "步数", "type": "int", "arg": "--steps", "default": 4},
        {"key": "model", "label": "主模型", "type": "model", "arg": "-m",
         "default": "h3.gguf"},
        {"key": "vae", "label": "VAE", "type": "text", "arg": "--vae",
         "default": str(VAE)},
        {"key": "llm", "label": "文本编码器", "type": "text", "arg": "--llm",
         "default": str(LLM)},
        {"key": "dup", "label": "同一个 VAE 又挂一次", "type": "text", "arg": "--vae2",
         "default": str(VAE)},
        {"key": "prompt", "label": "提示词", "type": "text", "arg": "--prompt", "default": ""},
    ],
}
write_manifest("fake", MF)
reg = Registry(MANS).load()
mf = reg.get("fake").manifest
want = rd.wanted(mf)
keys = [w["key"] for w in want]
chk("收下 model/vae/llm", keys == ["model", "vae", "llm"], str(keys))
chk("重复的值只留一条", "dup" not in keys)
chk("数字参数不算文件", "steps" not in keys)
chk("没填默认值时不算缺", "prompt" not in keys)

# ---- 3/4/5. 装没装、缺不缺 ----
print("— 三种失败各说各的话 —")
mgr = EngineManager(root=ENS)
cfg = {"models_dir": str(MODELS)}

r = rd.check("nosuch", mgr, reg, cfg)
chk("清单里没这台 → manifest", r["kind"] == "manifest", r["kind"])
chk("说「清单里没有」", "清单里没有" in r["why"], r["why"])

r = rd.check("fake", mgr, reg, cfg)
chk("还没装 → engine", r["kind"] == "engine", r["kind"])
chk("说「还没装引擎包」", "还没装引擎包" in r["why"], r["why"])

EXE = touch(ENS / "fake" / "v1-cuda12" / "fake-server.exe", 4)
mgr.activate("fake", "v1", "cuda12", "fake-server.exe")
r = rd.check("fake", mgr, reg, cfg)
chk("装了 + exe 在 + 模型全在 → ok", r["ok"], r["why"])
chk("files 是 3 条", len(r["files"]) == 3, str(len(r["files"])))
chk("engine.exe_ok", r["engine"]["exe_ok"] is True)
chk("engine.tag", r["engine"]["tag"] == "v1")

VAE.unlink()
r = rd.check("fake", mgr, reg, cfg)
chk("少一个模型 → models", r["kind"] == "models", r["kind"])
chk("点名字段与文件名", "VAE" in r["missing_text"] and "h3-vae.safetensors" in r["missing_text"],
    r["missing_text"])
chk("就位的是 2 条", len(r["files"]) - len(r["missing"]) == 2)
touch(VAE, 4)

EXE.unlink()
r = rd.check("fake", mgr, reg, cfg)
chk("exe 没了 → engine", r["kind"] == "engine", r["kind"])
chk("说「解压不完整」而不是「没装」", "解压不完整" in r["why"] and "还没装" not in r["why"], r["why"])
touch(EXE, 4)

# ---- 7. 环境型 ----
print("— 环境型（ComfyUI 那类）不许说错话 —")
MF_ENV = {"name": "envfake", "label": "环境假引擎", "kind": "image",
          "exe": "", "binary": "", "port": 8898, "args": [], "stop": "kill",
          "runtime": {"kind": "venv", "entry": "main.py", "pip": ["requests"]},
          "params": [{"key": "lowvram", "type": "bool", "arg": "--lowvram",
                      "default": False}]}
write_manifest("envfake", MF_ENV)
reg.load()
r = rd.check("envfake", mgr, reg, cfg)
chk("环境没装 → engine", r["kind"] == "engine", r["kind"])
chk("说「运行环境还没装」", "运行环境还没装" in r["why"], r["why"])
chk("没说「解压不完整」", "解压不完整" not in r["why"])
chk("env 标记为真", r["engine"]["env"] is True)
chk("没有文件型参数 → files 空", r["files"] == [])

# ---- 8. check_all 与空表自 load ----
print("— 一次问全部 —")
allr = rd.check_all(reg, mgr, cfg)
chk("两台都问到", len(allr) == 2, str(len(allr)))
chk("名字对得上", [x["name"] for x in allr] == ["envfake", "fake"],
    str([x["name"] for x in allr]))

empty = Registry(MANS)
chk("空表先读一遍再回答", rd.check("fake", mgr, empty, cfg)["ok"],
    str(empty.names()))

# ---- 收尾 ----
fails = checks.count(False)
print(f"\n{len(checks) - fails}/{len(checks)} 通过")
sys.exit(1 if fails else 0)
