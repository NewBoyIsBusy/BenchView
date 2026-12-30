; Build with NSIS 3.13, Unicode. See build.ps1 for the four /D parameters.
Unicode true
RequestExecutionLevel user
ManifestDPIAware true
ManifestSupportedOS all
Name "BenchView"
OutFile "${SETUP_OUT}"
InstallDir "$LOCALAPPDATA\Programs\BenchView"
BrandingText "BenchView  ${APP_VERSION}    •    Windows x64"
SetCompressor zlib
SetOverwrite on
AllowSkipFiles off
ShowInstDetails nevershow
ShowUninstDetails nevershow

!include "MUI2.nsh"
!include "nsDialogs.nsh"
!include "LogicLib.nsh"
!include "WordFunc.nsh"
!include "x64.nsh"

!define ARP "Software\Microsoft\Windows\CurrentVersion\Uninstall\BenchView"
!define DATA "$LOCALAPPDATA\BenchView\Data"
!define MARKER "BenchView.UserInstall.v1"
!define MENU "$SMPROGRAMS\BenchView"
!define PRODUCT_URL "https://github.com/NewBoyIsBusy/BenchView"
!define MUI_ICON "${PROJECT_DIR}\web\bench.ico"
!define MUI_UNICON "${PROJECT_DIR}\web\bench.ico"

VIProductVersion "${APP_VERSION}.0"
VIAddVersionKey "ProductName" "BenchView"
VIAddVersionKey "ProductVersion" "${APP_VERSION}"
VIAddVersionKey "FileDescription" "BenchView 双仪器工作台安装程序"
VIAddVersionKey "FileVersion" "${APP_VERSION}.0"
VIAddVersionKey "LegalCopyright" "Copyright © NewBoyIsBusy"

Var DesktopChoice
Var DesktopBox
Var CanImport
Var SourcePath
Var SourceLabel
Var InstallLock

Page custom Options OptionsLeave
!insertmacro MUI_PAGE_INSTFILES
!define MUI_FINISHPAGE_TITLE "BenchView 安装完成"
!define MUI_FINISHPAGE_TEXT "可在开始菜单的 BenchView 文件夹中启动程序、打开数据目录或卸载。$\r$\n$\r$\n升级和卸载时均会保留本机数据。"
!define MUI_FINISHPAGE_RUN "$INSTDIR\BenchView.exe"
!define MUI_FINISHPAGE_RUN_TEXT "启动 BenchView"
!define MUI_PAGE_CUSTOMFUNCTION_SHOW FinishShow
!insertmacro MUI_PAGE_FINISH
!define MUI_UNCONFIRMPAGE_TEXT_TOP "卸载 BenchView 将移除程序和安装时创建的快捷方式。$\r$\n$\r$\n保留设备设置、测量记录、截图、照片、录像和配对证书。$\r$\n数据保存在 ${DATA}。"
!insertmacro MUI_UNPAGE_CONFIRM
!insertmacro MUI_UNPAGE_INSTFILES
!insertmacro MUI_LANGUAGE "SimpChinese"

!macro StopSetup MESSAGE
  MessageBox MB_OK|MB_ICONEXCLAMATION "${MESSAGE}" /SD IDOK
  SetErrorLevel 2
  Abort
!macroend

!macro CheckRunning
  System::Call 'kernel32::OpenMutexW(i 0x100000, i 0, w "Local\BenchView.UserInstall.Running") p.r0 ?e'
  Pop $1
  ${If} $0 P<> 0
  ${OrIf} $1 == 5
    !insertmacro StopSetup "BenchView 正在运行。请保存工作、停止记录并退出程序后重试。"
  ${EndIf}
!macroend

; Never act on an arbitrary /D= or _?= directory. A recognizable marker is
; required before touching any existing non-empty application directory.
!macro Initialize MODE
  SetShellVarContext current
  ${IfNot} ${RunningX64}
    !insertmacro StopSetup "此版本需要 64 位 Windows。"
  ${EndIf}
  SetRegView 64
  StrCpy $INSTDIR "$LOCALAPPDATA\Programs\BenchView"
  System::Call 'kernel32::CreateMutexW(p 0, i 0, w "Local\BenchView.UserInstall.Setup") p.s ?e'
  Pop $0
  Pop $InstallLock
  ${If} $InstallLock P= 0
  ${OrIf} $0 == 183
    !insertmacro StopSetup "已有安装或卸载程序正在运行，请等待其完成。"
  ${EndIf}
  !insertmacro CheckRunning
  ${If} ${FileExists} "$INSTDIR"
    System::Call 'kernel32::GetFileAttributesW(w "$INSTDIR") i.r0'
    IntOp $0 $0 & 0x400
    ${If} $0 <> 0
      !insertmacro StopSetup "程序目录是重定向目录，无法安全操作。"
    ${EndIf}
    ClearErrors
    FileOpen $0 "$INSTDIR\BenchView.installed" r
    StrCpy $1 ""
    ${IfNot} ${Errors}
      FileRead $0 $1
      FileClose $0
    ${EndIf}
    ${If} $1 != "${MARKER}"
      System::Call 'shlwapi::PathIsDirectoryEmptyW(w "$INSTDIR") i.r0'
      ${If} $0 == 0
        !insertmacro StopSetup "无法确认此目录属于 BenchView 安装版，已停止操作。$\r$\n$INSTDIR"
      ${EndIf}
    ${EndIf}
  ${EndIf}
  ReadRegStr $0 HKCU "${ARP}" "InstallLocation"
  ${If} $0 != ""
  ${AndIf} $0 != $INSTDIR
    !insertmacro StopSetup "检测到不同位置的 BenchView 安装记录。请先卸载旧版。"
  ${EndIf}
  !if "${MODE}" == "uninstall"
    ${If} $0 != $INSTDIR
      !insertmacro StopSetup "没有找到当前用户的 BenchView 安装记录。"
    ${EndIf}
  !endif
!macroend

Function .onInit
  !insertmacro Initialize install
  ReadRegStr $0 HKCU "${ARP}" "DisplayVersion"
  ${If} $0 != ""
    ${VersionCompare} "$0" "${APP_VERSION}" $1
    ${If} $1 == 1
      !insertmacro StopSetup "已安装更新的版本 $0，已取消降级。"
    ${EndIf}
  ${ElseIfNot} ${FileExists} "${DATA}"
    StrCpy $CanImport 1
  ${Else}
    System::Call 'shlwapi::PathIsDirectoryEmptyW(w "${DATA}") i.s'
    Pop $CanImport
  ${EndIf}
  ClearErrors
  ReadRegDWORD $DesktopChoice HKCU "${ARP}" "DesktopShortcut"
  ${If} ${Errors}
    StrCpy $DesktopChoice ${BST_CHECKED}
  ${EndIf}
FunctionEnd

Function un.onInit
  !insertmacro Initialize uninstall
FunctionEnd

Function Options
  !insertmacro MUI_HEADER_TEXT "安装 BenchView ${APP_VERSION}" "双仪器工作台   /   仅供当前 Windows 用户使用"
  nsDialogs::Create 1018
  Pop $0
  ${If} $0 == error
    Abort
  ${EndIf}
  ${NSD_CreateLabel} 0 0 100% 11u "程序位置"
  Pop $0
  ${NSD_CreateLabel} 0 14u 100% 22u "$INSTDIR"
  Pop $0
  ${NSD_CreateCheckbox} 0 39u 100% 13u "在桌面创建 BenchView 快捷方式"
  Pop $DesktopBox
  ${NSD_SetState} $DesktopBox $DesktopChoice
  ${If} $CanImport == 1
    ${NSD_CreateLabel} 0 63u 100% 26u "从便携版导入（可选）$\r$\n退出旧版后，选择原程序所在文件夹。导入会复制数据并保留原件。"
    Pop $0
    ${NSD_CreateLabel} 0 95u 100% 23u "未选择文件夹，将全新安装。"
    Pop $SourceLabel
    ${NSD_CreateButton} 0 122u 99u 18u "选择旧版文件夹…"
    Pop $0
    ${NSD_OnClick} $0 SelectSource
    ${NSD_CreateButton} 105u 122u 60u 18u "取消导入"
    Pop $0
    ${NSD_OnClick} $0 ClearSource
  ${Else}
    ${NSD_CreateLabel} 0 65u 100% 58u "已识别安装版，将沿用现有设置和测量数据。$\r$\n$\r$\n数据目录$\r$\n${DATA}"
    Pop $0
  ${EndIf}
  nsDialogs::Show
FunctionEnd

Function SelectSource
  Pop $0
  nsDialogs::SelectFolderDialog "选择原便携版所在文件夹" "$SourcePath"
  Pop $0
  ${If} $0 != error
    StrCpy $SourcePath "$0"
    ${NSD_SetText} $SourceLabel "$SourcePath"
  ${EndIf}
FunctionEnd

Function ClearSource
  Pop $0
  StrCpy $SourcePath ""
  ${NSD_SetText} $SourceLabel "未选择文件夹，将全新安装。"
FunctionEnd

Function OptionsLeave
  ${NSD_GetState} $DesktopBox $DesktopChoice
FunctionEnd

Function FinishShow
  ${If} $SourcePath != ""
    ${NSD_Uncheck} $mui.FinishPage.Run
    ShowWindow $mui.FinishPage.Run ${SW_HIDE}
    ${NSD_SetText} $mui.FinishPage.Text "程序已安装，旧版数据未导入。原文件仍在原目录。"
  ${EndIf}
FunctionEnd

; Leave pre-existing shortcuts alone. Store creation stamps so a replacement
; made by the user does not get removed by a future uninstall.
!macro Link ACTION ID PATH TARGET
  !if "${ACTION}" == "add"
    ${IfNot} ${FileExists} "${PATH}"
      CreateShortcut "${PATH}" "${TARGET}"
      GetFileTime "${PATH}" $0 $1
      WriteRegStr HKCU "${ARP}" "Link${ID}" "$0-$1"
    ${EndIf}
  !else
    ReadRegStr $2 HKCU "${ARP}" "Link${ID}"
    ${If} ${FileExists} "${PATH}"
      GetFileTime "${PATH}" $0 $1
      ${If} $2 == "$0-$1"
        Delete "${PATH}"
      ${EndIf}
    ${EndIf}
    DeleteRegValue HKCU "${ARP}" "Link${ID}"
  !endif
!macroend

Section "BenchView"
  !insertmacro CheckRunning
  SetOutPath "$INSTDIR"
  File "${BIN_DIR}\BenchView.exe"
  File "${PROJECT_DIR}\LICENSE"
  File "${PROJECT_DIR}\使用说明.md"
  ClearErrors
  FileOpen $0 "$INSTDIR\BenchView.installed" w
  FileWrite $0 "${MARKER}"
  FileClose $0
  WriteUninstaller "$INSTDIR\Uninstall.exe"
  ${If} ${Errors}
    !insertmacro StopSetup "无法写入安装标识或卸载程序，请检查安装目录权限。"
  ${EndIf}

  WriteRegStr HKCU "${ARP}" "DisplayName" "BenchView"
  WriteRegStr HKCU "${ARP}" "DisplayVersion" "${APP_VERSION}"
  WriteRegStr HKCU "${ARP}" "DisplayIcon" '"$INSTDIR\BenchView.exe",0'
  WriteRegStr HKCU "${ARP}" "InstallLocation" "$INSTDIR"
  WriteRegStr HKCU "${ARP}" "Publisher" "NewBoyIsBusy"
  WriteRegStr HKCU "${ARP}" "URLInfoAbout" "${PRODUCT_URL}"
  WriteRegStr HKCU "${ARP}" "UninstallString" '"$INSTDIR\Uninstall.exe"'
  WriteRegStr HKCU "${ARP}" "QuietUninstallString" '"$INSTDIR\Uninstall.exe" /S'
  WriteRegDWORD HKCU "${ARP}" "NoModify" 1
  WriteRegDWORD HKCU "${ARP}" "NoRepair" 1
  WriteRegDWORD HKCU "${ARP}" "DesktopShortcut" $DesktopChoice
  ${If} ${Errors}
    !insertmacro StopSetup "无法写入当前用户的安装信息，请检查权限。"
  ${EndIf}

  CreateDirectory "${DATA}"
  CreateDirectory "${MENU}"
  !insertmacro Link add App "${MENU}\BenchView.lnk" "$INSTDIR\BenchView.exe"
  !insertmacro Link add Data "${MENU}\打开数据目录.lnk" "${DATA}"
  !insertmacro Link add Remove "${MENU}\卸载 BenchView.lnk" "$INSTDIR\Uninstall.exe"
  ${If} $DesktopChoice == ${BST_CHECKED}
    !insertmacro Link add Desktop "$DESKTOP\BenchView.lnk" "$INSTDIR\BenchView.exe"
  ${Else}
    !insertmacro Link remove Desktop "$DESKTOP\BenchView.lnk" ""
  ${EndIf}

  ${If} $SourcePath != ""
    SetDetailsPrint textonly
    DetailPrint "正在复制旧版设置和测量文件，请稍候…"
    retry:
    StrCpy $0 -1
    ExecWait '"$INSTDIR\BenchView.exe" --import-portable "$SourcePath"' $0
    ${If} $0 == 0
      StrCpy $SourcePath ""
    ${Else}
      MessageBox MB_RETRYCANCEL|MB_ICONEXCLAMATION "未完成数据导入。点“重试”重新复制，或点“取消”仅安装程序。" /SD IDCANCEL IDRETRY retry
    ${EndIf}
  ${EndIf}
SectionEnd

Section "Uninstall"
  !insertmacro CheckRunning
  SetOutPath "$TEMP"
  ClearErrors
  Delete "$INSTDIR\BenchView.exe"
  ${If} ${Errors}
    !insertmacro StopSetup "无法移除 BenchView。请退出程序后重试。"
  ${EndIf}
  !insertmacro Link remove Desktop "$DESKTOP\BenchView.lnk" ""
  !insertmacro Link remove App "${MENU}\BenchView.lnk" ""
  !insertmacro Link remove Data "${MENU}\打开数据目录.lnk" ""
  !insertmacro Link remove Remove "${MENU}\卸载 BenchView.lnk" ""
  RMDir "${MENU}"
  Delete "$INSTDIR\使用说明.md"
  Delete "$INSTDIR\LICENSE"
  Delete "$INSTDIR\BenchView.installed"
  Delete "$INSTDIR\Uninstall.exe"
  RMDir "$INSTDIR"
  DeleteRegKey HKCU "${ARP}"
SectionEnd
