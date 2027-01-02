# -*- mode: powershell ; coding: utf-8 -*-
<#
.SYNOPSIS
    把 Halm 打成一个目录（exe 双击就能跑），并在旁边摆好用户层。

.DESCRIPTION
    三层分发里的「第一层」：壳本身（代码 + Qt + UI 资源）。
    引擎包、模型包都不在这里，按需另外装——所以这个目录应该只有几百兆，
    而不是几个 G。

    产出的形状（dist\Halm\）：

        Halm.exe              主壳
        _internal\            PyInstaller 私货（代码 / Qt / DLL）
        freedl\              下载器后端
          freedl-server.exe
          _internal\
          app\               后端源码（外挂，server.py 自己认这个目录）
        config\              配置（defaults / manifest / 你的 config.json）
        data\                用户数据（对话、日志、下载器库）
        models\              模型仓（可指向别的盘）
        engines\             引擎包（安装器负责往里放，这里先给个空位）
        tools\               用户自己的工具
        var\                 临时与日志

    为什么要摆这些空目录：`core/infra/home.py` 把「壳根」定成 exe 所在目录，
    数据一律落在这一层。目录不存在时各模块会自己建，但先摆好能让「哪个是用户
    数据、哪个是程序」一眼看出来——升级时只覆盖 exe 和 _internal，这几个目录不动。

.PARAMETER NoSmoke
    跳过冒烟（只打包，不启动）。

.PARAMETER Engines
    把现役引擎目录用 junction 接到产物里（默认接：本机测试期省掉一次冷装）。
    用 `-Engines None` 可以只打包不带引擎，模拟「只装了壳」的新机器。

.PARAMETER YouTubeCore
    下载内核里连 YouTube 那套（pot 43.7 MB + deno 96.5 MB）一起带上。
    默认不带：它只决定 YouTube 能不能下到正片，不是「能下东西」的前提；
    要下 YouTube 的人本来就得自己有代理，界面上的「🧩 YouTube 组件」按需补即可。
#>
param(
    [switch]$NoSmoke,
    [string]$Engines = "link",
    [switch]$YouTubeCore
)

$ErrorActionPreference = "Stop"
Set-Location -LiteralPath (Split-Path -Parent $PSScriptRoot)

$Root = (Get-Location).Path
$Py   = Join-Path $Root "venv\Scripts\python.exe"
$Out  = Join-Path $Root "build\exe"
$Dist = Join-Path $Out "dist\Halm"

if (-not (Test-Path -LiteralPath $Py)) { throw "找不到解释器：$Py" }

function Step($msg) { Write-Host ""; Write-Host "== $msg ==" -ForegroundColor Cyan }

# 引擎包搬家用。$SkipLinks 只搬真目录：engines\freedl 是 junction，
# 每次打包都由「接引擎」那步重建，搬来搬去没意义还容易踩 reparse point 的坑。
function Move-EngineItems($From, $To, [switch]$SkipLinks) {
    if (-not (Test-Path -LiteralPath $From)) { return 0 }
    New-Item -ItemType Directory -Path $To -Force | Out-Null
    $moved = 0
    Get-ChildItem -LiteralPath $From -Force | ForEach-Object {
        if ($SkipLinks -and ($_.Attributes -band [System.IO.FileAttributes]::ReparsePoint)) {
            Write-Host ("  跳过链接：{0}" -f $_.Name)
            return
        }
        Move-Item -LiteralPath $_.FullName -Destination $To -Force
        $moved++
    }
    return $moved
}

$EngKeep = Join-Path $Root "build\engines-keep"

Step "清场（引擎包先搬出去，打完再搬回来）"
# 上一版装过的引擎包不该跟着清场一起删：sd-server 1.3 GB、浏览器包 662 MB，
# 每打一次包就重下一次谁也受不了（13s / 13t 两轮都吃了这个亏）。
# 所以清场前把 dist\Halm\engines 下的真目录搬到 build\engines-keep——它在
# $Out 之外，躲得开 Remove-Item $Out -Recurse；打完再搬回去。
if (Test-Path -LiteralPath $EngKeep) {
    # 上次打包中途挂了，引擎包还留在 keep 里：先并回旧产物，再统一走下面的流程
    $back = Move-EngineItems $EngKeep (Join-Path $Dist "engines")
    if ($back -gt 0) { Write-Host ("上次留存的引擎包已并回：{0} 项" -f $back) -ForegroundColor Yellow }
    Remove-Item -LiteralPath $EngKeep -Recurse -Force -ErrorAction SilentlyContinue
}
if (Test-Path -LiteralPath (Join-Path $Dist "engines")) {
    $movedOut = Move-EngineItems (Join-Path $Dist "engines") $EngKeep -SkipLinks
    if ($movedOut -gt 0) { Write-Host ("引擎包已搬出 {0} 项 → {1}" -f $movedOut, $EngKeep) }
    else { Write-Host "没有装过引擎包（干净壳）" }
}
# 上一次的壳如果刚被杀掉，浏览器包的 WebEngine 子进程还要一两秒才放句柄，
# 这时候直接删 data\browser\cache 会报「目录不是空的」（2026-12-31 撞过两次）。
# 所以重试三轮，别让人肉再跑一遍。
if (Test-Path -LiteralPath $Out) {
    $cleared = $false
    for ($attempt = 1; $attempt -le 3; $attempt++) {
        try {
            Remove-Item -LiteralPath $Out -Recurse -Force -ErrorAction Stop
            $cleared = $true
            break
        } catch {
            Write-Host ("清场第 {0} 次没成（{1}），等 2 秒再来" -f $attempt, $_.Exception.Message) -ForegroundColor Yellow
            Get-Process Halm -ErrorAction SilentlyContinue | Stop-Process -Force
            Start-Sleep -Seconds 2
        }
    }
    if (-not $cleared) { throw "清场失败：$Out 删不掉，先关掉所有 Halm / 浏览器窗口再试" }
}
New-Item -ItemType Directory -Path $Out -Force | Out-Null

Step "打主壳（Halm.exe）"
& $Py -m PyInstaller --noconfirm --clean `
    --distpath (Join-Path $Out "dist") `
    --workpath (Join-Path $Out "work\halm") `
    (Join-Path $Root "packaging\halm.spec")
if ($LASTEXITCODE -ne 0) { throw "主壳打包失败（exit $LASTEXITCODE）" }

Step "打下载器后端（freedl-server.exe）"
& $Py -m PyInstaller --noconfirm --clean `
    --distpath (Join-Path $Out "dist-freedl") `
    --workpath (Join-Path $Out "work\freedl") `
    (Join-Path $Root "packaging\freedl.spec")
if ($LASTEXITCODE -ne 0) { throw "后端打包失败（exit $LASTEXITCODE）" }

Step "拼装：后端挪到壳根的 freedl\ 下"
$FdSrc = Join-Path $Out "dist-freedl\freedl-server"
$FdDst = Join-Path $Dist "freedl"
New-Item -ItemType Directory -Path $FdDst -Force | Out-Null
Copy-Item -Path (Join-Path $FdSrc "*") -Destination $FdDst -Recurse -Force

# 后端源码外挂：server.py 的 frozen 分支认 <exe目录>\app，把 .py 和界面放这儿
$AppDst = Join-Path $FdDst "app"
New-Item -ItemType Directory -Path $AppDst -Force | Out-Null
Get-ChildItem -LiteralPath (Join-Path $Root "mcp\freedl\app") -File |
    Where-Object { $_.Extension -in ".py", ".html", ".json", ".txt" } |
    Copy-Item -Destination $AppDst -Force

Step "放插头脚本（exe 根\mcp）"
# 插头由 `{py} {shell}/mcp/xxx_server.py` 拉起；打包后 {py} 是 Halm.exe，
# 它靠 app.py 的「第一个参数是 .py」分支用 runpy 替跑这个脚本。
# 所以这几个 .py 必须是**真文件**落在 `{shell}=exe 根` 下，不能只在 _internal 里。
$McpDst = Join-Path $Dist "mcp"
New-Item -ItemType Directory -Path $McpDst -Force | Out-Null
Get-ChildItem -LiteralPath (Join-Path $Root "mcp") -File -Filter *.py |
    Copy-Item -Destination $McpDst -Force

# _internal\core\tools 是 spec 整目录带进来的，顺手清掉编译缓存（省几兆，也免得两份 pyc 打架）
$ToolsCache = Join-Path $Dist "_internal\core\tools\__pycache__"
if (Test-Path -LiteralPath $ToolsCache) { Remove-Item -LiteralPath $ToolsCache -Recurse -Force }

Step "摆用户层目录"
$dirs = @(
    "config", "data", "data\freedl", "data\runs",
    "models", "models\incoming",
    "engines", "tools",
    "var", "var\log"
)
foreach ($d in $dirs) { New-Item -ItemType Directory -Path (Join-Path $Dist $d) -Force | Out-Null }

# 出厂配置：defaults.json 是内置默认值，manifest 是「模型按类型落」的权威表，
# 两个都必须跟着走，少了下载页就不知道往哪归位。
Copy-Item -LiteralPath (Join-Path $Root "config\defaults.json") -Destination (Join-Path $Dist "config") -Force
Copy-Item -LiteralPath (Join-Path $Root "config\models.manifest.json") -Destination (Join-Path $Dist "config") -Force
Copy-Item -LiteralPath (Join-Path $Root "config\components.manifest.json") -Destination (Join-Path $Dist "config") -Force

# 产物里不放现役 config.json：它带着加密后的 key、作者本机路径和各服务商地址。
# 打包版首启动由默认值现拼一份（#51 同一条口径：交付物不夹带作者私货）。

# 下载器配置：**现拼一份出厂值**，不再拷现役那份。
#
# 现役 `data\freedl\config.json` 里全是作者机器上的东西——桌面路径、
# `D:\Halm` 下的 cookies/ffmpeg 绝对路径，还有迅雷云盘的 `xl_cookie` /
# `xl_captcha` / `xl_pass_token`（账号凭据）。这些一旦跟着产物走进虚拟机，
# 既是「在别人机器上指不到地方」，也是实打实的私货外泄（S10-4 现场抓到）。
#
# 权威默认值只有一处：`mcp\freedl\app\job.py::DEFAULT_CFG`。这里直接 import 它，
# 只覆盖两件事——`port` 跟壳的 `core/freedl.py` 对齐到 18787（默认值 8787 是
# 独立版的口径，两边不一致会让壳探不到后端），`hf_dir` 指到产物自己的 models。
$PyFdCfg = @'
import json, sys, os
app_dir, dst, hf_dir = sys.argv[1], sys.argv[2], sys.argv[3]
sys.path.insert(0, app_dir)
import job
cfg = dict(job.DEFAULT_CFG)
cfg["port"] = 18787                  # 与 core/freedl.py 的兜底端口一致
# download_dir / hf_dir 一律留空：DEFAULT_CFG 里的 download_dir 是
# expanduser("~") 拼出来的，在作者机上就是 C:\Users\卷王\...，写进包里换台机器
# 就指不到地方。留空后 job.load_cfg() 会在**目标机首启动时**自己补：
# download_dir 补成 <用户>/Downloads/FreeDL，hf_dir 走 model_root() → <宿主>/models。
cfg["download_dir"] = ""
cfg["hf_dir"] = ""
os.makedirs(os.path.dirname(dst), exist_ok=True)
with open(dst, "w", encoding="utf-8", newline="\n") as f:
    json.dump(cfg, f, ensure_ascii=False, indent=2)
leak = [k for k, v in cfg.items() if isinstance(v, str) and ("D:\\Halm" in v or "卷王" in v)]
print("下载器出厂配置：%d 项  port=%s  hf_dir=%s  私货键=%s"
      % (len(cfg), cfg["port"], cfg["hf_dir"], leak or "无"))
'@
& $Py -c $PyFdCfg (Join-Path $Root "mcp\freedl\app") (Join-Path $Dist "data\freedl\config.json") (Join-Path $Dist "models")

Step "产出配置：只留纯内置"
# 产物的定位是「纯内置壳」：85 个内置工具都在 core/tools 里，不依赖任何外部进程。
# 插头（浏览器 / 磁盘 / 下载器 / 虚拟酒厂 / demo / 工具箱Pro 那台）都是独立进程、
# 独立技术栈，测试版一律不启用——列表里不留、开机也不拉起。
#
# 只改产物这份 config.json，仓库里那份不动：日常驾驶还在用它们。
# 想加回来：设置 → 插头 → 从预设里加一台即可（`{py}` 在打包态由 app.py 的
# runpy 分支兜住，见该文件顶部注释）。
$PyPure = @'
import json, sys
p = sys.argv[1]
with open(p, encoding="utf-8-sig") as f:
    cfg = json.load(f)
servers = (cfg.get("mcp") or {}).get("servers") or {}
dropped = sorted(servers)
cfg.setdefault("mcp", {})["servers"] = {}
with open(p, "w", encoding="utf-8", newline="\n") as f:
    json.dump(cfg, f, ensure_ascii=False, indent=2)
print("已剔除插头：", ", ".join(dropped) or "（本来就没有）")
'@
$CfgOut = Join-Path $Dist "config\config.json"
if (Test-Path -LiteralPath $CfgOut) {
    & $Py -c $PyPure $CfgOut
} else {
    # #51 之后产物里没有现役 config.json（不夹带作者私货），首启动由默认值现拼。
    # 默认值本来就是「纯内置、零插头」，这一步自然不用做。
    Write-Host "产物没有 config.json（首启动由默认值现拼）——剔除插头这步跳过" -ForegroundColor Yellow
}

Step "带建环境用的 python"
# 打包态 `sys.executable` 是 Halm.exe；拿它 `-m venv` 会**再拉起一个壳实例**并挂住
# （2026-12-31 在 dist 里点「安装浏览器」现场撞过）。所以壳根本身照一份母本解释器
# （约 45 MB / 1217 文件），`core/infra/engine/runtime_env.own_python()` 只认它。
# 引擎 runtime（ComfyUI 那类）和浏览器包建 venv 都走这一份。
$PyBase = Join-Path $Root "venv\_base\python313"
if (-not (Test-Path -LiteralPath (Join-Path $PyBase "python.exe"))) { throw "找不到母本解释器：$PyBase" }
$PyDst = Join-Path $Dist "python"
& robocopy $PyBase $PyDst /E /NFL /NDL /NJH /NJS /NP /R:1 /W:1 | Out-Null
if ($LASTEXITCODE -ge 8) { throw "拷母本解释器失败（robocopy exit $LASTEXITCODE）" }
Write-Host "已带 python：$PyBase → $PyDst"

Step "把留存的引擎包搬回"
# 和「清场」里搬出去那一步配对：装过的引擎包原样回来，重打包不用重下。
if (Test-Path -LiteralPath $EngKeep) {
    $backIn = Move-EngineItems $EngKeep (Join-Path $Dist "engines")
    Remove-Item -LiteralPath $EngKeep -Recurse -Force -ErrorAction SilentlyContinue
    if ($backIn -gt 0) { Write-Host ("搬回 {0} 项引擎包（这次不用重下）" -f $backIn) -ForegroundColor Green }
    else { Write-Host "留存的引擎包是空的" }
} else {
    Write-Host "没有留存的引擎包（干净壳）"
}

Step "接引擎"
if ($Engines -eq "link") {
    $SrcEng = Join-Path $Root "engines\freedl"
    $DstEng = Join-Path $Dist "engines\freedl"
    if (Test-Path -LiteralPath $DstEng) { Remove-Item -LiteralPath $DstEng -Recurse -Force }
    if (Test-Path -LiteralPath $SrcEng) {
        & cmd /c mklink /J "$DstEng" "$SrcEng" | Out-Null
        Write-Host "已 junction：$DstEng -> $SrcEng"
    } else {
        Write-Host "现役引擎目录不存在，跳过" -ForegroundColor Yellow
    }
} else {
    Write-Host "按参数不接引擎（模拟只装壳的新机器）"
}

Step "带下载内核（yt-dlp / ffmpeg）"
# 「装了壳却下不了东西」就是这么来的：`engines\freedl\tools` 在源码态是个 junction
# 指向作者机器的 `D:\Halm\engines\freedl`，打进压缩包就只剩一个指不到的链接，
# 到虚拟机里 yt-dlp.exe / ffmpeg 一个都没有 → 界面上点下载直接失败（用户 2027-01-02 报的）。
# 所以不接引擎（干净壳）时，把内核**真文件**铺进来；接了引擎（junction）时跳过——
# 往 junction 里 robocopy 等于往作者仓库里写。
#
# S10-5：YouTube 那套（pot 43.7 MB + deno 96.5 MB）默认**不带**——它不是「能下东西」的
# 前提，只决定 YouTube 能不能下到正片（缺了只出 storyboard）。带上去等于让所有人先背
# 140 MB，而真要下 YouTube 的人本来就得自己有代理。所以默认只铺 yt-dlp + ffmpeg，
# 谁要谁在 FreeDL 页点「🧩 YouTube 组件」按需补，或用 `-YouTubeCore` 打自用包。
if ($Engines -eq "link") {
    Write-Host "已 junction 到现役引擎目录，内核跟着那边走，不再复制"
} else {
    $CoreSrc = Join-Path $Root "engines\freedl\tools"
    $CoreDst = Join-Path $Dist "engines\freedl\tools"
    if (-not (Test-Path -LiteralPath $CoreSrc)) { throw "找不到下载内核源：$CoreSrc" }
    New-Item -ItemType Directory -Path $CoreDst -Force | Out-Null
    $coreArgs = @($CoreSrc, $CoreDst, "/E", "/NFL", "/NDL", "/NJH", "/NJS", "/NP",
                  "/XF", "*.log", "/R:1", "/W:1")
    if (-not $YouTubeCore) { $coreArgs += @("/XD", "pot", "deno") }
    & robocopy @coreArgs | Out-Null
    if ($LASTEXITCODE -ge 8) { throw "铺下载内核失败（robocopy exit $LASTEXITCODE）" }
    $coreMust = @("yt-dlp.exe", "ffmpeg\bin\ffmpeg.exe")
    if ($YouTubeCore) { $coreMust += @("pot\bgutil-pot.exe", "deno\deno.exe") }
    $coreMiss = @($coreMust | Where-Object { -not (Test-Path -LiteralPath (Join-Path $CoreDst $_)) })
    if ($coreMiss.Count -gt 0) { throw ("下载内核缺件：" + ($coreMiss -join ", ")) }
    $coreSize = (Get-ChildItem -LiteralPath $CoreDst -Recurse -File | Measure-Object -Property Length -Sum).Sum
    $what = if ($YouTubeCore) { "yt-dlp + ffmpeg + pot + deno" } else { "yt-dlp + ffmpeg（YouTube 组件按需补）" }
    Write-Host ("已带下载内核：{0:N1} MB（{1}）" -f ($coreSize / 1MB), $what)
}

Step "瘦身（剔用不上的部件）"
# S7m-2c-13t：壳里有一大块是「装进来了，但一行都没调」的东西。
# 最大的三笔：pymupdf 自带的 12 个 .onnx 排版/表格识别模型（48 MB，core/ocr.py
# 只用它渲染 PDF 页面，从不做 AI 布局分析）、Qt 七国语言翻译（7 MB）、
# Qml+Quick+Pdf+虚拟键盘那一套（17 MB，纯 Widgets 壳用不上）。
# 下面按文件层落刀，spec 的 excludes 只是提前少收集，两道一起才稳。
$Internal = Join-Path $Dist "_internal"
$sizeBefore = (Get-ChildItem -LiteralPath $Dist -Recurse -File -ErrorAction SilentlyContinue |
               Measure-Object -Property Length -Sum).Sum

$Mu = Join-Path $Internal "pymupdf"
if (Test-Path -LiteralPath $Mu) {
    # pymupdf\layout：16 个 .onnx（48.9 MB），是 PyMuPDF 的 AI 版面/表格识别模型，
    #   只有在调 `Page.get_layout()` 时才延迟导入（源码里 `_optional_modules` 那一套）。
    #   core/ocr.py 只用 pymupdf 把 PDF 页渲染成图，一辈子走不到那儿。
    # pymupdf\mupdf-devel：6.5 MB 的 C 头文件和导入库，运行时只认 dll。
    foreach ($d in @("layout", "mupdf-devel")) {
        $p = Join-Path $Mu $d
        if (Test-Path -LiteralPath $p) { Remove-Item -LiteralPath $p -Recurse -Force }
    }
    foreach ($n in @("mupdfcpp64.lib")) {
        $p = Join-Path $Mu $n
        if (Test-Path -LiteralPath $p) { Remove-Item -LiteralPath $p -Force }
    }
}

$Tr = Join-Path $Internal "PySide6\translations"
if (Test-Path -LiteralPath $Tr) {
    Get-ChildItem -LiteralPath $Tr -File -ErrorAction SilentlyContinue |
        Where-Object { $_.Name -notmatch "_zh_CN\.qm$" } |
        Remove-Item -Force
}

$Img = Join-Path $Internal "PySide6\plugins\imageformats"
if (Test-Path -LiteralPath $Img) {
    # qpdf.dll 是把 PDF 当图片渲染的插件，它依赖已剔掉的 Qt6Pdf，留着只会刷加载失败
    foreach ($n in @("qicns.dll", "qtga.dll", "qtiff.dll", "qwbmp.dll", "qpdf.dll")) {
        $p = Join-Path $Img $n
        if (Test-Path -LiteralPath $p) { Remove-Item -LiteralPath $p -Force }
    }
}

$Sk = Join-Path $Internal "PySide6"
if (Test-Path -LiteralPath $Sk) {
    Get-ChildItem -LiteralPath $Sk -File -ErrorAction SilentlyContinue |
        Where-Object { $_.Name -match "^(Qt6(Qml|Quick|Pdf|VirtualKeyboard)\w*|Qt(Qml|Quick|Pdf)\w*)\.(dll|pyd)$" } |
        Remove-Item -Force
}

# 自检：这几样是壳的命根子（界面 / 媒体播放 / 软件 OpenGL 兜底 / 平台插件）。
# 删多了一个，宁可当场打包失败，也别等到装到别人机器上才炸。
$must = @(
    "PySide6\Qt6Core.dll", "PySide6\Qt6Gui.dll", "PySide6\Qt6Widgets.dll",
    "PySide6\Qt6Network.dll", "PySide6\Qt6Multimedia.dll", "PySide6\Qt6Svg.dll",
    "PySide6\QtCore.pyd", "PySide6\QtGui.pyd", "PySide6\QtWidgets.pyd",
    "PySide6\QtMultimedia.pyd", "PySide6\QtNetwork.pyd",
    "PySide6\avcodec-63.dll", "PySide6\avformat-63.dll", "PySide6\avutil-61.dll",
    "PySide6\opengl32sw.dll",
    "PySide6\plugins\platforms\qwindows.dll",
    "PySide6\plugins\imageformats\qjpeg.dll",
    "PySide6\plugins\imageformats\qico.dll",
    "PySide6\plugins\multimedia\ffmpegmediaplugin.dll",
    "shiboken6\Shiboken.pyd", "python313.dll",
    # pymupdf 砍掉 layout/mupdf-devel 后，内核本体这三样一个都不能少。
    # 注意 __init__.py 不在这里：纯 Python 部分在 PYZ 里，磁盘上只剩二进制。
    "pymupdf\_mupdf.pyd", "pymupdf\_extra.pyd", "pymupdf\mupdfcpp64.dll"
)
$miss = @($must | Where-Object { -not (Test-Path -LiteralPath (Join-Path $Internal $_)) })
if ($miss.Count -gt 0) { throw ("瘦身误删了必需件：" + ($miss -join ", ")) }

$sizeAfter = (Get-ChildItem -LiteralPath $Dist -Recurse -File -ErrorAction SilentlyContinue |
              Measure-Object -Property Length -Sum).Sum
Write-Host ("瘦身省下 {0:N1} MB（{1:N1} → {2:N1} MB）" -f (($sizeBefore - $sizeAfter) / 1MB), ($sizeBefore / 1MB), ($sizeAfter / 1MB))

Step "体积"
$size = (Get-ChildItem -LiteralPath $Dist -Recurse -File -ErrorAction SilentlyContinue |
         Measure-Object -Property Length -Sum).Sum
Write-Host ("壳目录 {0:N1} MB（含 junction 指向的引擎）" -f ($size / 1MB))

if ($NoSmoke) {
    Write-Host ""
    Write-Host "打包完成（已跳过冒烟）：$Dist" -ForegroundColor Green
    return
}

Step "冒烟 1：后端能独立起来"
$env:FREEDL_PORT = "18791"
$fd = Start-Process -FilePath (Join-Path $Dist "freedl\freedl-server.exe") `
    -ArgumentList "--no-browser" `
    -WorkingDirectory (Join-Path $Dist "freedl") `
    -PassThru -WindowStyle Hidden
$ok = $false
for ($i = 0; $i -lt 40; $i++) {
    Start-Sleep -Milliseconds 500
    try {
        $r = Invoke-RestMethod -Uri "http://127.0.0.1:18791/api/ping" -TimeoutSec 2
        $ok = $true; break
    } catch {}
}
if ($ok) {
    Write-Host "后端 OK：/api/ping 通" -ForegroundColor Green
    try { Invoke-RestMethod -Uri "http://127.0.0.1:18791/api/quit" -Method Post -Body "{}" -ContentType "application/json" -TimeoutSec 4 | Out-Null } catch {}
} else {
    Write-Host "后端没起来（pid $($fd.Id) 是否还活着：$(-not $fd.HasExited)）" -ForegroundColor Red
    Write-Host "日志：$env:TEMP\freedl-插头.log"
}
Remove-Item Env:\FREEDL_PORT -ErrorAction SilentlyContinue

Step "冒烟 2：主壳能起窗口"
$exe = Join-Path $Dist "Halm.exe"
$p = Start-Process -FilePath $exe -WorkingDirectory $Dist -PassThru
Start-Sleep -Seconds 12
$p.Refresh()
if ($p.HasExited) {
    Write-Host "主壳退出了（exit $($p.ExitCode)）" -ForegroundColor Red
} else {
    Write-Host ("主壳活着：pid {0}，内存 {1:N0} MB" -f $p.Id, ($p.WorkingSet64 / 1MB)) -ForegroundColor Green
    Write-Host "（窗口是否正常要看截图；确认后自己关掉，或让脚本 Stop-Process）"
}

Write-Host ""
Write-Host "产物：$Dist" -ForegroundColor Green
