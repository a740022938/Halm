# -*- coding: utf-8 -*-
"""下载前的三问（#40）：盘在不在、够不够、能不能写。

为什么单拎一个模块：这三问以前**没有一处问过**。用户在设置里写了
`D:\\AI-Models`，装到一台只有 C 盘的机器上，点「下载」→ `mkdir` 抛
`WinError 3`（找不到路径）→ 队列里那条留在「排队」，界面上零字提示
（#40 现场就是「点下载没任何反应」）。

口径（用户拍板，别改）：**不改默认目录**。用户写的路径照用户写的用，
只在点下载的那一刻把话说清、把退路摆出来，而且所有检查都在真发请求之前。
任何一问不过，都不许进「下载中」——否则就成了「失败也装着在跑」。
"""
from __future__ import annotations

import os
import shutil
from pathlib import Path


def human(n: float) -> str:
    """字节数说人话：1.4 GB / 812 MB。跟队列里那个 fmt_size 口径一致。"""
    try:
        n = float(n)
    except (TypeError, ValueError):
        return "?"
    if n < 1024:
        return f"{int(n)} B"
    for unit in ("KB", "MB", "GB", "TB"):
        n /= 1024.0
        if n < 1024 or unit == "TB":
            return f"{n:.1f} {unit}"
    return f"{n:.1f} TB"


def drive_exists(dest_dir: str) -> bool:
    """目标盘在不在。

    只看盘符：`D:\\AI-Models` 的第一个字节是 `D:`，而这台机器上没有 D 盘，
    那么 `Path("D:\\\\").exists()` 就是 False —— 这比去运气 `mkdir` 更快，
    也不会在别的盘上留下一串空目录。UNC 路径（`\\\\NAS\\...`）没有盘符，
    这关直接放行，交给后面的 mkdir 兜。
    """
    d = str(dest_dir or "").strip()
    if not d:
        return False
    if d.startswith("\\\\"):
        return True                      # UNC：没盘符可查
    drive = os.path.splitdrive(d)[0]
    if not drive:                        # 相对路径 / 盘符都取不到：别拦
        return True
    return Path(drive + os.sep).exists()


def precheck(dest_dir: str, need_bytes: int = 0) -> dict:
    """点下载之前问三件事。

    返回 dict：
      ok      —— 三问全过
      reason  —— `ok=False` 时是哪一问：no_drive / no_space / no_write
      detail  —— 一句能直接贴到卡片和日志上的话
      dir     —— 实际检查的目录（已展开的绝对路径）
      free    —— 该盘剩余字节；查不到是 None
      short   —— 还差多少字节（只有 no_space 时有意义）

    `need_bytes<=0` 表示「大小还不知道」，跳过第二问——宁可少拦一次，
    也不要因为一条 HEAD 没回来就把用户的下载摁死。
    """
    d = str(dest_dir or "").strip()
    if not d:
        return {"ok": False, "reason": "no_drive", "detail": "没给目录",
                "dir": "", "free": None, "short": 0}
    p = Path(d)

    # ① 盘在不在
    if not drive_exists(d):
        drive = os.path.splitdrive(d)[0] or d
        return {"ok": False, "reason": "no_drive",
                "detail": f"这台机器没有 {drive} 盘（目录：{d}）",
                "dir": d, "free": None, "short": 0}

    # ② 够不够（先量盘，再建目录：建目录本身要占 inode，但盘满了也会直接失败）
    free = None
    try:
        probe = p if p.exists() else p.parent
        while not probe.exists() and probe.parent != probe:
            probe = probe.parent
        free = int(shutil.disk_usage(str(probe)).free)
    except OSError:
        free = None
    if need_bytes and need_bytes > 0 and free is not None and free < int(need_bytes):
        return {"ok": False, "reason": "no_space",
                "detail": (f"空间不够：要 {human(need_bytes)}，"
                           f"这个盘只剩 {human(free)}（差 {human(need_bytes - free)}）"),
                "dir": d, "free": free, "short": int(need_bytes - free)}

    # ③ 能不能写：建出来 + 真写一个字节再删
    try:
        p.mkdir(parents=True, exist_ok=True)
        probe_file = p / ".wtest"
        probe_file.write_bytes(b"halm")
        probe_file.unlink()
    except OSError as e:
        return {"ok": False, "reason": "no_write",
                "detail": f"写不进去：{e}",
                "dir": d, "free": free, "short": 0}

    return {"ok": True, "reason": "", "detail": "", "dir": d, "free": free, "short": 0}
