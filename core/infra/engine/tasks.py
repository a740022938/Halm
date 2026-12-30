# -*- coding: utf-8 -*-
"""下载队列的账本（S7m-2c-10）：谁在下面、下到哪、下完了没有。

引擎包有自己的安装链路（`release.install`），但那只管「引擎」。用户还有一整类
需求：**把模型权重、或者别的什么大文件拉下来**——那是 FreeDL 的活儿。壳里的做法
是：这一页只管「任务」这件事本身，下不动了就换源重试，进度、速度、历史都落在
`data/downloads.json`，关掉壳再开也还认得。

    {"tasks": [{id, name, url, dest, state, size, done, speed, sha256, note,
                t0, t1}]}

**边界**：这里不跑线程、不碰网络。真正下的时候由界面那侧起一个 QThread 调
`downloader.download_engine`，把进度写回这里。这样账本在任何环境里都能测。
"""
from __future__ import annotations

import json
import os
import time
import uuid
from pathlib import Path

from core.infra import config

FILE = config.DATA_DIR / "downloads.json"

STATES = ("排队", "下载中", "完成", "失败", "暂停")

# 一个任务该长什么样（缺的补默认，读坏的不让整份账炸掉）
_KEYS = {"id": "", "name": "", "url": "", "dest": "", "state": "排队",
         "size": 0, "done": 0, "speed": 0.0, "sha256": "", "note": "",
         "t0": 0.0, "t1": 0.0}


def _path(p=None) -> Path:
    return Path(p) if p else FILE


def _clean(it: dict) -> dict:
    out = dict(_KEYS)
    for k in _KEYS:
        if k in it:
            out[k] = it[k]
    out["size"] = int(out.get("size") or 0)
    out["done"] = int(out.get("done") or 0)
    try:
        out["speed"] = float(out.get("speed") or 0.0)
    except (TypeError, ValueError):
        out["speed"] = 0.0
    if out.get("state") not in STATES:
        out["state"] = "排队"
    return out


def load(path=None) -> list:
    p = _path(path)
    try:
        raw = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []                 # silent-ok: 没有账/账读坏了就当空的，别让页面开不起来
    items = raw.get("tasks") if isinstance(raw, dict) else raw
    if not isinstance(items, list):
        return []
    return [_clean(it) for it in items if isinstance(it, dict)]


def save(tasks, path=None) -> None:
    p = _path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(p.suffix + ".tmp")
    tmp.write_text(json.dumps({"tasks": list(tasks or [])}, ensure_ascii=False, indent=1),
                   encoding="utf-8")
    os.replace(tmp, p)


def add(tasks: list, name: str, url: str, dest: str, sha256: str = "") -> dict:
    """记一条新任务（不落盘；调用方决定什么时候 save）。"""
    now = time.time()
    it = _clean({"id": uuid.uuid4().hex[:12],
                 "name": str(name or "").strip() or Path(str(dest or "")).name or "未命名",
                 "url": str(url or "").strip(),
                 "dest": str(dest or "").strip(),
                 "sha256": str(sha256 or "").strip(),
                 "state": "排队", "t0": now})
    tasks.append(it)
    return it


def find(tasks, tid: str):
    for it in tasks or []:
        if it.get("id") == tid:
            return it
    return None


def update(tasks, tid: str, **kv) -> bool:
    it = find(tasks, tid)
    if it is None:
        return False
    it.update({k: v for k, v in kv.items() if k in _KEYS})
    return True


def drop(tasks, tid: str) -> bool:
    for i, it in enumerate(tasks or []):
        if it.get("id") == tid:
            del tasks[i]
            return True
    return False


def clear_done(tasks) -> int:
    """把完成的清掉，返回清了几条。没完成的、失败的留着（失败的还要重试）。"""
    keep = [it for it in (tasks or []) if it.get("state") != "完成"]
    n = len(tasks or []) - len(keep)
    if isinstance(tasks, list):
        tasks[:] = keep
    return n


def pending(tasks) -> list:
    """还该跑的：排队 / 下载中（壳重启后这两个状态都算没跑完）。"""
    return [it for it in (tasks or []) if it.get("state") in ("排队", "下载中")]


def fmt_size(n) -> str:
    """给这一页用的老一套：B → KB → MB → GB。和 overview 那边同一个口径。"""
    try:
        v = float(n or 0)
    except (TypeError, ValueError):
        return "0 B"
    for unit in ("B", "KB", "MB", "GB"):
        if v < 1024 or unit == "GB":
            return f"{v:.0f} {unit}" if unit == "B" else f"{v:.1f} {unit}"
        v /= 1024
    return f"{v:.1f} GB"


def fmt_speed(bps) -> str:
    s = fmt_size(bps)
    return "—" if not bps else s + "/s"


__all__ = ["FILE", "STATES", "load", "save", "add", "find", "update", "drop",
           "clear_done", "pending", "fmt_size", "fmt_speed"]
