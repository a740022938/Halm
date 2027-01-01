; Halm 安装器（第二版：分组件勾选 + 保数据 + 版本提示）
; 编译：E:\AI\tools\NSIS\nsis-3.10\makensis.exe /V2 packaging\installer.nsi
; 口径：免提权（装用户目录）、只做加不做减、升级不碰 config/data/models/engines/tools
;      可选引擎不进安装包：安装器只记录勾选（config\components.selected.ini），
;      实际下载由应用首次启动按清单完成

Unicode true
SetCompressor /SOLID lzma

!define APP_NAME  "Halm"
!define APP_VER   "1.1.5"
!define APP_EXE   "Halm.exe"
!define APP_PUB   "a740022938"
!define SRC       "..\build\exe\dist\Halm"
!define REGKEY    "Software\${APP_NAME}"
!define UNINST    "Software\Microsoft\Windows\CurrentVersion\Uninstall\${APP_NAME}"

Name "${APP_NAME} ${APP_VER}"
OutFile "..\build\exe\${APP_NAME}-Setup-${APP_VER}.exe"
InstallDir "$LOCALAPPDATA\Programs\${APP_NAME}"
InstallDirRegKey HKCU "${REGKEY}" "InstallDir"
RequestExecutionLevel user
ShowInstDetails show
BrandingText "${APP_NAME} ${APP_VER}"

VIProductVersion "${APP_VER}.0"
VIAddVersionKey "ProductName"     "${APP_NAME}"
VIAddVersionKey "FileDescription" "${APP_NAME} 安装程序"
VIAddVersionKey "FileVersion"     "${APP_VER}"
VIAddVersionKey "ProductVersion"  "${APP_VER}"
VIAddVersionKey "CompanyName"     "${APP_PUB}"
VIAddVersionKey "LegalCopyright"  "Copyright (c) 2026 ${APP_PUB}"

!include "MUI2.nsh"
!include "LogicLib.nsh"
!include "FileFunc.nsh"
!include "WordFunc.nsh"        ; ${VersionCompare}：静默升级要自己判版本高低

!define MUI_ICON "..\assets\icons\app.ico"
!define MUI_ABORTWARNING
!define MUI_COMPONENTSPAGE_SMALLDESC
!define MUI_FINISHPAGE_RUN "$INSTDIR\${APP_EXE}"
!define MUI_FINISHPAGE_RUN_TEXT "立即运行 ${APP_NAME}"

!insertmacro MUI_PAGE_WELCOME
!insertmacro MUI_PAGE_DIRECTORY
!insertmacro MUI_PAGE_COMPONENTS
!insertmacro MUI_PAGE_INSTFILES
!insertmacro MUI_PAGE_FINISH
!insertmacro MUI_LANGUAGE "SimpChinese"


SectionGroup "核心运行环境（已含在安装包中）"

  Section "Halm 主程序 + Python 运行时（约 335 MB）" SecCore
    SectionIn RO

    SetOutPath "$INSTDIR"
    File "${SRC}\Halm.exe"

    SetOutPath "$INSTDIR\_internal"
    File /r "${SRC}\_internal\*.*"

    SetOutPath "$INSTDIR\python"
    File /r "${SRC}\python\*.*"

    SetOutPath "$INSTDIR\freedl"
    File /r "${SRC}\freedl\*.*"

    SetOutPath "$INSTDIR\mcp"
    File /r "${SRC}\mcp\*.*"

    ; config：只拷三个**模板**（defaults / 清单），一个都不带 config.json。
    ; #51：以前这里用一条「文件不存在就拷一份」的兜底，把开发者本机的私有配置
    ; 原样发给用户——工作目录、十条可访问路径、模型盘、甚至 DPAPI 密文的 api key
    ; 全是作者机器上的；`config/config.json` 早就被 .gitignore 关在库外（所以 git 干净），
    ; 漏的正是那一条兜底。首次运行由 config.load() 拿 DEFAULTS + defaults.json 现拼一份，
    ; 不需要任何兜底文件；升级时用户自己那份也不会被碰。
    ; 护栏：tests/test_packaging_guards.py 钉死「安装器不许再拷 config.json」。
    SetOutPath "$INSTDIR\config"
    Delete "$INSTDIR\config\components.selected.ini"
    File "${SRC}\config\defaults.json"
    File "${SRC}\config\models.manifest.json"
    File "${SRC}\config\components.manifest.json"

    ; 用户层骨架
    CreateDirectory "$INSTDIR\data"
    CreateDirectory "$INSTDIR\engines"
    CreateDirectory "$INSTDIR\models"
    CreateDirectory "$INSTDIR\tools"
    CreateDirectory "$INSTDIR\var"

    WriteUninstaller "$INSTDIR\Uninstall.exe"

    WriteRegStr HKCU "${REGKEY}" "InstallDir" "$INSTDIR"
    WriteRegStr HKCU "${REGKEY}" "Version"    "${APP_VER}"

    WriteRegStr   HKCU "${UNINST}" "DisplayName"     "${APP_NAME}"
    WriteRegStr   HKCU "${UNINST}" "DisplayVersion"  "${APP_VER}"
    WriteRegStr   HKCU "${UNINST}" "Publisher"       "${APP_PUB}"
    WriteRegStr   HKCU "${UNINST}" "InstallLocation" "$INSTDIR"
    WriteRegStr   HKCU "${UNINST}" "DisplayIcon"     "$INSTDIR\${APP_EXE}"
    WriteRegStr   HKCU "${UNINST}" "UninstallString" '"$INSTDIR\Uninstall.exe"'
    WriteRegDWORD HKCU "${UNINST}" "NoModify" 1
    WriteRegDWORD HKCU "${UNINST}" "NoRepair" 1
  SectionEnd

SectionGroupEnd

SectionGroup "快捷入口"

  Section "桌面快捷方式" SecDesk
    CreateShortCut "$DESKTOP\${APP_NAME}.lnk" "$INSTDIR\${APP_EXE}" "" "$INSTDIR\${APP_EXE}" 0
  SectionEnd

  Section "开始菜单（含卸载入口）" SecMenu
    CreateDirectory "$SMPROGRAMS\${APP_NAME}"
    CreateShortCut "$SMPROGRAMS\${APP_NAME}\${APP_NAME}.lnk" "$INSTDIR\${APP_EXE}" "" "$INSTDIR\${APP_EXE}" 0
    CreateShortCut "$SMPROGRAMS\${APP_NAME}\卸载 ${APP_NAME}.lnk" "$INSTDIR\Uninstall.exe"
  SectionEnd

  Section "开机自动启动（后台常驻）" SecAuto
    WriteRegStr HKCU "Software\Microsoft\Windows\CurrentVersion\Run" "${APP_NAME}" '"$INSTDIR\${APP_EXE}"'
  SectionEnd

SectionGroupEnd

SectionGroup "可选引擎（装完由应用按勾选下载）"

  Section "浏览器内核 WebView2（约 663 MB）" SecWebview
    AddSize 663000
    WriteINIStr "$INSTDIR\config\components.selected.ini" "selected" "webview" "1"
  SectionEnd

  Section "出图引擎 ComfyUI（约 5.6 GB）" SecComfy
    AddSize 5731000
    WriteINIStr "$INSTDIR\config\components.selected.ini" "selected" "comfyui" "1"
  SectionEnd

  Section "本地模型 llama-server（约 1.35 GB）" SecLlama
    AddSize 1381000
    WriteINIStr "$INSTDIR\config\components.selected.ini" "selected" "llama" "1"
  SectionEnd

  Section "SD 出图 sd-server（约 1.33 GB）" SecSD
    AddSize 1362000
    WriteINIStr "$INSTDIR\config\components.selected.ini" "selected" "sd" "1"
  SectionEnd

SectionGroupEnd

!insertmacro MUI_FUNCTION_DESCRIPTION_BEGIN
  !insertmacro MUI_DESCRIPTION_TEXT ${SecCore}    "主程序、Python 运行时、下载器后端与 MCP 服务，缺一不可。升级时不会覆盖你自己改过的 config.json。"
  !insertmacro MUI_DESCRIPTION_TEXT ${SecDesk}    "在桌面放一个 ${APP_NAME} 图标。"
  !insertmacro MUI_DESCRIPTION_TEXT ${SecMenu}    "在开始菜单建 ${APP_NAME} 文件夹，含启动和卸载两个入口。"
  !insertmacro MUI_DESCRIPTION_TEXT ${SecAuto}    "登录 Windows 后自动在后台启动。不想每次手动开就勾上，代价是常驻一点内存。"
  !insertmacro MUI_DESCRIPTION_TEXT ${SecWebview} "内置浏览器的运行环境。不装则「浏览器」页打不开，装完随时可在设置里补。"
  !insertmacro MUI_DESCRIPTION_TEXT ${SecComfy}   "本地出图 / 出视频引擎。体积最大的一个，显存 8 GB 以下的机器建议不装。"
  !insertmacro MUI_DESCRIPTION_TEXT ${SecLlama}   "本地大模型推理引擎。不装也能走云端 API，只是断网时没有本地模型可跑。"
  !insertmacro MUI_DESCRIPTION_TEXT ${SecSD}      "Stable Diffusion 出图后端，与 ComfyUI 二选一即可，别两个都装。"
!insertmacro MUI_FUNCTION_DESCRIPTION_END

Section "Uninstall"
  Delete "$DESKTOP\${APP_NAME}.lnk"
  RMDir /r "$SMPROGRAMS\${APP_NAME}"
  DeleteRegValue HKCU "Software\Microsoft\Windows\CurrentVersion\Run" "${APP_NAME}"

  ; 只删程序本体；data / models / engines / tools / config 是用户资产，留着
  Delete "$INSTDIR\${APP_EXE}"
  Delete "$INSTDIR\Uninstall.exe"
  RMDir /r "$INSTDIR\_internal"
  RMDir /r "$INSTDIR\freedl"
  RMDir /r "$INSTDIR\mcp"
  RMDir /r "$INSTDIR\runtime"
  RMDir /r "$INSTDIR\python"
  RMDir "$INSTDIR"

  DeleteRegKey HKCU "${UNINST}"
  DeleteRegKey HKCU "${REGKEY}"
SectionEnd

Function .onInit
  ; ---- 版本判定：同版走修复、异版摆出两个号让用户决策、不能悄悄降级 ----
  ; 静默安装（/S /SILENT）不摆任何框：同版直接修复；异版用 VersionCompare 自己判，
  ; 已装版本更高则拒装并给非 0 退出码。
  ; 护栏：IfSilent 必须写在 MessageBox 之前 —— 顺序写反等于把门禁关掉
  ;（1.1.1 之前就是这样，静默升级卡在弹框上白等 420 s）。
  ReadRegStr $0 HKCU "${REGKEY}" "Version"

  ${If} $0 == ""
    Goto halm_fresh
  ${EndIf}

  ${If} $0 == "${APP_VER}"
    IfSilent halm_fresh
    MessageBox MB_YESNO|MB_ICONQUESTION "已安装同版本 v$0。$\n$\n继续将覆盖程序本体（修复安装），配置、数据、模型都不会被动。要继续吗？" IDYES halm_fresh
    Abort
  ${EndIf}

  IfSilent halm_silent_decide

  MessageBox MB_YESNO|MB_ICONEXCLAMATION "检测到已安装 ${APP_NAME} v$0，本次安装的是 v${APP_VER}。$\n$\n· 升级：直接继续。配置 / 数据 / 模型 / 引擎 / 插件都不动$\n· 如果机器上那个版本比本次更新：请先卸载旧版再装，避免新旧文件混杂$\n$\n继续安装吗？" IDYES halm_fresh
  Abort

halm_silent_decide:
  ; $1：0 相等 / 1 已装更高 / 2 本次更新
  ${VersionCompare} "$0" "${APP_VER}" $1
  ${If} $1 == 1
    DetailPrint "已安装 v$0 比本次 v${APP_VER} 更新，静默安装拒装（避免降级混杂）"
    SetErrorLevel 3
    Abort
  ${EndIf}
  DetailPrint "静默升级：v$0 -> v${APP_VER}，配置 / 数据 / 模型 / 引擎 / 插件保持不动"
  Goto halm_fresh

halm_fresh:
  ; ---- 默认勾选：核心必装；引擎全不勾（装完要下几 GB，交给用户在设置里按需开）----
  SectionSetFlags ${SecWebview} 0
  SectionSetFlags ${SecComfy}   0
  SectionSetFlags ${SecLlama}   0
  SectionSetFlags ${SecSD}      0
  SectionSetFlags ${SecAuto}    0
FunctionEnd
