# -*- coding: utf-8 -*-
"""引擎「到底能不能干活」的自检（S7m-2c-13n）。

引擎中心原来只查到「装了几版、exe 在不在、端口通不通」。可 sd-server 这类引擎还有
一道前置：**模型文件必须在位**——它起服务器时先校验 `-m` / `--vae` / `--llm`，
缺一个就起不来；就算起来了，一请求也是 500。于是出现最难解释的那种失败：

    引擎装了、exe 在、端口也通，就是出不了图。

这一层把「参数里那些文件」挨个查到地：

    check(name) -> {ok, why, kind, engine:{installed, exe, tag, dir}, files:[…],
                    missing:[…], missing_bytes, missing_text}

**「要哪些文件」不新增数据格式**，全从 manifest 的 params 推导：
  * `type == "model"` 的项（下拉里那个主模型）；
  * key 在 `FILE_KEYS` 里点名的（vae / llm / clip / text_encoder / mmproj …）；
  * 默认值本身就像文件（.gguf / .safetensors / .sft / .bin / .pth / .pt / .ckpt）。

值走 `models.resolve()` 解析，所以「把模型放别的盘、用文件名指过来」那条路照样认。
**缺就照实说缺**：这一层不下载、不猜来源（来源那件事归 release/下载队列），
它只回答「现在差什么，差多少」。

为什么单独一件而不是塞进 overview：overview 是「这台引擎长什么样」（文件层，不联网、
不读大目录）；这一件要扫模型目录（可能几千个文件）。谁改坏了哪一件，一眼看得出来。
"""
from __future__ import annotations

import os
from pathlib import Path

from core.infra import config
from core.infra.engine import models
from core.infra.engine.manager import EngineManager
from core.infra.engine.registry import REGISTRY

# 这些参数名一出现就是「一个文件」——哪怕清单作者没写 type=model
FILE_KEYS = frozenset({"model", "vae", "llm", "clip", "text_encoder", "te",
                       "t5", "mmproj", "lora", "embed"})
MODEL_EXT = frozenset({".gguf", ".safetensors", ".sft", ".bin", ".pth", ".pt",
                       ".ckpt", ".onnx", ".safetensor"})


def looks_like_file(value) -> bool:
    """判断这个默认值是不是「一个模型文件」，而不是数字/开关/一句话。

    只看后缀，不看存在性：存在性是 `check()` 要回答的事，这一步只决定「要不要求它」。
    """
    v = str(value or "").strip().strip('"')
    if not v or " " in v:                    # 带空格的多半是提示词或一整串参数
        return False
    return Path(v.replace("\\", "/")).suffix.lower() in MODEL_EXT


def wanted(manifest) -> list:
    """这台引擎**要哪些文件**才算就位。返回 [{key, label, value, arg, type}]。

    重复的值只留一条：有的清单把同一个 VAE 同时挂在两个 key 上，
    列出两遍会让人以为缺两份。
    """
    out, seen = [], set()
    for p in (manifest.params or ()):
        val = p.default
        if not (p.type == "model" or p.key in FILE_KEYS or looks_like_file(val)):
            continue
        v = str(val or "").strip()
        if not v:
            continue                            # 没填默认值 = 让人自己在界面上选，不算缺
        if v in seen:
            continue
        seen.add(v)
        out.append({"key": p.key, "label": p.label or p.key, "value": v,
                    "arg": p.arg or "", "type": p.type})
    return out


def _one(item: dict, roots_) -> dict:
    path = models.resolve(item["value"], roots_)
    b = models.brief(path)                   # 大小/名字都从这儿拿：它已经兜过「文件不在」
    return {**item, "path": b["path"], "ok": b["size"] > 0,
            "size": b["size"], "size_text": b["size_text"]}


def _registry(registry):
    """拿一张读过的表。

    `REGISTRY` 是空壳，得 `load()` 才有内容；调用方（比如出图页）不一定先读过。
    没读过就先读一遍，免得「清单里没有这台引擎」这句谎话把人指到错的方向。
    （`load()` 自己坏了不抛：某份 json 写错只记进 `errors()`。）
    """
    reg = registry if registry is not None else REGISTRY
    if hasattr(reg, "load") and not reg.names() and not reg.errors():
        reg.load()
    return reg


def check(name: str, manager=None, registry=None, cfg=None) -> dict:
    """一台引擎现在能不能真干活。

    `ok=False` 时 `kind` 说明是哪一类问题，界面据此给不同的下一步：
        manifest   —— 清单里没这台（多半是打包没带 manifests，或名字写错）
        engine     —— 引擎包没装 / 装了但 exe 不在
        models     —— 引擎能起，但有模型文件缺口
    """
    reg = _registry(registry)
    eng = reg.get(name) if hasattr(reg, "get") else None
    out = {"ok": False, "why": "", "kind": "", "name": name, "engine": {},
           "files": [], "missing": [], "missing_text": ""}
    if eng is None:
        out["kind"] = "manifest"
        out["why"] = f"清单里没有 {name} 这台引擎"
        return out

    mf = eng.manifest
    mgr = manager if manager is not None else EngineManager()
    ptr = mgr.current(name) or {}
    cur = mgr.current_version(name)
    # 环境型（ComfyUI 那类：binary 空、跑的是 runtime 里的 python）没有版本目录，
    # 「装没装」看的是那套 venv —— 拿版本目录的 exe 去判会说出「解压不完整」这种错话。
    runtime = getattr(mf, "runtime", None)
    is_env = bool(runtime) and not str(mf.binary or "").strip()
    if is_env:
        # runtime_env 自己就把「记录在、python 没了」判掉了（见 state() 的注释），
        # 这里不再套一层 try：多一层兜底等于把它的判断盖住。
        from core.infra.engine import runtime_env
        st = runtime_env.state(mgr, name) or {}
        py = runtime_env.python_of(mgr, name)
        exe, exe_ok = str(py), bool(py.is_file())
        installed = bool(st.get("installed"))
    else:
        vers = mgr.versions(name)
        exe = str(ptr.get("server_path") or "")
        exe_ok = bool(exe) and os.path.isfile(exe)
        installed = bool(vers)
    out["engine"] = {"installed": installed, "exe": exe, "exe_ok": exe_ok, "env": is_env,
                     "tag": cur[0] if cur else "", "variant": cur[1] if cur else "",
                     "dir": f"{cur[0]}-{cur[1]}" if cur else "",
                     "port": mf.port or 0, "label": mf.label or name}

    cfg = cfg if cfg is not None else config.load()
    roots_ = models.roots(cfg)
    files = [_one(it, roots_) for it in wanted(mf)]
    out["files"] = files
    missing = [f for f in files if not f["ok"]]
    out["missing"] = missing
    out["missing_text"] = "、".join(f"{f['label']}（{Path(f['path']).name}）" for f in missing)

    if not out["engine"]["installed"]:
        out["kind"] = "engine"
        out["why"] = (f"{out['engine']['label']} 的运行环境还没装"
                      f"（engines/{name}/runtime 里没有 python）" if is_env else
                      f"{out['engine']['label']} 还没装引擎包（engines/{name}/ 里没有一版）")
        return out
    if not out["engine"]["exe_ok"]:
        out["kind"] = "engine"
        out["why"] = (f"{out['engine']['label']} 的运行环境不完整"
                      f"（{out['engine']['exe'] or 'runtime 里没找到 python'}）" if is_env else
                      f"{out['engine']['label']} 装了但 exe 不在"
                      f"（{out['engine']['exe'] or '指针没指向版本目录'}）——这一版解压不完整")
        return out
    if missing:
        out["kind"] = "models"
        out["why"] = (f"{out['engine']['label']} 缺 {len(missing)} 个模型文件：{out['missing_text']}"
                      f"（放好后在引擎中心点「环境自检」会消掉这条）")
        return out
    out["ok"] = True
    return out


def check_all(registry=None, manager=None, cfg=None) -> list:
    """每台一份（引擎中心的「环境自检」用）。"""
    reg = _registry(registry)
    mgr = manager if manager is not None else EngineManager()
    cfg = cfg if cfg is not None else config.load()
    return [check(e.name, mgr, reg, cfg) for e in reg.all()]
