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

# `core.browser_host` 是**浏览器包自己那个进程**的入口，壳从不 import 它——
# 它是以「真文件」身份被 datas 拷进 `_internal/core/`、再由包内那套 venv 的 python
# 当脚本跑的（见 core/browser_pack.py）。
# 但上面这行 `collect_submodules("core")` 会把它收进 hiddenimports，PyInstaller 顺着
# 它的 `from PySide6.QtWebEngineWidgets import ...` 把整个 WebEngine 内核拖进产物：
# Qt6WebEngineCore.dll 194.8 MB + qtwebengine_devtools_resources.debug.pak 72.3 MB
# （S7m-2c-13l 实测：产物从 370 MB 级涨到 819 MB，一点用没有）。
# 所以显式剔除。壳里没有任何地方真 import QtWebEngine（只有注释和字符串）。
HIDDEN = [m for m in HIDDEN if m != "core.browser_host"]

a = Analysis(
    [str(ROOT / "app.py")],
    pathex=[str(ROOT)],
    binaries=[],
    datas=[
        # theme.py 按 `本文件上三层 / assets` 找图标——打包后正好落在 _internal/assets
        (str(ROOT / "assets"), "assets"),
        # 插头侧车清单：core/mcpcfg.py 按 `本文件上两层 / mcp/manifests` 找
        (str(ROOT / "mcp" / "manifests"), "mcp/manifests"),
        # 引擎清单（S7m-2c-13n）：registry.py 用 `本文件同层 / manifests` 找，
        # 冻结后就是 _internal/core/infra/engine/manifests。不带这一条，打包版
        # 引擎中心一台引擎都读不到，出图/对话全成「没有这台引擎」——实测踩过。
        (str(ROOT / "core" / "infra" / "engine" / "manifests"), "core/infra/engine/manifests"),
        # 模型清单（S7m-2c-13r）：modelpack.py 用 `本文件同层 / model_packs.json` 找。
        # 单独一个文件、不塞进 manifests/——registry 会把 manifests/*.json 全当引擎清单，
        # 塞进去会多出一台叫 models 的假引擎。不带这一条，打包版「模型」那一段整段不出现。
        (str(ROOT / "core" / "infra" / "engine" / "model_packs.json"), "core/infra/engine"),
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
        # ---- 瘦身（S7m-2c-13t）----
        # 壳是纯 Widgets 应用：没有任何 QQmlApplicationEngine / QQuickView。
        # 产物里那套 Qml+Quick（Qt6Qml 系 12.8 MB）是 Qt6VirtualKeyboard 拖进来的，
        # 而虚拟键盘是触摸屏软键盘，桌面壳用不上。
        "PySide6.QtQml",
        "PySide6.QtQuick",
        "PySide6.QtQuickWidgets",
        "PySide6.QtQuickControls2",
        "PySide6.QtVirtualKeyboard",
        # QtPdf 4.4 MB：壳里 PDF 走 pymupdf 渲染，没人 import QtPdf。
        "PySide6.QtPdf",
        "PySide6.QtPdfWidgets",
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
