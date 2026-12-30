# -*- coding: utf-8 -*-
"""引擎总览：把 manifest + 激活指针 + 版本目录拼成界面要的一行（S7m-2c-3）。

界面不该自己拼这些：哪个目录是一版引擎（`<tag>-<variant>`）、当前激活的是哪一版、
这一版占多大、这一版的 exe 在不在——这些判断散在三个文件里的话，卡片迟早会
和「切版」按钮各说一套。这一层只做**读**，不联网、不起进程，所以能直接测。

「现在活着没」不在这里：那是探活（`engine.health`）的事，要打网络，得放后台线程，
由界面那一层去问，这里只把问的地址（`url`）准备好。

**大小为什么要缓存（S7c-9）**：一版引擎里的 CUDA 包是几万个小文件，`os.walk` 走一遍
在真机上要几分钟。开个引擎中心被堵这么久不值当，所以 `dir_size` 收一份目录签名缓存：
签名没变（mtime + 顶层条目数）就直接用存下的数，变了的才重扫。界面上还可以先要
「不算，只给旧值」——后台再补，UI 线程一次都不许走进那几万个 stat。
"""
from __future__ import annotations

import json
import os
from pathlib import Path

from core.infra.engine import runtime_env

_UNITS = (("GB", 1024 ** 3), ("MB", 1024 ** 2), ("KB", 1024))


def parse_dir(dirname) -> tuple:
    """`b13735-cuda-12.4` → ("b13735", "cuda-12.4")；不是这形状就 ("", "")。

    只按**第一个**连字符切：版本标签里本来就可能带连字符（`b13735`），
    变体更会带（`cuda-12.4`），从后面切会把变体切碎。
    """
    s = str(dirname or "").strip()
    if "-" not in s:
        return ("", "")
    tag, variant = s.split("-", 1)
    tag, variant = tag.strip(), variant.strip()
    if not tag or not variant:
        return ("", "")
    return (tag, variant)


def dir_sig(path) -> list:
    """目录签名：mtime(ns) + 顶层条目数。

    引擎一版装好后内部基本不再动；重装、解压、删掉都会改这两样。指望它精确到
    「深处某个文件被换过」——为「大概多大」这一列多付几万次 stat，不划算。
    """
    try:
        st = os.stat(str(path))
        return [int(st.st_mtime_ns), len(os.listdir(str(path)))]
    except OSError:
        return [0, 0]           # silent-ok: 目录不在（正在删/改名）就当没算过，下次重扫


def dir_bytes(path) -> int:
    """真扫一遍整目录字节数。读不到的文件按 0 算——它可能正被下载器写着，不该让整表报错。"""
    total = 0
    for root, _dirs, files in os.walk(str(path)):
        for f in files:
            try:
                total += os.path.getsize(os.path.join(root, f))
            except OSError:
                continue        # silent-ok: 单个文件读不到（正被写/刚被删）不算整目录的错
    return total


def dir_size(path, cache=None, scan=True) -> int:
    """整目录字节数，可选走缓存。

    `cache` 是 `{路径: {"sig": [...], "size": 字节}}`：签名没变就直接用存下的数。
    `scan=False` 时**绝不真扫**——命中用缓存，没命中回 0，界面先画着，后台线程算完再补。
    不给 `cache` 就和以前完全一样：纯扫一遍（既有调用与测试不受影响）。
    """
    key = str(path)
    rec = cache.get(key) if cache is not None else None
    sig = dir_sig(key)
    if rec is not None and rec.get("sig") == sig:
        return int(rec.get("size") or 0)
    if cache is not None and not scan:
        return int((rec or {}).get("size") or 0)
    total = dir_bytes(key)
    if cache is not None:
        cache[key] = {"sig": sig, "size": total}
    return total


def load_cache(path) -> dict:
    """读落盘的目录大小缓存。坏了当空——这是加速用的，不是数据。"""
    try:
        with open(str(path), "r", encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}               # silent-ok: 缓存读不出来就重算一遍，不该让开页失败


def save_cache(path, cache) -> None:
    """写回缓存（先写临时名再 replace：别让半个文件把下次读坏）。"""
    try:
        p = Path(str(path))
        p.parent.mkdir(parents=True, exist_ok=True)
        tmp = p.with_name(p.name + ".tmp")
        tmp.write_text(json.dumps(cache, ensure_ascii=False), encoding="utf-8")
        os.replace(str(tmp), str(p))
    except OSError:
        pass                    # silent-ok: 写不进去只是下次多扫一遍，不该让开页失败


def fmt_size(n) -> str:
    """1.9 GB / 812 MB / 0 B。只留一位小数：这一列是「大概多大」，不是精确读数。"""
    try:
        n = float(n or 0)
    except (TypeError, ValueError):
        return "—"
    if n <= 0:
        return "0 B"
    for unit, base in _UNITS:
        if n >= base:
            v = n / base
            return f"{v:.1f} {unit}" if v < 10 else f"{v:.0f} {unit}"
    return f"{int(n)} B"


def describe(engine, manager, cache=None, scan=True) -> dict:
    """一台引擎现在长什么样（文件层）。

    返回的 `current` 是激活指针那一条（含这一版的目录、exe 在不在）；`versions`
    是新→旧的版本表，`current` 那行标 True——界面据此把「当前」胶囊挂在正确那行。

    `cache` / `scan` 见 `dir_size`：给 `cache` 且 `scan=False` 时这一趟不会扫盘，
    没算过的大小先记 0 并置 `sizing=True`，界面据此叫后台去补。
    """
    mf = engine.manifest
    out = {"name": mf.name, "label": mf.label or mf.name, "kind": mf.kind,
           "binary": mf.binary, "port": mf.port, "url": mf.url(),
           "health": mf.health, "note": mf.note, "deps": list(mf.deps),
           "params": [p.brief() for p in mf.params],
           "args": list(mf.args),
           "release": mf.release.brief() if mf.release else None,
           "runtime": mf.runtime.brief() if getattr(mf, "runtime", None) else None,
           "env": None,
           "current": None, "versions": [], "installed": False,
           "server_path": "", "server_ok": False, "used": 0, "used_text": "0 B",
           "sizing": False}

    if manager is None:
        return out

    if out["runtime"]:
        try:
            out["env"] = runtime_env.state(manager, mf.name)
        except Exception:                # silent-ok: 环境状态读不出来不该让整张卡画不出来
            out["env"] = None

    ptr = manager.current(mf.name)
    cur = manager.current_version(mf.name)
    cur_dir = f"{cur[0]}-{cur[1]}" if cur else ""
    if ptr:
        sp = str(ptr.get("server_path") or "")
        out["current"] = {"tag": cur[0] if cur else "", "variant": cur[1] if cur else "",
                          "dir": cur_dir, "server_path": sp,
                          "server_ok": bool(sp) and os.path.isfile(sp)}
        out["server_path"] = sp
        out["server_ok"] = out["current"]["server_ok"]

    rows = []
    for v in manager.versions(mf.name):
        tag, variant = parse_dir(v["dir"])
        if not tag:
            continue                # silent-ok: 不是版本目录（downloads/临时名）不算一版
        size = dir_size(v["path"], cache, scan)
        exe = manager.resolve_server_path(mf.name, tag, variant, mf.binary)
        rows.append({"dir": v["dir"], "tag": tag, "variant": variant,
                     "path": v["path"], "mtime": v["mtime"], "size": size,
                     "size_text": fmt_size(size),
                     "current": v["dir"] == cur_dir,
                     "exe_ok": bool(exe) and os.path.isfile(exe)})
    out["versions"] = rows
    out["installed"] = bool(rows)
    out["used"] = sum(r["size"] for r in rows)
    out["used_text"] = fmt_size(out["used"])

    # 这一趟有没有「该算但没算」的（只在不许扫盘时可能出现）
    if rows and cache is not None:
        out["sizing"] = any(
            (cache.get(str(r["path"])) or {}).get("sig") != dir_sig(r["path"]) for r in rows)
        if out["sizing"] and not out["used"]:
            out["used_text"] = "算着…"   # 别显示 0 B：让它看起来像「这版是空的」

    # 环境型引擎（ComfyUI 那类）没有版本目录，「装没装」看的是环境。
    # 不折算的话，它环境装好了、能起了，顶上指标还写「已装 2」——三台里少一台，
    # 用户会以为它没装上。
    if out["runtime"] and not rows:
        out["installed"] = bool((out["env"] or {}).get("installed"))
        if out["installed"]:
            try:
                rt = runtime_env.root_of(manager, mf.name)
                out["used"] = dir_size(str(rt), cache, scan)
                out["used_text"] = fmt_size(out["used"])
            except Exception:            # silent-ok: 量不到大小不影响「装了没」
                pass


    # 没有激活指针、但装了一版：能起（runtime 会按 manifest.exe 回退，界面照实说
    # 「还没选版本」而不是「没装」——这两件事不一样）
    if not cur and rows:
        out["server_path"] = ""
    return out


def describe_all(registry, manager=None, cache=None, scan=True) -> list:
    """一整页要的东西：每台一张卡 + 顶上那几颗数。"""
    items = []
    if registry is None:
        return items
    for e in registry.all():
        items.append(describe(e, manager, cache, scan))
    return items


def totals(items) -> dict:
    """顶上那排指标卡用的数（都能从 items 算出来，不编数）。"""
    items = list(items or [])
    return {
        "engines": len(items),
        "installed": sum(1 for i in items if i.get("installed")),
        "used": sum(int(i.get("used") or 0) for i in items),
        "versions": sum(len(i.get("versions") or []) for i in items),
    }


__all__ = ["parse_dir", "dir_sig", "dir_bytes", "dir_size",
           "load_cache", "save_cache", "fmt_size",
           "describe", "describe_all", "totals"]
