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
import re

MARK_GGUF = 'FLUX.2 / FLUX.3 的 sd.cpp 量化 gguf 不带 general.architecture'
MARK_SD = '只带语言部分的 Qwen3-VL'
MARK_YAML = 'halm_ai_models:'
MARK_MINIMAX = 'arch_str = "minimax"'
MARK_TEXT = 'H3 的 Qwen3-VL-32B 编码器也是无 arch 的 gguf'

GGUF_OLD = '''        compat = "sd.cpp" if arch_str is None else arch_str
        # import here to avoid changes to convert.py breaking regular models
        from .tools.convert import detect_arch
        try:
            arch_str = detect_arch(set(val[0] for val in tensors)).arch
        except Exception as e:
            raise ValueError(f"This model is not currently supported - ({e})")'''

GGUF_NEW = '''        compat = "sd.cpp" if arch_str is None else arch_str
        names = set(val[0] for val in tensors)
        # ''' + MARK_GGUF + '''，
        # 但键名就是 ComfyUI 自己 comfy/ldm/flux3 的模块名，直接认领，
        # 不必让 detect_arch 去猜（它的 arch_list 里没有这两个）。
        if any(n.startswith(("content_mode_blocks.", "txt_mode_blocks.")) for n in names):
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
        if head + '"flux2", "flux3", ' in s:
            pass
        elif head in s:
            f.write_text(s.replace(head, head + '"flux2", "flux3", ', 1), encoding="utf-8")
            log("  · GGUF 架构白名单：已加 flux2 / flux3")
    return _sub(f, GGUF_OLD, GGUF_NEW, MARK_GGUF, "GGUF 按键名认领架构", log)


def _sd(home: Path, log) -> str:
    return _sub(home / "src/ComfyUI/comfy/sd.py", SD_OLD, SD_NEW, MARK_SD,
                "Qwen3-VL 语言-only 也能认型号", log)


def _yaml(home: Path, model_root: str, log) -> str:
    """把本机模型目录挂进引擎，按类别分目录。

    自己生成的会跟随结构更新（比如换了分类目录），手写的不动。
    """
    f = home / "src/ComfyUI/extra_model_paths.yaml"
    if not model_root:
        log("  · 模型目录：清单没写 model_root，跳过")
        return "未配置"
    root = str(model_root).replace("\\", "/").rstrip("/")
    base = Path(root)
    lines = [
        "# 由 Halm 生成：把本机模型目录挂进引擎，不复制文件、不动源目录。",
        "# 删掉这一份，引擎就只认自己 models/ 下的东西（那里是空的）。",
        "# 按类别分目录：编码器与 vae 各归各位，下拉列表不再混着出。",
        "# common/ 仍留给 sd-server 用；这里是硬链接，同一份数据。",
        "",
        "halm_ai_models:",
        "    base_path: " + root,
        "",
    ]
    # 扩散模型分散在各自目录里（每种模型一套），一个 key 挂多行路径。
    multi = [d for d in ("flux3-image-klein", "minimax-h3-image", "ltx-2.3",
                         "qwen-image-edit", "sulphur-3") if (base / d).is_dir()]
    if multi:
        lines += ["    diffusion_models: |"]
        lines += ["        " + d for d in multi]
        lines += [""]
    for key, sub in (("text_encoders", "text_encoders"), ("vae", "vae"), ("loras", "loras")):
        if (base / sub).is_dir():
            lines += ["    %s: %s" % (key, sub), ""]
    want = "\n".join(lines)

    if f.is_file():
        text = f.read_text(encoding="utf-8")
        if text.strip() == want.strip():
            log("  · extra_model_paths.yaml：已是最新结构")
            return "已存在"
        if "# 由 Halm 生成" in text:
            f.write_text(want, encoding="utf-8")
            log("  · extra_model_paths.yaml：按分类目录重写（原来是混放的 common）")
            return "已更新"
        log("  · extra_model_paths.yaml：已有手写配置，保留原样不改")
        return "已存在(手写)"
    f.write_text(want, encoding="utf-8")
    log("  · extra_model_paths.yaml：已生成（分类目录）")
    return "已生成"


def apply(home, model_root: str = "", log=None) -> dict:
    """打完三处，返回每处的状态。home 是引擎目录（engines/comfyui）。"""
    log = log or (lambda s: None)
    home = Path(home)
    if not (home / "src" / "ComfyUI").is_dir():
        log("  · 源码目录不在，跳过全部补丁")
        return {"result": "无源码"}
    out = {
        "gguf": _gguf(home, log),
        "sd": _sd(home, log),
        "yaml": _yaml(home, model_root, log),
    }
    return out
