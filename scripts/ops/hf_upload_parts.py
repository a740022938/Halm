# -*- coding: utf-8 -*-
"""把组件包切成小片，多路并发上传到 Hugging Face。

为什么这么干：大陆直连 huggingface.co 单条 TCP 只有 90-200 kB/s（实测），
慢在跨境 RTT 与丢包，不是带宽不够——所以开多路并行能把吞吐叠起来。
Xet 传输在国内会卡死（实测 47% 静止后进程退出），这里走经典 LFS 分片 PUT。

产物：
  var\\tmp\\packs\\<名>.parts\\part-00.bin ...   切片本体（按序拼起来就是原文件）
  var\\tmp\\packs\\<名>.parts.json             清单：片名/大小/sha256/下载路径

用法：
  python -X utf8 scripts/ops/hf_upload_parts.py var\\tmp\\packs\\freedl.zip --part 16 --workers 4
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

# Xet 传输在国内链路上容易卡死（实测 47% 静止后进程退出），这里走经典 LFS 分片 PUT。
os.environ.setdefault("HF_HUB_DISABLE_XET", "1")

ROOT = Path(__file__).resolve().parents[2]
PACKS = ROOT / "var" / "tmp" / "packs"
DEFAULT_REPO = "a740022938/halm-engines"

_LOCK = threading.Lock()


def say(msg: str) -> None:
    with _LOCK:
        print(msg, flush=True)


def human(n: float) -> str:
    for unit in ("B", "KB", "MB", "GB"):
        if n < 1024:
            return f"{n:.1f}{unit}"
        n /= 1024
    return f"{n:.1f}TB"


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def split(src: Path, out_dir: Path, part_bytes: int) -> list[dict]:
    out_dir.mkdir(parents=True, exist_ok=True)
    for old in out_dir.glob("part-*.bin"):
        old.unlink()
    parts: list[dict] = []
    total = src.stat().st_size
    done = 0
    i = 0
    with open(src, "rb") as f:
        while True:
            data = f.read(part_bytes)
            if not data:
                break
            p = out_dir / f"part-{i:02d}.bin"
            p.write_bytes(data)
            done += len(data)
            parts.append({"name": p.name, "size": len(data), "sha256": sha256_bytes(data)})
            print(f"  切 {p.name}  {human(len(data))}  ({done}/{total})", flush=True)
            i += 1
    return parts


def upload_one(part: dict, args, stem: str, out_dir: Path, idx: int, total: int) -> bool:
    from huggingface_hub import HfApi  # 每线程独立实例，避免共享 session

    api = HfApi()
    local = out_dir / part["name"]
    for attempt in range(1, 4):
        t = time.time()
        try:
            api.upload_file(
                path_or_fileobj=str(local),
                path_in_repo=f"packs/{stem}/{part['name']}",
                repo_id=args.repo,
                repo_type=args.repo_type,
            )
            say(f"OK   [{idx}/{total}] {part['name']} {human(part['size'])} "
                f"{time.time() - t:.0f}s sha={part['sha256'][:12]}")
            return True
        except Exception as exc:  # noqa: BLE001 - 网络异常一律重试
            say(f"FAIL [{idx}/{total}] {part['name']} 第 {attempt} 次 {type(exc).__name__}: {exc}")
            time.sleep(3 * attempt)
    say(f"GIVEUP [{idx}/{total}] {part['name']}")
    return False


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("src", help="要上传的 zip（或任意单文件）")
    ap.add_argument("--repo", default=DEFAULT_REPO)
    ap.add_argument("--repo-type", default="dataset")
    ap.add_argument("--part", type=int, default=16, help="每片上限 MB，默认 16")
    ap.add_argument("--workers", type=int, default=4, help="并发路数，默认 4")
    args = ap.parse_args()

    src = Path(args.src)
    if not src.is_absolute():
        src = (ROOT / src).resolve()
    if not src.is_file():
        print(f"找不到 {src}", flush=True)
        return 2

    stem = src.stem
    part_bytes = args.part * 1024 * 1024
    size = src.stat().st_size
    out_dir = PACKS / f"{stem}.parts"

    if size <= part_bytes:
        out_dir.mkdir(parents=True, exist_ok=True)
        data = src.read_bytes()
        p = out_dir / "part-00.bin"
        p.write_bytes(data)
        parts = [{"name": p.name, "size": len(data), "sha256": sha256_bytes(data)}]
        print(f"{stem} 单片直传（{human(size)}）", flush=True)
    else:
        print(f"{stem} 切分：{human(size)} / 每片 {args.part} MB / 并发 {args.workers} 路", flush=True)
        parts = split(src, out_dir, part_bytes)

    n = len(parts)
    print(f"\n开始上传 {n} 片到 {args.repo}（{args.repo_type}）", flush=True)
    t0 = time.time()

    with ThreadPoolExecutor(max_workers=max(1, args.workers)) as ex:
        futures = [
            ex.submit(upload_one, p, args, stem, out_dir, i, n)
            for i, p in enumerate(parts, 1)
        ]
        results = [f.result() for f in futures]

    spend = time.time() - t0
    if not all(results):
        print(f"\n有 {results.count(False)} 片没成功，{spend:.0f}s 后中止", flush=True)
        return 1

    meta = {
        "name": stem,
        "file": src.name,
        "raw_size": size,
        "repo": args.repo,
        "repo_type": args.repo_type,
        "base": f"https://huggingface.co/{'datasets/' if args.repo_type == 'dataset' else ''}{args.repo}/resolve/main",
        "parts": [
            {"path": f"packs/{stem}/{p['name']}", "size": p["size"], "sha256": p["sha256"]}
            for p in parts
        ],
        "total_parts_bytes": sum(p["size"] for p in parts),
        "workers": args.workers,
        "part_mb": args.part,
        "seconds": round(spend, 1),
    }
    out_json = PACKS / f"{stem}.parts.json"
    out_json.write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
    avg = human(meta["total_parts_bytes"] / max(1.0, spend)) + "/s"
    print(f"\n{'-' * 56}", flush=True)
    print(f"全部完成：{n} 片 / {human(meta['total_parts_bytes'])} / {spend:.0f}s / 均速 {avg}", flush=True)
    print(f"清单：{out_json}", flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
