# -*- mode: python ; coding: utf-8 -*-
"""FreeDL 后端打包（onedir，单独一个 exe）。

为什么要单独一个 exe，而不是塞进主壳：

1. 它本来就是个 HTTP 服务（`serve_forever`），跟 Qt 主线程分开跑最省心；
2. `server.py` 的 frozen 分支认 `<exe目录>\\app`，把 `app\\` 源码目录外挂旁边，
   源码态和打包态就是**同一套代码**，不用为打包再复制一份逻辑；
3. 壳对它的约定只有「一个 exe + 一组环境变量」，后端哪天要单独升级，
   换个 exe 就行，主壳不用重打。

不带 yt-dlp / ffmpeg：`job.find_ytdlp()` 优先找 `engines\\freedl\\tools\\yt-dlp.exe`，
真正的下载内核和编码器都在引擎包里，扩一条新站点不用重打后端。
"""
from pathlib import Path

ROOT = Path(SPECPATH).parent          # packaging/ 的上一级 = 项目根
APP = ROOT / "mcp" / "freedl" / "app"

a = Analysis(
    [str(APP / "server.py")],
    # server.py 里是平铺 import（import api / job / db ...），把 app 目录加进搜索路径
    pathex=[str(APP)],
    binaries=[],
    datas=[
        # index.html 是界面本体；打包态 app 目录会被外挂到 exe 旁边，
        # 这里再带一份进 _internal 属于兜底（外挂目录被人删了也还能看页面）
        (str(APP / "index.html"), "app"),
    ],
    hiddenimports=[],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[
        "tkinter",
        "PySide6",           # 后端不碰 GUI，带上就是白胖几百兆
        "shiboken6",
        "unittest",
        "pytest",
    ],
    noarchive=False,
    optimize=0,
)
pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="freedl-server",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
)

coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=False,
    upx_exclude=[],
    name="freedl-server",
)
