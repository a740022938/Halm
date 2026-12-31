# -*- coding: utf-8 -*-
"""出厂态：把壳拨回「刚拿到手」的两档力气。

两件事，杀伤力差一个量级，叫法也别混：

* `reset_settings()` —— **只动设置**。删 `config/config.json` 和它的自动备份，
  会话、附件、轨迹、记忆、浏览器登录态、下载历史一个字节不碰。
  壳下次启动会用 `config/defaults.json` 重建一份出厂配置。
* `reset_all()` —— **连记录一起清**，等于换了台新电脑。会话、附件、轨迹、记忆、
  手机票、浏览器 profile、下载库、日志、临时区全清，配置也回到出厂。

**为什么出厂不当场删。** 壳此刻正开着 `data/` 里的会话库、日志、浏览器档案，
Windows 上删不掉自己正占着的文件；清到一半崩掉还会剩个半拉子（那比不清更糟）。
所以它只做两件事：先把能备的备份掉，再在 `var/factory-reset.pending` 挂个号。
真正删的那一下交给**下一次启动、界面起来之前**（`app.py` 里，拿到单实例锁之后、
日志还没开文件之前）——那是唯一能干净删掉的时刻。

**备份落在哪。** `<壳根>-factory-backup/`，故意在壳根**外面**：
放里面会被下一次清零顺手删掉，也会被塞进产物发给别人。
"""
from __future__ import annotations

import json
import os
import shutil
import sys
import time
import zipfile
from pathlib import Path

from core.infra import home

# 清内容、留目录（代码里有些地方假定 data/ var/ 就在）
CLEAR_DIRS = ("config/archive", "data", "var")
# 删掉：壳下次启动用 defaults.json 重建
CLEAR_FILES = ("config/config.json",)
# 一根头发都不动
KEEP = ("config/defaults.json", "config/models.manifest.json", "models", "tools", "engines")

# autobak 按前缀扫，不写死 0/1/2（AUTO_KEEP 以后改了就漏）
AUTOBAK = "config.json.autobak-*"


# ---------------------------------------------------------------- 路径

def _root() -> Path:
    return Path(home.ROOT)


def _pending_file() -> Path:
    return _root() / "var" / "factory-reset.pending"


def _backup_root() -> Path:
    r = _root()
    return r.parent / (r.name + "-factory-backup")


def backup_dir() -> Path:
    """备份落在哪（设置页要把它写给人看）。"""
    return _backup_root()


# ---------------------------------------------------------------- 盘点

def _inside_keep(p: Path, root: Path) -> bool:
    rp = p.resolve()
    for k in KEEP:
        kp = (root / k).resolve()
        if rp == kp or kp in rp.parents:
            return True
    return False


def _stat(p: Path) -> tuple:
    if p.is_file():
        try:
            return 1, p.stat().st_size
        except OSError:                       # silent-ok: 数不出来当 0，不能因为统计失败就不让清
            return 1, 0
    n = sz = 0
    for cur, _d, fs in os.walk(p):
        for f in fs:
            n += 1
            try:
                sz += os.path.getsize(os.path.join(cur, f))
            except OSError:                   # silent-ok: 同上，单个文件读不到就跳过
                continue
    return n, sz


def plan(kind: str = "all") -> dict:
    """要清什么：kind ∈ all | settings。只读，不动盘。"""
    root = _root()
    items = []

    def add(p: Path, k: str):
        rel = p.relative_to(root).as_posix()
        n, sz = _stat(p)
        items.append({"path": str(p), "rel": rel, "kind": k, "files": n, "bytes": sz})

    if kind == "all":
        for rel in CLEAR_DIRS:
            p = root / rel
            if p.exists() and not _inside_keep(p, root):
                add(p, "dir")

    for rel in CLEAR_FILES:
        p = root / rel
        if p.is_file():
            add(p, "file")

    cfg_dir = root / "config"
    if cfg_dir.is_dir():
        for p in sorted(cfg_dir.glob(AUTOBAK)):
            if p.is_file():
                add(p, "file")

    return {"root": str(root), "kind": kind, "items": items,
            "files": sum(i["files"] for i in items),
            "bytes": sum(i["bytes"] for i in items)}


# ---------------------------------------------------------------- 备份

def backup(items: list, tag: str, log=None) -> Path:
    """把 items 里列到的东西压成一个 zip，落在壳根外面。"""
    d = _backup_root()
    d.mkdir(parents=True, exist_ok=True)
    root = _root()
    zp = d / (time.strftime("%Y%m%d-%H%M%S") + "-" + tag + ".zip")
    if log:
        log("备份到 %s" % zp)
    with zipfile.ZipFile(zp, "w", zipfile.ZIP_DEFLATED, compresslevel=6) as z:
        for it in items:
            p = Path(it["path"])
            if it["kind"] == "file":
                try:
                    z.write(p, str(p.relative_to(root)))
                except OSError:               # silent-ok: 锁着的单个文件备不到就算了，别让整次备份失败
                    continue
                continue
            for cur, _dd, fs in os.walk(p):
                for f in fs:
                    fp = Path(cur) / f
                    try:
                        z.write(fp, str(fp.relative_to(root)))
                    except OSError:           # silent-ok: 浏览器 profile 里有进程占着的文件，跳过它继续备
                        continue
    return zp


# ---------------------------------------------------------------- 删

def _unlink(p: Path) -> None:
    try:
        p.unlink()
    except PermissionError:
        os.chmod(p, 0o666)
        p.unlink()


def _force(func, path, _exc) -> None:
    """rmtree 的回调：只读文件先解锁再删（浏览器 profile 里常见）。"""
    try:
        os.chmod(path, 0o666)
        func(path)
    except OSError:                           # silent-ok: 真删不掉（进程占着）留给上层记账，不中断整批
        pass


def _rmtree(p: Path) -> None:
    """shutil.rmtree 的跨版本包装：3.12 起 onerror 换成 onexc，签名一样。"""
    if sys.version_info >= (3, 12):
        shutil.rmtree(p, onexc=_force)
    else:
        shutil.rmtree(p, onerror=_force)


# ---------------------------------------------------------------- 设置

def reset_settings(log=None) -> dict:
    """只重置设置。**不碰 data/**，可反复点。"""
    p = plan("settings")
    if not p["items"]:
        return {"ok": True, "removed": [], "backup": "",
                "why": "已经是出厂设置（config.json 本来就不在）"}
    zp = backup(p["items"], "settings", log)
    removed, failed = [], []
    for it in p["items"]:
        try:
            _unlink(Path(it["path"]))
            removed.append(it["rel"])
        except OSError as e:                  # noqa: BLE001
            failed.append("%s（%s）" % (it["rel"], e))
    return {"ok": not failed, "removed": removed, "failed": failed,
            "backup": str(zp), "files": p["files"], "bytes": p["bytes"],
            "why": "" if not failed else "有 %d 个文件删不掉：%s" % (len(failed), "；".join(failed))}


# ---------------------------------------------------------------- 出厂

def reset_all(log=None) -> dict:
    """挂号 + 备份。**当场不删**——真正的删在下次启动、界面之前。"""
    p = plan("all")
    if not p["items"]:
        return {"ok": True, "pending": "", "backup": "", "files": 0, "bytes": 0,
                "why": "已经是出厂态，没什么可清"}
    zp = backup(p["items"], "factory", log)
    pf = _pending_file()
    pf.parent.mkdir(parents=True, exist_ok=True)
    pf.write_text(json.dumps({
        "at": time.strftime("%Y-%m-%d %H:%M:%S"),
        "ts": round(time.time(), 3),
        "backup": str(zp),
        "files": p["files"],
        "bytes": p["bytes"],
    }, ensure_ascii=False, indent=1), "utf-8")
    return {"ok": True, "pending": str(pf), "backup": str(zp),
            "files": p["files"], "bytes": p["bytes"], "why": ""}


def pending() -> dict | None:
    """有没有挂着的出厂重置。坏文件也当「有」——用户点过，就该清。"""
    pf = _pending_file()
    if not pf.is_file():
        return None
    try:
        info = json.loads(pf.read_text("utf-8"))
        return info if isinstance(info, dict) else {"broken": True}
    except (OSError, ValueError):             # silent-ok: 标记文件写坏了也要照清，不能因为读不出来就当没点过
        return {"broken": True}


def _clear(skip: tuple = ()) -> tuple:
    """按 plan("all") 真删。返回 (cleared, failed)。skip 里的路径不动。"""
    root = _root()
    skipped = {Path(p).resolve() for p in skip if p}
    cleared, failed = [], []

    for rel in CLEAR_DIRS:
        p = root / rel
        if not p.exists() or _inside_keep(p, root):
            continue
        for child in list(p.iterdir()):
            if child.resolve() in skipped:
                continue
            if _inside_keep(child, root):
                continue
            try:
                if child.is_dir():
                    _rmtree(child)
                else:
                    _unlink(child)
            except OSError as e:                     # noqa: BLE001
                failed.append("%s（%s）" % (child.name, e))
        cleared.append(rel)

    for rel in CLEAR_FILES:
        p = root / rel
        if p.is_file():
            try:
                _unlink(p)
                cleared.append(rel)
            except OSError as e:                     # noqa: BLE001
                failed.append("%s（%s）" % (rel, e))

    cfg_dir = root / "config"
    if cfg_dir.is_dir():
        for q in sorted(cfg_dir.glob(AUTOBAK)):
            try:
                _unlink(q)
                cleared.append(q.relative_to(root).as_posix())
            except OSError as e:                     # noqa: BLE001
                failed.append("%s（%s）" % (q.name, e))
    return cleared, failed


def apply_now(log=print) -> dict:
    """不挂号、当场清（命令行用；打包前那一次就是这条路）。

    设置里那颗按钮**不走这里**——那时壳正占着 data/，Windows 不让删自己开着的东西，
    所以它只能挂号，等下次启动走 `apply_pending()`。
    """
    p = plan("all")
    if not p["items"]:
        return {"ok": True, "cleared": [], "failed": [], "files": 0,
                "summary": "已经是出厂态，没什么可清"}
    cleared, failed = _clear()
    return _finish(p["files"], p["bytes"], "", cleared, failed, log)


def apply_pending(log=print) -> dict:
    """真删。只在启动早期调（界面未建、日志未开文件）。"""
    info = pending()
    if info is None:
        return {"ok": True, "cleared": [], "failed": [], "backup": "",
                "summary": "没有待办的出厂重置"}
    pf = _pending_file()
    # 标记自己留到最后删：清到一半断了，下次还能接着清（宁可多清一遍也不能留着不清）
    cleared, failed = _clear(skip=(pf,))
    try:
        pf.unlink()
    except OSError:                                  # silent-ok: 同上，下次会再清一遍
        pass
    return _finish(int(info.get("files") or 0), int(info.get("bytes") or 0),
                   str(info.get("backup") or ""), cleared, failed, log)


def _finish(files: int, nbytes: int, backup_path: str, cleared: list,
            failed: list, log) -> dict:
    root = _root()
    # 该留的必须在：不在就是清过头了，得说出来（备份路径一并给）
    lost = [k for k in ("config/defaults.json", "config/models.manifest.json",
                        "models", "tools") if not (root / k).exists()]
    summary = "出厂重置完成：清了 %d 个文件（%.1f MB），备份 %s" % (
        files, nbytes / 1048576, backup_path or "（没备成）")
    if failed:
        summary += "；%d 个没删掉" % len(failed)
    if lost:
        summary += "；!! 该留的没了：%s" % ", ".join(lost)
    if log:
        log(summary)
    return {"ok": not lost, "cleared": cleared, "failed": failed,
            "backup": backup_path, "files": files, "summary": summary}
