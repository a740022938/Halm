; Halm 安装器（第一版：本体安装 + 卸载项 + 快捷方式）
; 编译：E:\AI\tools\NSIS\nsis-3.10\makensis.exe /V2 packaging\installer.nsi
; 口径：免提权（装用户目录）、只做加不做减、升级不碰 config / data / models / engines / tools

Unicode true
SetCompressor /SOLID lzma

!define APP_NAME  "Halm"
!define APP_VER   "1.0.0"
!define APP_EXE   "Halm.exe"
!define APP_PUB   "a740022938"
!define SRC       "..\build\exe\dist\Halm"
!define UNINST    "Software\Microsoft\Windows\CurrentVersion\Uninstall\${APP_NAME}"

Name "${APP_NAME} ${APP_VER}"
OutFile "..\build\exe\${APP_NAME}-Setup-${APP_VER}.exe"
InstallDir "$LOCALAPPDATA\Programs\${APP_NAME}"
InstallDirRegKey HKCU "Software\${APP_NAME}" "InstallDir"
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
!define MUI_ICON "..\assets\icons\app.ico"
!define MUI_ABORTWARNING
!define MUI_FINISHPAGE_RUN "$INSTDIR\${APP_EXE}"
!define MUI_FINISHPAGE_RUN_TEXT "立即运行 ${APP_NAME}"

!insertmacro MUI_PAGE_WELCOME
!insertmacro MUI_PAGE_DIRECTORY
!insertmacro MUI_PAGE_INSTFILES
!insertmacro MUI_PAGE_FINISH
!insertmacro MUI_LANGUAGE "SimpChinese"

Function .onInit
  ; 已经装过就别重复装（同版走修复，高版拒绝——完整判定下一版补）
  ReadRegStr $0 HKCU "Software\${APP_NAME}" "InstallDir"
  StrCmp $0 "" done
    IfFileExists "$0\${APP_EXE}" 0 done
      MessageBox MB_YESNO|MB_ICONQUESTION "${APP_NAME} 已经装在：$\n$0$\n$\n继续安装会覆盖程序本体，你自己的配置和数据不会被动。要继续吗？" IDYES done
      Abort
  done:
FunctionEnd

Section "Halm 主程序" SecMain
  SectionIn RO
  SetOutPath "$INSTDIR"
  File /r "${SRC}\*.*"

  ; 用户层骨架：装完就是能跑的形状
  CreateDirectory "$INSTDIR\data"
  CreateDirectory "$INSTDIR\engines"
  CreateDirectory "$INSTDIR\models"
  CreateDirectory "$INSTDIR\tools"
  CreateDirectory "$INSTDIR\var"

  WriteUninstaller "$INSTDIR\Uninstall.exe"

  CreateDirectory "$SMPROGRAMS\${APP_NAME}"
  CreateShortCut "$SMPROGRAMS\${APP_NAME}\${APP_NAME}.lnk" "$INSTDIR\${APP_EXE}"
  CreateShortCut "$SMPROGRAMS\${APP_NAME}\卸载 ${APP_NAME}.lnk" "$INSTDIR\Uninstall.exe"
  CreateShortCut "$DESKTOP\${APP_NAME}.lnk" "$INSTDIR\${APP_EXE}"

  WriteRegStr HKCU "Software\${APP_NAME}" "InstallDir" "$INSTDIR"
  WriteRegStr HKCU "Software\${APP_NAME}" "Version" "${APP_VER}"

  WriteRegStr   HKCU "${UNINST}" "DisplayName"     "${APP_NAME}"
  WriteRegStr   HKCU "${UNINST}" "DisplayVersion"  "${APP_VER}"
  WriteRegStr   HKCU "${UNINST}" "Publisher"       "${APP_PUB}"
  WriteRegStr   HKCU "${UNINST}" "InstallLocation" "$INSTDIR"
  WriteRegStr   HKCU "${UNINST}" "DisplayIcon"     "$INSTDIR\${APP_EXE}"
  WriteRegStr   HKCU "${UNINST}" "UninstallString" '"$INSTDIR\Uninstall.exe"'
  WriteRegDWORD HKCU "${UNINST}" "NoModify" 1
  WriteRegDWORD HKCU "${UNINST}" "NoRepair" 1
SectionEnd

Section "Uninstall"
  Delete "$DESKTOP\${APP_NAME}.lnk"
  RMDir /r "$SMPROGRAMS\${APP_NAME}"

  ; 只删程序本体；data\ models\ engines\ tools\ config\ 是用户资产，留着
  Delete "$INSTDIR\${APP_EXE}"
  Delete "$INSTDIR\Uninstall.exe"
  RMDir /r "$INSTDIR\_internal"
  RMDir /r "$INSTDIR\freedl"
  RMDir /r "$INSTDIR\mcp"
  RMDir /r "$INSTDIR\runtime"
  RMDir /r "$INSTDIR\python"
  RMDir "$INSTDIR"

  DeleteRegKey HKCU "${UNINST}"
  DeleteRegKey HKCU "Software\${APP_NAME}"
SectionEnd
