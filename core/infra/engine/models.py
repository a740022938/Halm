"""模型来源（S7m-2c-9）：壳能把别的盘上的模型也摆进来用。

用户的话是「配置文件多几行字的事」——对，这一层做的就是让 `model_roots` 那几行
真的生效，且不打扰原来的 `models_dir`：**`models_dir` 永远是第一根**，用户加的
目录排在后面，壳自带的照常能用。

三个动作：
    `roots()`          现在认哪几个目录
    `scan(roots)`      扫出这些目录里的模型文件（多分片折叠成一项，只认第一个分片）
    `resolve(v, roots)` 把参数里那个值（文件名或路径）变成真路径

**为什么分片要折叠。** Qwen4 这种 36G 的模型切成 `…-00001-of-00002.gguf` 与
`…-00002-of-00002.gguf` 两片，llama 只要给第一片。要是下拉里列出两行、人点了第二片，
引擎起来会报一句「读不了」——把两片收成一行、标上「分片 1/2」，就不会选错。
"""
from __future__ import annotations

import os
import re
from pathlib import Path

SUFFIXES = (".gguf", ".safetensors", ".ckpt", ".pt", ".onnx", ".bin")
# 按引擎类型只列它真吃得下的：llama 只吃 gguf，出图那台 gguf + safetensors + ckpt/pt。
# 没登记的类型（other / 空）给 None = 全列，不替它猜。
SUFFIX_KINDS = {
    "llm": (".gguf",),
    "image": (".gguf", ".safetensors", ".ckpt", ".pt"),
    "audio": (".gguf", ".safetensors", ".onnx", ".bin"),
}
SHARD = re.compile(r"-(?P<i>\d{5})-of-(?P<n>\d{5})\.gguf$", re.I)
SKIP_DIRS = {"downloads", "cache", "caches", "tmp", "temp", "__pycache__",
             "node_modules", ".git", ".cache"}
# 旁挂件：mmproj 是视觉投影、vae/lora/text_encoder 归出图那套。片段命中时先把它们排后面
_SIDE = re.compile(r"mmproj|vae|lora|text_encoder|clip_|controlnet|embedding", re.I)

_depth = 3          # 往下挖几层：模型常放在 根/系列/版本/文件，三层够
_limit = 800        # 一次最多认这么多个（防手滑把整个盘加进来扫半天）


def roots(cfg=None) -> list[Path]:
    """现在认哪几个目录：`models_dir` 第一根 + `model_roots` 里加的那些（去重、去空）。"""
    if not isinstance(cfg, dict):
        from core.infra import config
        try:
            cfg = config.load()
        except Exception:            # silent-ok: 配置读不出来就按默认第一根走
            cfg = {}
    out: list[Path] = []
    for x in [cfg.get("models_dir")] + list(cfg.get("model_roots") or []):
        s = os.path.expandvars(str(x or "")).strip()
        if not s:
            continue
        p = Path(s)
        if p not in out:
            out.append(p)
    return out


def suffixes_for(kind: str = ""):
    """这台引擎该看哪些后缀；`None` 表示不筛（没登记的类型全给）。"""
    return SUFFIX_KINDS.get(str(kind or "").strip().lower())


def _walk(root: Path, depth: int, suffixes=None):
    """在 root 下找模型文件，最多挖 depth 层；跳过缓存/隐藏/下载暂存目录。"""
    take = tuple(suffixes) if suffixes else SUFFIXES
    base = len(root.parts)
    for cur, dirs, files in os.walk(root):
        cur_p = Path(cur)
        level = len(cur_p.parts) - base
        dirs[:] = [d for d in dirs
                   if not d.startswith(".") and d.lower() not in SKIP_DIRS
                   and level < depth]
        for fn in files:
            low = fn.lower()
            if not low.endswith(take):
                continue
            yield cur_p / fn


def scan(roots_=None, depth: int = None, limit: int = None, suffixes=None) -> list[dict]:
    """扫出这些目录里能当模型喂给引擎的文件。第一根里的排在前面，再按名字。

    每个条目：`{path, name, stem, size, size_text, root, folder, shards}`。
    分片模型只出第一片，`shards` 记总片数（>1 时界面标「分片 1/N」）。
    `suffixes` 给了就只收这些后缀（见 `suffixes_for`），不给收全部。
    """
    roots_ = [Path(p) for p in (roots_ if roots_ is not None else roots())]
    depth = _depth if depth is None else int(depth)
    limit = _limit if limit is None else int(limit)
    out: list[dict] = []
    seen: set[str] = set()
    for i, root in enumerate(roots_):
        if not root.is_dir():
            continue                    # silent-ok: 不在的根（没插的盘）当场跳过，界面另有提示
        try:
            files = list(_walk(root, depth, suffixes))
        except OSError:                 # silent-ok: 某个目录读不了，不影响别的根
            continue
        for f in files:
            key = str(f).lower()
            if key in seen:
                continue
            seen.add(key)
            name = f.name
            shards = 0
            m = SHARD.search(name)
            if m:
                if int(m.group("i")) > 1:
                    continue            # 第二片起不单独列：引擎只要第一片
                shards = int(m.group("n"))
            try:
                size = f.stat().st_size
            except OSError:             # silent-ok: 并发删掉的文件当 0，别让扫描中断
                size = 0
            out.append({"path": str(f), "name": name,
                        "stem": SHARD.sub("", name) if m else f.stem,
                        "size": size, "size_text": _fmt_size(size),
                        "root": str(root), "root_i": i,
                        "folder": str(f.parent), "shards": shards})
            if len(out) >= limit:
                break
        if len(out) >= limit:
            break
    out.sort(key=lambda d: (d["root_i"], d["name"].lower()))
    return out


def _fmt_size(n) -> str:
    n = float(n or 0)
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if n < 1024 or unit == "TB":
            return f"{n:.0f} {unit}" if unit == "B" else f"{n:.1f} {unit}"
        n /= 1024.0
    return f"{n:.1f} TB"


def resolve(value, roots_=None) -> str:
    """把参数里的那个值变成真路径。

    认得三种写法，按「越具体越先」：
        1. 绝对路径 / 盘符路径，存在就原样用；
        2. 文件名（`xxx.gguf`）或去掉后缀的名字（`xxx`）在各根里唯一命中；
        3. 名字里的片段唯一命中（`IQ2_XS`）。
    认不出来就把原值还回去——让引擎自己报它的错，别在这里替它猜。
    """
    v = str(value or "").strip()
    if not v:
        return v
    if os.path.isfile(v):
        return v
    roots_ = roots_ if roots_ is not None else roots()
    items = scan(roots_)
    low = v.lower()
    base = os.path.basename(v.replace("\\", "/")).lower()
    m = SHARD.search(base)
    if m and int(m.group("i")) != 1:
        # 有人会直接贴第二片的文件名（资源站上就写着那个）。scan 里第二片已经折掉了，
        # 所以先把它掰回第一片的名字再找——llama 给第二片是起不来的。
        base = base[:m.start()] + f"-00001-of-{m.group('n')}.gguf"
    for key, pick in (("name", base), ("stem", os.path.splitext(base)[0])):
        hit = [d for d in items if d[key].lower() == pick]
        if hit:
            return hit[0]["path"]
    hit = [d for d in items if low in d["name"].lower() or low in d["folder"].lower()]
    if len(hit) == 1:
        return hit[0]["path"]
    if hit:
        # 片段命中一串时（比如 `IQ2_XS` 同时命中主模型和一个 mmproj），先扔掉附属件，
        # 再挑最大的那个——人说的「那个模型」几乎总是主体，不是旁挂的小件。
        main = [d for d in hit if not _SIDE.search(d["name"])] or hit
        main.sort(key=lambda d: d["size"], reverse=True)
        return main[0]["path"]
    return v


def brief(path) -> dict:
    """一行的显示信息（界面用；文件不在就给空壳，不抛）。"""
    p = Path(str(path or ""))
    try:
        size = p.stat().st_size if p.is_file() else 0
    except OSError:                     # silent-ok: 路径不在就当 0，界面照常显示名字
        size = 0
    return {"path": str(p), "name": p.name, "stem": p.stem,
            "size": size, "size_text": _fmt_size(size),
            "folder": str(p.parent)}


__all__ = ["SUFFIXES", "SUFFIX_KINDS", "suffixes_for", "roots", "scan", "resolve", "brief"]
