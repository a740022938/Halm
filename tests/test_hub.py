"""手填仓库下模型（#55）：只考能断言的纯逻辑，网络一律打桩。

#52 把预设清空之后，新机器「装完引擎没模型可跑」；这一层补的是「说得出仓库名
就能拿到」那条腿。这里守四件事：
1. 粘进来的各种地址都能收成 `user/repo`（人在浏览器地址栏里是整条地址）；
2. 问不到仓库时说清是「没这个仓库」还是「网络出不去」，不许糊成一句；
3. 只收权重后缀，别的（.md / .json / .gitattributes）不许出现在列表里；
4. 落点只按后缀分两档（gguf → llm/，其余 → diffusion_models/），并且一定在
   `models_dir` 底下——**绝不往壳根或配置目录写**。
"""
from __future__ import annotations

import os
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from core.infra.engine import hub                        # noqa: E402

PASS = FAIL = 0


def ok(cond, what, detail=None):
    global PASS, FAIL
    if cond:
        PASS += 1
        print(f"  ok   {what}")
    else:
        FAIL += 1
        print(f"  FAIL {what}" + (f" — {detail}" if detail is not None else ""))


print("— 1. 粘进来的东西都收成 user/repo —")
CASES = [
    ("Qwen/Qwen2.5-7B-Instruct-GGUF", "Qwen/Qwen2.5-7B-Instruct-GGUF"),
    ("  unsloth/Qwen3-8B-GGUF  ", "unsloth/Qwen3-8B-GGUF"),
    ("https://huggingface.co/unsloth/Qwen3-8B-GGUF", "unsloth/Qwen3-8B-GGUF"),
    ("https://hf-mirror.com/bartowski/Llama-3.1-8B-Instruct-GGUF/tree/main",
     "bartowski/Llama-3.1-8B-Instruct-GGUF"),
    ("https://huggingface.co/unsloth/Qwen3-8B-GGUF/blob/main/x.gguf",
     "unsloth/Qwen3-8B-GGUF"),
    ("https://www.modelscope.cn/models/x/y", "x/y"),
]
for raw, want in CASES:
    got = hub.clean_repo(raw)
    ok(got == want, f"「{raw[:46]}」→ {want}", got)
ok(hub.clean_repo("") == "", "空串 → 空（让调用方去报错）")
ok(hub.clean_repo("只有一段") == "", "只有一个词不算仓库名")

print("— 2. 问不到仓库：两种原因分开说 —")
_orig = hub._get_json


def _boom(url, timeout=20.0):
    raise OSError("网络出不去")


hub._get_json = _boom
try:
    hub.list_files("a/b")
    ok(False, "网络全断时该抛 HubError")
except hub.HubError as e:
    msg = str(e)
    ok("问不到这个仓库" in msg, "抛的是 HubError，且说「问不到这个仓库」", msg)
    ok(msg.count("网络出不去") >= 2, "两条腿各自的原因都列出来（镜像 + 官方）", msg)

hub._get_json = lambda url, timeout=20.0: {"siblings": [{"rfilename": "readme.md"}]}
try:
    hub.list_files("a/b")
    ok(False, "仓库里没有权重时该抛 HubError")
except hub.HubError as e:
    ok("没有可用的权重文件" in str(e), "说的是「没有可用的权重文件」而不是「问不到」", str(e))

try:
    hub.list_files("   ")
    ok(False, "仓库名不成立时该抛")
except hub.HubError as e:
    ok("作者/仓库" in str(e), "仓库名写错时给一条能照抄的例子", str(e))

print("— 3. 只收权重后缀，带 size 与 sha256 —")
PACK = {"siblings": [
    {"rfilename": "README.md", "size": 100},
    {"rfilename": ".gitattributes", "size": 10},
    {"rfilename": "Qwen3-8B-Q4_K_M.gguf", "size": 4_900_000_000,
     "lfs": {"sha256": "aa" * 32, "size": 4_900_000_000}},
    {"rfilename": "Qwen3-8B-Q8_0.gguf", "size": 8_100_000_000,
     "lfs": {"sha256": "bb" * 32}},
    {"rfilename": "config.json", "size": 900},
]}
hub._get_json = lambda url, timeout=20.0: PACK
rows = hub.list_files("unsloth/Qwen3-8B-GGUF")
names = [r["name"] for r in rows]
ok(len(rows) == 2, "两份 gguf 都被收下，md/json/gitattributes 被滤掉", names)
ok(all(n.endswith(".gguf") for n in names), "收下的全是 gguf", names)
ok(names == sorted(names, key=str.lower), "按名字排序（体积大的不一定排前面，但顺序稳定）", names)
q4 = [r for r in rows if "Q4_K_M" in r["name"]][0]
ok(q4["size"] == 4_900_000_000, "size 取真值", q4["size"])
ok(q4["sha256"] == "aa" * 32, "sha256 从 lfs 里取（下完照它校验）", q4["sha256"][:8])
ok(q4["size_text"].endswith("GB"), "人看的体积是 GB 档", q4["size_text"])
hub._get_json = _orig

print("— 4. 下载地址：ModelScope 在前、镜像居中、官方兜底 —")
us = hub.urls("unsloth/Qwen3-8B-GGUF", "Qwen3-8B-Q4_K_M.gguf")
ok(len(us) == 3, "三条腿", us)
ok(us[0].startswith("https://modelscope.cn/"), "ModelScope 先走（国内快）", us[0])
ok(us[1].startswith("https://hf-mirror.com/"), "hf-mirror 居中", us[1])
ok(us[2].startswith("https://huggingface.co/"), "官方兜底", us[2])
ok("unsloth/Qwen3-8B-GGUF/resolve/master/Qwen3-8B-Q4_K_M.gguf" in us[0],
   "ModelScope 地址拼对了（models/repo/resolve/master/file）", us[0])
ok("unsloth/Qwen3-8B-GGUF/resolve/main/Qwen3-8B-Q4_K_M.gguf" in us[1],
   "hf-mirror 地址拼对了（repo/resolve/main/file）", us[1])
ok(hub.urls("https://huggingface.co/unsloth/x-GGUF", "a.gguf")[0].count("https://") == 1,
   "粘整条地址进来也不会拼出双 https")

print("— 5. 落点：只按后缀分两档，都在 models_dir 底下 —")
with tempfile.TemporaryDirectory() as td:
    cfg = {"models_dir": td}
    g = hub.dest("Qwen3-8B-Q4_K_M.gguf", cfg)
    ok(g == Path(td) / "llm" / "Qwen3-8B-Q4_K_M.gguf", "gguf → models/llm/", str(g))
    s = hub.dest("sub/dir/model.safetensors", cfg)
    ok(s == Path(td) / "diffusion_models" / "model.safetensors",
       "safetensors → models/diffusion_models/（子目录不跟进去，只认文件名）", str(s))
    ok(str(g).startswith(td) and str(s).startswith(td),
       "两个落点都在这台的 models_dir 底下（不往壳里写）")

print("— 6. 目录建不出来时老实说，不往上抛 —")
bad = {"models_dir": os.path.join(tempfile.gettempdir(), "halm-hub-probe",
                                  "x" * 300)}
ok_, detail = hub.pull("a/b", "c.gguf", bad)
ok(ok_ is False, "建不出目录时返回 False（不抛给界面线程）", detail)
ok("模型目录" in detail, "说的是模型目录的问题", detail)

print()
if FAIL:
    print(f"有失败（{FAIL} 个）")
    raise SystemExit(1)
print(f"全绿：{PASS} 项")
