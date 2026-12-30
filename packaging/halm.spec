# -*- mode: python ; coding: utf-8 -*-
"""Halm 主壳打包（onedir）。

为什么不用 onefile：每次启动都要把几百兆解包到临时目录，慢、还容易被杀软拦；
而且「壳 / 引擎包 / 模型包」这套三层分发本来就要求目录式。

产物里**只有代码和 UI 资源**。用户看得见、改得动的东西（config/data/models/
engines/tools/var）由 build.ps1 在 exe 同级摆好，不进 _internal——理由见
core/infra/home.py 顶部的说明。
"""
import sys
from pathlib import Path

from PyInstaller.utils.hooks import collect_submodules

ROOT = Path(SPECPATH).parent          # packaging/ 的上一级 = 项目根
ICON = ROOT / "assets" / "icons" / "app.ico"

# core.agent / core.tools / mcp 里有一批**懒加载**入口（`__getattr__` +
# importlib.import_module）。PyInstaller 只看静态 import，看不到这些名字，
# 打出来就是「双击 → 找不到模块 → 一个红叉框」（首轮真踩：core.agent.prompt）。
# 所以按包整棵收进来，宁可多带十几兆，也不能让壳少一个模块。
HIDDEN = []
for _pkg in ("core", "ui", "mcp", "tools"):
    HIDDEN += collect_submodules(_pkg)

a = Analysis(
    [str(ROOT / "app.py")],
    pathex=[str(ROOT)],
    binaries=[],
    datas=[
        # theme.py 按 `本文件上三层 / assets` 找图标——打包后正好落在 _internal/assets
        (str(ROOT / "assets"), "assets"),
        # 插头侧车清单：core/mcpcfg.py 按 `本文件上两层 / mcp/manifests` 找
        (str(ROOT / "mcp" / "manifests"), "mcp/manifests"),
        # core/tools 必须作为**真文件**落进 _internal：域声明用 AST 读
        # `<域>/__init__.py`，加载器用 glob 扫 `*.py`。PyInstaller 默认把模块压进
        # PYZ，磁盘上就没有这些文件，一启动就 FileNotFoundError（首轮真踩）。
        (str(ROOT / "core" / "tools"), "core/tools"),
        # 浏览器包的入口脚本：它要被**引擎包自己那套 venv 的 python**当独立脚本跑，
        # 不能留在 PYZ 里。打包时不带它，点「安装浏览器」会直接报
        # 「壳里缺浏览器入口脚本」（core/browser_pack.py 里那句）。
        (str(ROOT / "core" / "browser_host.py"), "core"),
        (str(ROOT / "core" / "browser_url.py"), "core"),
    ],
    hiddenimports=HIDDEN,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[
        # 壳里没人用 tkinter；混进来只会多几十兆和一堆 Tcl 警告
        "tkinter",
        "unittest",          # 只在测试里用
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
    name="Halm",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=False,               # 桌面壳，不要黑框
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    icon=str(ICON) if ICON.is_file() else None,
)

coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=False,
    upx_exclude=[],
    name="Halm",
)
