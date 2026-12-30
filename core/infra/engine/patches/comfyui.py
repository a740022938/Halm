# -*- coding: utf-8 -*-
"""ComfyUI 引擎的源码补丁：装完依赖自动打，重装 / 升版后会重打。

打的是三处，每一处都是实测撞出来的（不是预防性改动）：

1. `custom_nodes/ComfyUI-GGUF/loader.py`
   FLUX.3 klein 的 gguf 是 sd.cpp 生态量化的，**不带 `general.architecture`**
   字段；节点此时会退回 `detect_arch` 去猜，而它的架构列表里连 `flux2` 都没有，
   直接抛「This model is not currently supported」。
   但键名 `content_mode_blocks.*` / `txt_mode_blocks.*` 就是 ComfyUI 自己
   `comfy/ldm/flux3` 的模块名，按名字认领即可。

2. `comfy/sd.py`
   认 Qwen3-VL 型号靠 `model.visual.deepstack_merger_list.0.norm.weight` 这个
   **视觉塔**的键；而 gguf 把视觉塔单独放进 mmproj，只加载语言部分时认不出来
   → 不走 flux3 那条 8 层 tap 分支 → 文本特征给 2560 维，模型要 20480 维，
   采样时炸在 `mat1 and mat2 shapes cannot be multiplied`。
   flux3 的编码器本来就只用语言部分，缺视觉塔时按 hidden 反推型号就够。

3. `extra_model_paths.yaml`
   引擎自带的 `models/` 是空的，权重住在别的盘。这份把那边挂进来，
   不复制、不动源目录。目录从 manifest 的 `model_root` 读。

每条都幂等：已改过就跳过，重复装、重复升版都不会叠加。
"""

from pathlib import Path
import os
import re

MARK_GGUF = 'sd.cpp 量化的 gguf 不带 general.architecture'
MARK_SD = '只带语言部分的 Qwen3-VL'
MARK_YAML = 'halm_ai_models:'
MARK_MINIMAX = 'arch_str = "minimax"'
MARK_TEXT = 'H3 的 Qwen3-VL-32B 编码器也是无 arch 的 gguf'
MARK_VISUAL = 'sd.cpp 导出的视觉塔 patch_embed 把 out×in 折成了一维'
MARK_PDD = 'sd.cpp 量化 H3 时把 config 元数据整个丢了'
MARK_CONV3D = 'GGUF 只接了 Conv2d，H3 视觉塔的 Conv3d 落到普通 Module'

GGUF_OLD = '''    if arch_str in [None, "pig", "cow"]:
        if is_text_model:
            raise ValueError(f"This gguf file is incompatible with llama.cpp!\\nConsider using safetensors or a compatible gguf file\\n({path})")
        compat = "sd.cpp" if arch_str is None else arch_str
        # import here to avoid changes to convert.py breaking regular models
        from .tools.convert import detect_arch
        try:
            arch_str = detect_arch(set(val[0] for val in tensors)).arch
        except Exception as e:
            raise ValueError(f"This model is not currently supported - ({e})")'''

GGUF_NEW = '''    if arch_str in [None, "pig", "cow"]:
        names = set(val[0] for val in tensors)
        if is_text_model:
            # ''' + MARK_TEXT + '''，
            # 但键名是完整的 Qwen3-VL（model.embed_tokens + model.layers.*），
            # 按名字认成 qwen3vl 即可，不必让 llama.cpp 那条路判死。
            if "model.embed_tokens.weight" in names and any(
                    n.startswith("model.layers.") for n in names):
                arch_str = "qwen3vl"
            else:
                raise ValueError(f"This gguf file is incompatible with llama.cpp!\\nConsider using safetensors or a compatible gguf file\\n({path})")
        else:
            compat = "sd.cpp" if arch_str is None else arch_str
            # ''' + MARK_GGUF + '''，
            # 但键名就是 ComfyUI 自己对应模型的模块名，直接认领，
            # 不必让 detect_arch 去猜（它的 arch_list 里没有这几个）。
            # minimax 用 video_patch_proj / token_refiner + blocks 一起认，避免误伤别的家。
            if any(n.startswith("video_patch_proj.") for n in names) or (
                    any(n.startswith("token_refiner.") for n in names)
                    and any(n.startswith("blocks.") for n in names)):
                arch_str = "minimax"
            elif any(n.startswith(("content_mode_blocks.", "txt_mode_blocks.")) for n in names):
                arch_str = "flux3"
            elif any(n.startswith("double_blocks.") for n in names) and any(
                    n.startswith("single_blocks.") for n in names):
                arch_str = "flux2"
            else:
                # import here to avoid changes to convert.py breaking regular models
                from .tools.convert import detect_arch
                try:
                    arch_str = detect_arch(names).arch
                except Exception as e:
                    raise ValueError(f"This model is not currently supported - ({e})")'''

SD_OLD = '''    if "model.visual.deepstack_merger_list.0.norm.weight" in sd:  # DeepStack is unique to Qwen3-VL
        return {2048: TEModel.QWEN3VL_2B, 2560: TEModel.QWEN3VL_4B}.get(sd["model.visual.merger.linear_fc2.weight"].shape[0], TEModel.QWEN3VL_8B)'''

SD_NEW = SD_OLD + '''
    if "model.embed_tokens.weight" in sd and "model.layers.0.self_attn.q_norm.weight" in sd \\
            and not any(k.startswith("model.visual.") for k in sd):
        # ''' + MARK_SD + '''（gguf 把视觉塔单独放进 mmproj，这里没一起加载）。
        # flux3 的编码器本来就只用语言部分做 8 层 tap，用 hidden 反推型号即可。
        _h = sd["model.embed_tokens.weight"].shape[1]
        if _h == 2560:
            return TEModel.QWEN3VL_4B
        if _h == 2048:
            return TEModel.QWEN3VL_2B
        if _h == 4096:
            return TEModel.QWEN3VL_8B'''


def _sub(path: Path, old: str, new: str, mark: str, label: str, log) -> str:
    """把 old 换成 new；已经打过的、源码变了换不动的，都如实说，不硬改。"""
    if not path.is_file():
        log("  · %s：文件不在（%s），跳过" % (label, path))
        return "缺文件"
    text = path.read_text(encoding="utf-8")
    if mark in text:
        log("  · %s：已打过" % label)
        return "已打过"
    if old not in text:
        log("  · %s：源码已变，这段对不上（升级过？），没动它" % label)
        return "对不上"
    path.write_text(text.replace(old, new, 1), encoding="utf-8")
    log("  · %s：已打上" % label)
    return "已打上"


def _gguf(home: Path, log) -> str:
    f = home / "src/ComfyUI/custom_nodes/ComfyUI-GGUF/loader.py"
    if f.is_file():
        s = f.read_text(encoding="utf-8")
        head = 'IMG_ARCH_LIST = {"flux", '
        already = '"flux2", "flux3", "minimax", '
        if '"minimax"' in s:
            pass
        elif head + already in s:
            pass
        elif head + '"flux2", "flux3", ' in s:
            # 早先那版只加了 flux2/flux3，这回补 minimax
            s = s.replace(head + '"flux2", "flux3", ', head + already, 1)
            f.write_text(s, encoding="utf-8")
            log("  · GGUF 架构白名单：已补 minimax")
        elif head in s:
            s = s.replace(head, head + already, 1)
            f.write_text(s, encoding="utf-8")
            log("  · GGUF 架构白名单：已加 flux2 / flux3 / minimax")
    return _sub(f, GGUF_OLD, GGUF_NEW, MARK_GGUF, "GGUF 按键名认领架构", log)


def _sd(home: Path, log) -> str:
    return _sub(home / "src/ComfyUI/comfy/sd.py", SD_OLD, SD_NEW, MARK_SD,
                "Qwen3-VL 语言-only 也能认型号", log)


VIS_OLD = '''def gguf_clip_loader(path):
    sd, extra = gguf_sd_loader(path, is_text_model=True)
    arch = extra.get("arch_str", None)'''

VIS_NEW = '''def gguf_clip_loader(path):
    sd, extra = gguf_sd_loader(path, is_text_model=True)
    # ''' + MARK_VISUAL + '''，
    # 而 ComfyUI 的 MiniMaxQwen3VL 要 (out, in, time, kh, kw)。
    # 这个键是 BF16 的 GGMLTensor，字节视图 numel 是元素数的两倍，不能直接 reshape；
    # 但 dequantize_tensor 收尾是 blocks.reshape(tensor_shape)，所以只改逻辑形状声明。
    _w = sd.get("visual.patch_embed.proj.weight")
    if _w is not None and _w.ndim == 4 and _w.shape[0] % 3 == 0:
        _o, _i, _kh, _kw = _w.shape
        _w.tensor_shape = torch.Size((_o // 3, 3, _i, _kh, _kw))
    arch = extra.get("arch_str", None)'''


def _visual(home: Path, log) -> str:
    return _sub(home / "src/ComfyUI/custom_nodes/ComfyUI-GGUF/loader.py",
                VIS_OLD, VIS_NEW, MARK_VISUAL, "H3 视觉塔 patch_embed 拆维", log)


PDD_OLD = '''        kwargs = {}
        valid_params = inspect.signature(comfy.sd.load_diffusion_model_state_dict).parameters
        if "metadata" in valid_params:
            kwargs["metadata"] = extra.get("metadata", {})'''

PDD_NEW = '''        kwargs = {}
        valid_params = inspect.signature(comfy.sd.load_diffusion_model_state_dict).parameters
        if "metadata" in valid_params:
            kwargs["metadata"] = extra.get("metadata", {})
            # ''' + MARK_PDD + '''，而 H3 的 MiniMaxH3ImageModel
            # 要 pdd_steps / pdd_sigmas 才建得起来。只在两个 H3 image 特征键都在、
            # 且确实没有 config 时补一份：pdd_steps=6 由 final_layer.video_out
            # 的 576 // (4*6) = 24 通道反推；pdd_sigmas 必须从 1 递减到 0
            # （final_layer 的 _pdd_head 按 grid[k]-grid[k+1] 算权重，升序会全负→出全黑图），
            # 七点均分（Image 不走 flow shift）。
            if (not kwargs["metadata"].get("config")
                    and "video_patch_proj.weight" in sd
                    and "condition_proj.weight" in sd
                    and "audio_patch_proj.weight" not in sd):
                import json as _json
                kwargs["metadata"]["config"] = _json.dumps({
                    "transformer": {
                        "pdd_steps": 6,
                        "pdd_sigmas": [1 - k / 6 for k in range(7)],
                    },
                })'''


def _pdd(home: Path, log) -> str:
    return _sub(home / "src/ComfyUI/custom_nodes/ComfyUI-GGUF/nodes.py",
                PDD_OLD, PDD_NEW, MARK_PDD, "H3 补 PDD 配置", log)


CONV3D_OLD = '''    class Conv2d(GGMLLayer, comfy.ops.manual_cast.Conv2d):
        def forward_ggml_cast_weights(self, input):
            weight, bias = self.cast_bias_weight(input)
            return self._conv_forward(input, weight, bias)'''

CONV3D_NEW = '''    class Conv2d(GGMLLayer, comfy.ops.manual_cast.Conv2d):
        def forward_ggml_cast_weights(self, input):
            weight, bias = self.cast_bias_weight(input)
            return self._conv_forward(input, weight, bias)

    # ''' + MARK_CONV3D + '''，
    # 于是走普通 Module 的 _load_from_state_dict → copy_ 拿到 GGMLTensor 的 uint8
    # 字节视图，报 [3456,2,16,32] 对不上 [1152,3,2,16,16]。挂上 GGMLLayer 就走
    # ggml_load_from_state_dict（直接赋 Parameter）+ dequant 按 tensor_shape 收尾。
    class Conv3d(GGMLLayer, comfy.ops.manual_cast.Conv3d):
        def forward_ggml_cast_weights(self, input):
            weight, bias = self.cast_bias_weight(input)
            return self._conv_forward(input, weight, bias)'''


def _conv3d(home: Path, log) -> str:
    return _sub(home / "src/ComfyUI/custom_nodes/ComfyUI-GGUF/ops.py",
                CONV3D_OLD, CONV3D_NEW, MARK_CONV3D, "GGUF 补 Conv3d", log)


def _yaml(home: Path, model_root: str, log, extra_roots=()) -> str:
    r"""把本机模型目录挂进引擎，按类别分目录。

    自己生成的会跟随结构更新（比如换了分类目录），手写的不动。

    挂的不止一处：`model_root` 是老的模型盘（`D:\AI-Models\image`，几十 G 现成品，
    不搬），`extra_roots` 是壳自己的正式仓（`<宿主>/models`，以后新下的都落这儿）。
    两处都挂、都不复制——搬 30G 只为「看起来整齐」不值得，引擎认得两份地方就行。
    """
    f = home / "src/ComfyUI/extra_model_paths.yaml"

    def section(key: str, base: Path, subs) -> list:
        """一个 section：base_path + 只挂真有的子目录。"""
        if not base.is_dir():
            return []
        out = [key + ":", "    base_path: " + str(base).replace("\\", "/").rstrip("/"), ""]
        body = [x for x in subs if (base / x).is_dir()]
        if body:
            out += ["    " + x + ": " + x for x in body] + [""]
        return out

    lines = ["# 由 Halm 生成：把本机模型目录挂进引擎，不复制文件、不动源目录。",
             "# 删掉这一份，引擎就只认自己 models/ 下的东西（那里是空的）。",
             "# 按类别分目录：编码器与 vae 各归各位，下拉列表不再混着出。",
             "# common/ 仍留给 sd-server 用；这里是硬链接，同一份数据。",
             "#",
             "# 两段：halm_ai_models 是老盘上的现成品（不搬），",
             "# halm_shell_models 是壳自己的正式仓（下载器按类型落这儿）。",
             ""]
    if model_root:
        base = Path(str(model_root).replace("/", os.sep))
        ink = [d for d in ("flux3-image-klein", "minimax-h3-image", "ltx-2.3",
                           "qwen-image-edit", "sulphur-3") if (base / d).is_dir()]
        if ink:
            lines += ["halm_ai_models:", "    base_path: " + str(model_root).replace("\\", "/").rstrip("/"), ""]
            lines += ["    diffusion_models: |"] + ["        " + d for d in ink] + [""]
            for key in ("text_encoders", "vae", "loras"):
                if (base / key).is_dir():
                    lines += ["    %s: %s" % (key, key), ""]
        elif base.is_dir():
            lines += ["halm_ai_models:", "    base_path: " + str(model_root).replace("\\", "/").rstrip("/"), ""]

    # 壳内正式仓：类型目录名就是下载器的落位名（见 mcp/freedl/app/hf.py 的 KINDS），
    # 两边用同一套名字，才不会出现「下到 A，引擎扫 B」。
    for i, root in enumerate(extra_roots or ()):
        subs = [x for x in ("diffusion_models", "text_encoders", "vae", "loras", "checkpoints",
                            "upscale_models", "controlnet", "clip_vision", "embeddings")
                if (Path(root) / x).is_dir()]
        if subs:
            key = "halm_shell_models" if i == 0 else "halm_shell_models_%d" % (i + 1)
            lines += section(key, Path(root), subs)

    if not model_root and not for_any(extra_roots):
        log("  · 模型目录：清单没写 model_root，也没有壳内模型仓，跳过")
        return "未配置"

    want = "\n".join(lines)
    if want.strip().endswith("base_path:") or not want.strip():
        log("  · 模型目录：没一个能挂的，跳过")
        return "未配置"

    if f.is_file():
        text = f.read_text(encoding="utf-8")
        if text.strip() == want.strip():
            log("  · extra_model_paths.yaml：已是最新结构")
            return "已存在"
        if "# 由 Halm 生成" in text:
            f.write_text(want, encoding="utf-8")
            log("  · extra_model_paths.yaml：按分类目录重写")
            return "已更新"
        log("  · extra_model_paths.yaml：已有手写配置，保留原样不改")
        return "已存在(手写)"
    f.write_text(want, encoding="utf-8")
    log("  · extra_model_paths.yaml：已生成（分类目录，两段挂载）")
    return "已生成"


def for_any(roots) -> bool:
    """任一目录里真有按类型分的子目录，就值得写这一份。"""
    for root in roots or ():
        try:
            if any((Path(root) / x).is_dir() for x in
                   ("diffusion_models", "text_encoders", "vae", "loras", "checkpoints",
                    "upscale_models", "controlnet", "clip_vision", "embeddings")):
                return True
        except OSError:                       # silent-ok: 盘不在就当没有，别拦着别的根
            continue
    return False


def apply(home, model_root: str = "", log=None, extra_roots=()) -> dict:
    """打完各处，返回每处的状态。home 是引擎目录（engines/comfyui）。

    extra_roots：壳自己的模型正式仓（通常就一个 `<宿主>/models`）。老盘走
    manifest 的 `model_root`，新仓走这里——两处并存，谁都不搬谁。
    """
    log = log or (lambda s: None)
    home = Path(home)
    if not (home / "src" / "ComfyUI").is_dir():
        log("  · 源码目录不在，跳过全部补丁")
        return {"result": "无源码"}
    out = {
        "gguf": _gguf(home, log),
        "sd": _sd(home, log),
        "visual": _visual(home, log),
        "pdd": _pdd(home, log),
        "conv3d": _conv3d(home, log),
        "yaml": _yaml(home, model_root, log, extra_roots),
    }
    return out
