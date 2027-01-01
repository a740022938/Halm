# -*- coding: utf-8 -*-
"""从 HF 仓库手填拉一份权重（#55）：预设清空之后，「装完引擎没模型可跑」的那条腿。

**为什么需要这一件。** #52 把 `model_packs.json` 的 `files` 清成空——壳不再替用户
预设任何权重（用户口径是「模型列表只认检测到的」）。代价很具体：新机器上引擎卡
那一段要么整段不出现、要么写着「缺」，可 `files` 空着就**没东西可下**；另一条路
「自己把 gguf 放到模型目录」倒是永远有效，但前提是人得先知道放哪、放什么名字。

这一件补的是「说得出仓库名就能拿到」：给 `user/repo`，问出仓库里有哪些权重文件、
各自多大，挑一个下到模型目录。下完就落在扫得到的根里，`models.scan` 自己会把它
列进模型下拉——**不写清单、不改预设**，与 #52 的口径不冲突。

**不做「智能推荐」。** 同一个仓库里常驻十几种量化（Q4_K_M / Q8_0 / IQ2_XS / BF16），
选哪一份是用户的取舍（显存、速度、精度），壳只把体积摆出来让人自己挑。

边界：这一件只负责「问仓库 / 拼地址 / 决定落点 / 下」。进度窗口、按钮状态归界面。
网络走 `core.infra.tls.opener()`——打包态 OpenSSL 找不到系统 CA，裸 `urlopen` 必报
`CERTIFICATE_VERIFY_FAILED`（1.1.4 现场那一整排红字就是这么来的）。
"""
from __future__ import annotations

import os
import urllib.request
from pathlib import Path

from core.infra import config, tls

# 源顺序（下载和列文件都按这个）：ModelScope 国内 CDN 最快 → hf-mirror → 官方兜底。
# 本机实测（2027-01-01，千兆网）：ModelScope 单连接 ~6 MB/s、8 连接可到 160+ MB/s；
# hf-mirror 对 Range 按文件限速，单连接只有 ~1.2 MB/s；huggingface.co 直连基本
# 不通（超时）。所以 ModelScope 排第一，hf-mirror 居中，官方垫底。#56
MS_BASE = "https://modelscope.cn"
HF_BASES = ("https://hf-mirror.com", "https://huggingface.co")
DL_TEMPLATES = ("%s/models/{repo}/resolve/master/{file}" % MS_BASE,
                "https://hf-mirror.com/{repo}/resolve/main/{file}",
                "https://huggingface.co/{repo}/resolve/main/{file}")

# 收哪些后缀：gguf 是 llama.cpp 的，safetensors/ckpt/pth 是出图出视频那边的。
# .bin 留着是因为有些老仓库（GPTQ 早期）只有它。
SUFFIXES = (".gguf", ".safetensors", ".ckpt", ".pth", ".bin")

_GGUF_DIR = "llm"                  # gguf 落在 models/llm/，人找得着，scan 也扫得到
_OTHER_DIR = "diffusion_models"    # 其余按主流布局落 diffusion_models/


class HubError(Exception):
    """问仓库没问出东西：仓库名错、没网、这仓库没公开权重。消息直接给人看。"""


def clean_repo(text: str) -> str:
    """把「人随手粘进来的东西」收拾成 `user/repo`。

    粘贴常见三种：整条地址 `https://huggingface.co/Qwen/Qwen2.5-7B-Instruct-GGUF`、
    带 `/tree/main` 的页面地址、还有前后带空格的。只留下最后那段 `a/b`。
    """
    s = str(text or "").strip().strip('"').strip("'")
    if not s:
        return ""
    for pre in ("https://", "http://"):
        if s.lower().startswith(pre):
            s = s[len(pre):]
    if "/" in s:
        head, rest = s.split("/", 1)
        if "." in head:                 # 主机名，去掉
            s = rest
    # 去掉页面路径尾巴：/tree/main、/blob/main/...
    for tail in ("/tree/", "/blob/", "/resolve/"):
        if tail in s:
            s = s.split(tail, 1)[0]
    s = s.strip("/")
    parts = [p for p in s.split("/") if p]
    # 魔搭 / 一些镜像站的地址是 `/models/<作者>/<仓库>`，前一段是站点自己的分类
    while parts and parts[0].lower() in ("models", "datasets", "spaces", "model"):
        parts = parts[1:]
    if len(parts) < 2:
        return ""
    return "/".join(parts[:2])


def _get_json(url: str, timeout: float = 20.0) -> dict:
    req = urllib.request.Request(url, headers={"User-Agent": "Halm"})
    with tls.opener().open(req, timeout=timeout) as r:
        import json
        return json.loads(r.read().decode("utf-8", "replace"))


def _fmt_size(n) -> str:
    n = float(n or 0)
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if n < 1024 or unit == "TB":
            return f"{n:.0f} {unit}" if unit == "B" else f"{n:.1f} {unit}"
        n /= 1024.0
    return f"{n:.1f} TB"


def _list_ms(repo: str, timeout: float) -> list[dict]:
    """从 ModelScope 列仓库权重文件；没有可用权重抛 `HubError`（由调用方回退 HF）。"""
    url = f"{MS_BASE}/api/v1/models/{repo}/repo/files?Revision=master&Recursive=true"
    raw = _get_json(url, timeout=timeout)
    files = ((raw or {}).get("Data") or {}).get("Files") or []
    out = []
    for it in files:
        if not isinstance(it, dict):
            continue
        if (it.get("Type") or "blob").lower() not in ("blob", "file"):
            continue
        name = str(it.get("Path") or it.get("Name") or "")
        if not name or not name.lower().endswith(SUFFIXES):
            continue
        size = int(it.get("Size") or 0)
        sha = str(it.get("Sha256") or "").lower()
        out.append({"name": name, "size": size, "size_text": _fmt_size(size),
                    "sha256": sha if len(sha) == 64 else "", "hub": "modelscope"})
    if not out:
        raise HubError(f"「{repo}」在 ModelScope 上没找到可用权重（找的是 "
                       + " / ".join(SUFFIXES) + "）")
    out.sort(key=lambda d: d["name"].lower())
    return out


def list_files(repo: str, timeout: float = 20.0) -> list[dict]:
    """这个仓库里有哪些能当模型的权重：`[{name, size, size_text, sha256, hub}]`。

    ModelScope 先问（国内快）、问不到再问 hf-mirror、最后官方；两边都问不到就抛
    `HubError`，消息里带上各自的原因——排障时最想知道的是「是没这个仓库」还是
    「网络出不去」，这两句不能糊成一句。
    """
    repo = clean_repo(repo)
    if not repo:
        raise HubError("仓库名写成 `作者/仓库` 这样，比如 `unsloth/Qwen3-8B-GGUF`")
    notes = []
    try:
        return _list_ms(repo, timeout)
    except Exception as e:              # noqa: BLE001  ModelScope 没有/不通就换 HF，不中断
        notes.append(f"modelscope：{type(e).__name__}: {e}")
    for base in HF_BASES:
        url = f"{base}/api/models/{repo}?blobs=true"
        try:
            raw = _get_json(url, timeout=timeout)
        except Exception as e:          # noqa: BLE001  每种失败都给一句人话
            notes.append(f"{base.rsplit('/', 1)[-1]}：{type(e).__name__}: {e}")
            continue
        sibs = raw.get("siblings") if isinstance(raw, dict) else None
        if not isinstance(sibs, list):
            notes.append(f"{base.rsplit('/', 1)[-1]}：回的内容里没有文件表")
            continue
        out = []
        for it in sibs:
            if not isinstance(it, dict):
                continue
            name = str(it.get("rfilename") or it.get("filename") or "")
            if not name or not name.lower().endswith(SUFFIXES):
                continue
            lfs = it.get("lfs") if isinstance(it.get("lfs"), dict) else {}
            size = int(it.get("size") or lfs.get("size") or 0)
            out.append({"name": name, "size": size, "size_text": _fmt_size(size),
                        "sha256": str(lfs.get("sha256") or lfs.get("oid") or ""),
                        "hub": "huggingface"})
        if not out:
            raise HubError(f"「{repo}」里没有可用的权重文件（找的是 "
                           + " / ".join(SUFFIXES) + "）")
        out.sort(key=lambda d: d["name"].lower())
        return out
    raise HubError("问不到这个仓库：" + "；".join(notes))


def urls(repo: str, file: str) -> list[str]:
    """这一份的所有下载地址：镜像在前、官方兜底。"""
    repo = clean_repo(repo)
    out = []
    for t in DL_TEMPLATES:
        u = t.replace("{repo}", repo).replace("{file}", str(file))
        if u not in out:
            out.append(u)
    return out


def dest(file: str, cfg=None) -> Path:
    """这一份该落在哪：gguf 进 `models/llm/`，其余进 `models/diffusion_models/`。

    只按后缀分两档，不猜仓库的目录布局——猜错了人反而找不着文件。落点会原样
    写进结果给别人看，也带一颗「打开目录」。
    """
    cfg = cfg if isinstance(cfg, dict) else (config.load() or {})
    base = Path(str(cfg.get("models_dir") or config.DEFAULTS["models_dir"]))
    name = os.path.basename(str(file).replace("\\", "/"))
    sub = _GGUF_DIR if name.lower().endswith(".gguf") else _OTHER_DIR
    return base / sub / name


def pull(repo: str, file: str, cfg=None, on_tick=None, stop_event=None,
         timeout: float = 30.0, sha256: str = "", size: int = 0) -> tuple:
    """下一份到模型目录。返回 `(ok, detail)`，与 `fetch.get` 同口径。"""
    from core.infra import fetch
    d = dest(file, cfg)
    try:
        d.parent.mkdir(parents=True, exist_ok=True)
    except OSError as e:                # noqa: BLE001
        return False, f"模型目录建不出来：{d.parent}（{e}）"
    us = urls(repo, file)
    if not us:
        return False, "拼不出下载地址（仓库名或文件名不对）"
    return fetch.get(us, str(d), sha256=(sha256 or None),
                     on_tick=on_tick, stop_event=stop_event,
                     timeout=timeout, expect_size=(int(size) or None))


def examples() -> list[str]:
    """三条通用开源货，摆在输入框下面给人抄（不预设、不自动下）。

    取自 `model_packs.json` 的 `_examples`，改成**这几个仓库里确实有 gguf** 的那几条：
    清单里原来那三条有一半只给 safetensors，抄着去 llama.cpp 反而下不来。
    """
    return ["unsloth/Qwen3-8B-GGUF",
            "bartowski/Llama-3.1-8B-Instruct-GGUF",
            "bartowski/Qwen2.5-7B-Instruct-GGUF"]


__all__ = ["MS_BASE", "HF_BASES", "SUFFIXES", "HubError", "clean_repo",
           "list_files", "urls", "dest", "pull", "examples"]
