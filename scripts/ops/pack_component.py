# -*- coding: utf-8 -*-
"""把 engines 下的组件目录打成 zip，回显体积与 sha256。

    python -X utf8 scripts/ops/pack_component.py engines\\freedl
    python -X utf8 scripts/ops/pack_component.py engines\\sd-server engines\\webview

产物落在 var\\tmp\\packs\\<目录名>.zip。zip 内保留顶层目录名，
解压到 <壳根>\\engines\\ 即可原样复原。

同时写一份 var\\tmp\\packs\\<目录名>.json，字段直接可以拼进
config/components.manifest.json（size / sha256 / file）。

符号链接（junction）不跟随：打包时只收真文件，跳过的会列出来。
"""
from __future__ import annotations

import hashlib
import json
import os
import sys
import time
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]   # scripts/ops/ 往上三层 = 仓库根
OUT_DIR = ROOT / "var" / "tmp" / "packs"


def sha256_of(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def pack(src: Path) -> dict:
    src = src.resolve()
    if not src.is_dir():
        raise SystemExit(f"不是目录：{src}")
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    out = OUT_DIR / f"{src.name}.zip"
    top = src.name

    t0 = time.time()
    n_file = 0
    n_link = 0
    raw = 0
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED, compresslevel=6) as z:
        for dirpath, dirnames, filenames in os.walk(src, followlinks=False):
            # os.walk 默认不进 symlink 目录；显式剔掉，免得以后有人改错
            keep = []
            for d in dirnames:
                full = Path(dirpath) / d
                if full.is_symlink():
                    n_link += 1
                    print(f"  跳过链接：{full}")
                else:
                    keep.append(d)
            dirnames[:] = keep
            for fn in filenames:
                p = Path(dirpath) / fn
                if p.is_symlink():
                    n_link += 1
                    continue
                z.write(p, Path(top) / p.relative_to(src))
                raw += p.stat().st_size
                n_file += 1
    elapsed = time.time() - t0

    zsize = out.stat().st_size
    digest = sha256_of(out)
    info = {
        "name": top,
        "file": out.name,
        "size": zsize,
        "sha256": digest,
        "files": n_file,
        "raw_size": raw,
        "skipped_links": n_link,
        "seconds": round(elapsed, 1),
    }
    (OUT_DIR / f"{top}.json").write_text(
        json.dumps(info, ensure_ascii=False, indent=2) + "\n", encoding="utf-8", newline="\n"
    )
    return info


def main(argv: list[str]) -> int:
    if len(argv) < 2:
        print(__doc__)
        return 2
    for raw in argv[1:]:
        src = (ROOT / raw) if not Path(raw).is_absolute() else Path(raw)
        info = pack(src)
        print(
            "{name}: {files} 文件  {raw:.1f} MB → {zip:.1f} MB（{ratio:.0f}%）  {sec}s".format(
                name=info["name"],
                files=info["files"],
                raw=info["raw_size"] / 1048576,
                zip=info["size"] / 1048576,
                ratio=info["size"] / info["raw_size"] * 100 if info["raw_size"] else 0,
                sec=info["seconds"],
            )
        )
        print(f"  sha256 {info['sha256']}")
        print(f"  产物   {OUT_DIR / info['file']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
