; Build with NSIS 3.13, Unicode. See build.ps1 for the four /D parameters.
Unicode true
RequestExecutionLevel user
ManifestDPIAware true
ManifestSupportedOS all
Name "BenchView"
OutFile "${SETUP_OUT}"
; Leave empty until .onInit so the NSIS /D= override takes precedence.
InstallDir ""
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
!define OLD_DATA "$LOCALAPPDATA\BenchView\Data"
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
Var MenuChoice
Var MenuBox
Var Previous
Var PreviousVersion
Var KeepDirectory
Var Candidate
Var Reject
Var Marked
Var CanImport
Var SourcePath
Var SourceLabel
Var InstallLock

!define MUI_DIRECTORYPAGE_TEXT_TOP "选择本机固定磁盘中的空文件夹或已有的 BenchView 安装目录。$\r$\n截图、照片、仪器录像和手机录像默认分别保存在此目录下。$\r$\n设置和 CSV 记录默认保存在“数据”子目录，可在程序内更改位置。"
!define MUI_DIRECTORYPAGE_TEXT_DESTINATION "程序和默认数据位置"
!define MUI_PAGE_CUSTOMFUNCTION_PRE DirectoryPre
!define MUI_PAGE_CUSTOMFUNCTION_LEAVE DirectoryLeave
!insertmacro MUI_PAGE_DIRECTORY
Page custom Options OptionsLeave
!insertmacro MUI_PAGE_INSTFILES
!define MUI_FINISHPAGE_TITLE "BenchView 安装完成"
!define MUI_FINISHPAGE_TEXT "程序和默认媒体目录$\r$\n$INSTDIR$\r$\n$\r$\n设置和 CSV 记录默认目录$\r$\n$INSTDIR\数据"
!define MUI_FINISHPAGE_RUN "$INSTDIR\BenchView.exe"
!define MUI_FINISHPAGE_RUN_TEXT "启动 BenchView"
!define MUI_PAGE_CUSTOMFUNCTION_SHOW FinishShow
!insertmacro MUI_PAGE_FINISH
!define MUI_UNCONFIRMPAGE_TEXT_TOP "卸载仅移除程序及安装时创建的快捷方式。$\r$\n设置、记录、证书、截图、照片、录像及其他用户文件均保留在原位置。"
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

!macro Initialize
  SetShellVarContext current
  ${IfNot} ${RunningX64}
    !insertmacro StopSetup "此版本需要 64 位 Windows。"
  ${EndIf}
  SetRegView 64
  System::Call 'kernel32::CreateMutexW(p 0, i 0, w "Local\BenchView.UserInstall.Setup") p.s ?e'
  Pop $0
  Pop $InstallLock
  ${If} $InstallLock P= 0
  ${OrIf} $0 == 183
    !insertmacro StopSetup "已有安装或卸载程序正在运行，请等待其完成。"
  ${EndIf}
  !insertmacro CheckRunning
  ReadRegStr $Previous HKCU "${ARP}" "InstallLocation"
  ReadRegStr $PreviousVersion HKCU "${ARP}" "DisplayVersion"
!macroend

; The program files are the only paths we replace or remove. Do not follow
; a junction, symlink or hard link placed at any of those paths.
!macro CheckFile NAME
  System::Call 'kernel32::GetFileAttributesW(w "$Candidate\${NAME}") i.r0 ?e'
  Pop $1
  ${If} $0 == -1
    StrCmp $1 2 +2
    Return
  ${Else}
    IntOp $0 $0 & 0x410
    StrCmp $0 0 +2
    Return
    System::Call 'kernel32::CreateFileW(w "$Candidate\${NAME}", i 0x80, i 7, p 0, i 3, i 0x200000, p 0) p.r0'
    ${If} $0 P= -1
      Return
    ${EndIf}
    ; FileStandardInfo.NumberOfLinks follows two LARGE_INTEGERs.
    System::Alloc 24
    Pop $1
    System::Call 'kernel32::GetFileInformationByHandleEx(p r0, i 1, p r1, i 24) i.r2'
    System::Call 'kernel32::CloseHandle(p r0)'
    ${If} $2 != 0
      System::Call '*$1(l,l,i.r2)'
    ${EndIf}
    System::Free $1
    StrCmp $2 1 +2
    Return
  ${EndIf}
!macroend

; Inputs: $Candidate. Outputs: $Reject (empty if safe), $Marked.
; Walk from the drive to the first missing component to avoid following links.
!macro ValidateFolder PREFIX
Function ${PREFIX}ValidateFolder
  StrCpy $Marked 0
  StrCpy $Reject "请选择本机固定磁盘中的完整文件夹路径，不能使用根目录或网络位置。"
  StrCpy $0 $Candidate 2 1
  StrCmp $0 ":\" +2
  Return
  StrLen $0 $Candidate
  ${If} $0 <= 3
  ${OrIf} $0 > 200
    StrCpy $Reject "安装路径不能为磁盘根目录，长度不能超过 200 个字符。"
    Return
  ${EndIf}
  StrCpy $0 $Candidate 2
  System::Call 'kernel32::GetDriveTypeW(w "$0\") i.r1'
  StrCmp $1 3 +2
  Return
  System::Call 'kernel32::QueryDosDeviceW(w r0, w .r1, i ${NSIS_MAX_STRLEN}) i.r2'
  StrCpy $1 $1 8
  ${If} $2 == 0
  ${OrIf} $1 != "\Device\"
    Return
  ${EndIf}
  StrCpy $Reject "请使用规范路径，不能包含链接、重定向目录或无权访问的位置。"
  StrCpy $0 $Candidate
  System::Call 'kernel32::GetFullPathNameW(w r0, i ${NSIS_MAX_STRLEN}, w .r1, p 0) i.r2'
  ${If} $2 == 0
  ${OrIf} $1 != $Candidate
    Return
  ${EndIf}
  StrCpy $0 $Candidate 3
  StrCpy $1 3
  StrCpy $6 0
  ${Do}
    StrCpy $2 $Candidate 1 $1
    ${If} $2 == ":"
    ${OrIf} $2 == "/"
    ${OrIf} $2 == "*"
    ${OrIf} $2 == "?"
      Return
    ${EndIf}
    ${If} $2 == "\"
    ${OrIf} $2 == ""
      StrCpy $3 $Candidate $1
      StrCpy $4 $3 1 -1
      ${If} $4 == "."
      ${OrIf} $4 == " "
      ${OrIf} $4 == "\"
        Return
      ${EndIf}
      ${If} $6 == 0
        System::Call 'kernel32::GetFileAttributesW(w r3) i.r4 ?e'
        Pop $5
        ${If} $4 == -1
          ${If} $5 != 2
          ${AndIf} $5 != 3
            Return
          ${EndIf}
          StrCpy $6 1
        ${Else}
          IntOp $4 $4 & 0x410
          StrCmp $4 16 +2
          Return
          StrCpy $0 $3
        ${EndIf}
      ${EndIf}
      ${If} $2 == ""
        ${ExitDo}
      ${EndIf}
    ${EndIf}
    IntOp $1 $1 + 1
  ${Loop}
  ; Reject 8.3 aliases so the same folder cannot be both the new install
  ; location and the old location scheduled for cleanup.
  System::Call 'kernel32::GetLongPathNameW(w r0, w .r1, i ${NSIS_MAX_STRLEN}) i.r2'
  ${If} $2 == 0
  ${OrIf} $1 != $0
    Return
  ${EndIf}
  !if "${PREFIX}" == ""
    ; Check add-subdirectory access on the nearest existing parent. Avoid
    ; creating test files or directories when the user cancels the wizard.
    StrCpy $1 4
    StrCmp $0 $Candidate 0 +2
    StrCpy $1 6
    System::Call 'kernel32::CreateFileW(w r0, i r1, i 7, p 0, i 3, i 0x02000000, p 0) p.r2'
    ${If} $2 P= -1
      StrCpy $Reject "当前账户不能写入此文件夹，请更换安装位置。"
      Return
    ${EndIf}
    System::Call 'kernel32::CloseHandle(p r2)'
  !endif
  ${If} $0 != $Candidate
    StrCpy $Reject ""
    Return
  ${EndIf}
  System::Call 'shlwapi::PathIsDirectoryEmptyW(w "$Candidate") i.r0'
  ${If} $0 != 0
    StrCpy $Reject ""
    Return
  ${EndIf}
  !insertmacro CheckFile "BenchView.installed"
  StrCpy $Reject "此文件夹已有其他内容。请选择空文件夹或已有的 BenchView 安装目录。"
  ClearErrors
  FileOpen $0 "$Candidate\BenchView.installed" r
  IfErrors 0 +2
  Return
  StrCpy $1 ""
  FileRead $0 $1
  FileClose $0
  StrCmpS $1 "${MARKER}" +2
  Return
  StrCpy $Reject "安装文件包含链接或不可访问的文件，请检查目录。"
  !insertmacro CheckFile "BenchView.exe"
  !insertmacro CheckFile "Uninstall.exe"
  !insertmacro CheckFile "使用说明.md"
  !insertmacro CheckFile "LICENSE"
  StrCpy $Marked 1
  StrCpy $Reject ""
FunctionEnd
!macroend
!insertmacro ValidateFolder ""
!insertmacro ValidateFolder "un."

!macro TryDefault PATH
  ${If} $INSTDIR == ""
    StrCpy $Candidate "${PATH}"
    Call ValidateFolder
    ${If} $Reject == ""
      StrCpy $INSTDIR $Candidate
    ${EndIf}
  ${EndIf}
!macroend

Function .onInit
  !insertmacro Initialize
  ${If} $PreviousVersion != ""
    ${VersionCompare} "$PreviousVersion" "${APP_VERSION}" $1
    ${If} $1 == 1
      !insertmacro StopSetup "已安装更新的版本 $PreviousVersion，已取消降级。"
    ${EndIf}
  ${EndIf}
  ${If} $Previous != ""
    StrCpy $Candidate $Previous
    Call ValidateFolder
    ${If} $Marked != 1
      !insertmacro StopSetup "旧版安装目录无法安全识别，已停止操作。$\r$\n$Previous"
    ${EndIf}
    ${If} $INSTDIR == ""
      StrCpy $INSTDIR $Previous
    ${EndIf}
    ${VersionCompare} "$PreviousVersion" "1.0.4" $1
    ${If} $1 != 2
      StrCpy $KeepDirectory 1
    ${EndIf}
  ${EndIf}
  !insertmacro TryDefault "D:\BenchView"
  !insertmacro TryDefault "E:\BenchView"
  StrCpy $R0 $WINDIR 2
  !insertmacro TryDefault "$R0\BenchView"
  ${If} $INSTDIR == ""
    StrCpy $INSTDIR "$LOCALAPPDATA\Programs\BenchView"
  ${EndIf}
  ClearErrors
  ReadRegDWORD $DesktopChoice HKCU "${ARP}" "DesktopShortcut"
  ${If} ${Errors}
    StrCpy $DesktopChoice ${BST_CHECKED}
  ${EndIf}
  ClearErrors
  ReadRegDWORD $MenuChoice HKCU "${ARP}" "StartMenuShortcut"
  ${If} ${Errors}
    StrCpy $MenuChoice ${BST_CHECKED}
  ${EndIf}
FunctionEnd

Function un.onInit
  !insertmacro Initialize
  StrCpy $Candidate $INSTDIR
  Call un.ValidateFolder
  ${If} $Previous != $INSTDIR
  ${OrIf} $Marked != 1
    !insertmacro StopSetup "没有找到与此目录匹配的当前用户安装记录。"
  ${EndIf}
FunctionEnd

Function CheckDestination
  ${If} $KeepDirectory == 1
  ${AndIf} $Previous != $INSTDIR
    StrCpy $Reject "升级时请沿用原安装目录，以保留现有数据和媒体位置。"
    Return
  ${EndIf}
  StrCpy $Candidate $INSTDIR
  Call ValidateFolder
  ${If} $Reject == ""
  ${AndIf} $Previous != ""
  ${AndIf} $Previous != $INSTDIR
    System::Call 'shlwapi::PathIsPrefixW(w "$Previous", w "$INSTDIR") i.r0'
    System::Call 'shlwapi::PathIsPrefixW(w "$INSTDIR", w "$Previous") i.r1'
    ${If} $0 != 0
    ${OrIf} $1 != 0
      StrCpy $Reject "新旧安装目录不能互相包含。"
    ${EndIf}
  ${EndIf}
FunctionEnd

Function DirectoryPre
  ${If} $KeepDirectory == 1
    Abort
  ${EndIf}
FunctionEnd

Function DirectoryLeave
  Call CheckDestination
  ${If} $Reject != ""
    MessageBox MB_OK|MB_ICONEXCLAMATION "$Reject$\r$\n$INSTDIR"
    Abort
  ${EndIf}
FunctionEnd

!macro RequireEmpty PATH
  System::Call 'kernel32::GetFileAttributesW(w "${PATH}") i.r0 ?e'
  Pop $1
  ${If} $0 == -1
    ${If} $1 != 2
    ${AndIf} $1 != 3
      StrCpy $CanImport 0
    ${EndIf}
  ${Else}
    IntOp $0 $0 & 0x410
    ${If} $0 == 16
      System::Call 'shlwapi::PathIsDirectoryEmptyW(w "${PATH}") i.r0'
      ${If} $0 == 0
        StrCpy $CanImport 0
      ${EndIf}
    ${Else}
      StrCpy $CanImport 0
    ${EndIf}
  ${EndIf}
!macroend

Function Options
  StrCpy $CanImport 0
  StrCpy $SourcePath ""
  ${If} $Previous == ""
  ${AndIf} $PreviousVersion == ""
  ${AndIfNot} ${FileExists} "$INSTDIR\BenchView.data.json"
    StrCpy $CanImport 1
    !insertmacro RequireEmpty "${OLD_DATA}"
    !insertmacro RequireEmpty "$INSTDIR\数据"
  ${EndIf}
  !insertmacro MUI_HEADER_TEXT "安装 BenchView ${APP_VERSION}" "双仪器工作台   /   仅供当前 Windows 用户使用"
  nsDialogs::Create 1018
  Pop $0
  ${If} $0 == error
    Abort
  ${EndIf}
  ${NSD_CreateLabel} 0 0 100% 11u "程序和默认媒体位置"
  Pop $0
  ${NSD_CreateLabel} 0 14u 100% 22u "$INSTDIR"
  Pop $0
  ${NSD_CreateCheckbox} 0 36u 100% 12u "在桌面创建 BenchView 快捷方式"
  Pop $DesktopBox
  ${NSD_SetState} $DesktopBox $DesktopChoice
  ${NSD_CreateCheckbox} 0 50u 100% 12u "在开始菜单创建程序、数据和媒体目录快捷方式"
  Pop $MenuBox
  ${NSD_SetState} $MenuBox $MenuChoice
  ${If} $CanImport == 1
    ${NSD_CreateLabel} 0 68u 100% 25u "从便携版导入（可选）$\r$\n退出旧版后，选择原程序所在文件夹。导入会复制数据并保留原件。"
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
    ${NSD_CreateLabel} 0 70u 100% 58u "已有数据将保留。可在程序中更改设置和 CSV 记录的保存位置。$\r$\n$\r$\n默认数据目录$\r$\n$INSTDIR\数据"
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
  ${NSD_GetState} $MenuBox $MenuChoice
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
      ClearErrors
      !if "${ID}" == "Data"
        CreateShortcut "${PATH}" "${TARGET}" "--open-data"
      !else
        CreateShortcut "${PATH}" "${TARGET}"
      !endif
      ${IfNot} ${Errors}
        GetFileTime "${PATH}" $0 $1
        WriteRegStr HKCU "${ARP}" "Link${ID}" "$0-$1"
      ${EndIf}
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

!macro RemoveLinks
  !insertmacro Link remove Desktop "$DESKTOP\BenchView.lnk" ""
  !insertmacro Link remove App "${MENU}\BenchView.lnk" ""
  !insertmacro Link remove Data "${MENU}\打开数据目录.lnk" ""
  !insertmacro Link remove Media "${MENU}\打开媒体目录.lnk" ""
  !insertmacro Link remove Remove "${MENU}\卸载 BenchView.lnk" ""
  RMDir "${MENU}"
!macroend

; Keep the marker beside any user content so a later reinstall can safely
; recognize this directory. Never remove subfolders or use recursive deletion.
!macro RemoveRemaining DIR
  Delete "${DIR}\使用说明.md"
  Delete "${DIR}\LICENSE"
  Delete "${DIR}\Uninstall.exe"
  ClearErrors
  FindFirst $0 $1 "${DIR}\*"
  ${IfNot} ${Errors}
    ${DoWhile} $1 != ""
      ${If} $1 != "."
      ${AndIf} $1 != ".."
      ${AndIf} $1 != "BenchView.installed"
        ${ExitDo}
      ${EndIf}
      FindNext $0 $1
    ${Loop}
    FindClose $0
    ${If} $1 == ""
      Delete "${DIR}\BenchView.installed"
      RMDir "${DIR}"
    ${EndIf}
  ${EndIf}
!macroend

Section "BenchView"
  !insertmacro CheckRunning
  ; Silent installations skip the page callbacks, including DirectoryLeave.
  Call CheckDestination
  ${If} $Reject != ""
    !insertmacro StopSetup "$Reject$\r$\n$INSTDIR"
  ${EndIf}
  ClearErrors
  SetOutPath "$INSTDIR"
  ${If} ${Errors}
    !insertmacro StopSetup "无法创建安装目录，请选择可写位置。"
  ${EndIf}
  Call CheckDestination
  ${If} $Reject != ""
    !insertmacro StopSetup "$Reject$\r$\n$INSTDIR"
  ${EndIf}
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
  WriteRegDWORD HKCU "${ARP}" "StartMenuShortcut" $MenuChoice
  ${If} ${Errors}
    !insertmacro StopSetup "无法写入当前用户的安装信息，请检查权限。"
  ${EndIf}

  ${If} $Previous != ""
    !insertmacro RemoveLinks
  ${EndIf}
  ${If} $MenuChoice == ${BST_CHECKED}
    CreateDirectory "${MENU}"
    !insertmacro Link add App "${MENU}\BenchView.lnk" "$INSTDIR\BenchView.exe"
    !insertmacro Link add Data "${MENU}\打开数据目录.lnk" "$INSTDIR\BenchView.exe"
    !insertmacro Link add Media "${MENU}\打开媒体目录.lnk" "$INSTDIR"
    !insertmacro Link add Remove "${MENU}\卸载 BenchView.lnk" "$INSTDIR\Uninstall.exe"
  ${EndIf}
  ${If} $DesktopChoice == ${BST_CHECKED}
    !insertmacro Link add Desktop "$DESKTOP\BenchView.lnk" "$INSTDIR\BenchView.exe"
  ${EndIf}
  ${If} $Previous != ""
  ${AndIf} $Previous != $INSTDIR
    StrCpy $Candidate $Previous
    Call ValidateFolder
    ${If} $Marked == 1
      ClearErrors
      Delete "$Previous\BenchView.exe"
      ${IfNot} ${Errors}
        !insertmacro RemoveRemaining "$Previous"
      ${EndIf}
    ${EndIf}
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
  StrCpy $Candidate $INSTDIR
  Call un.ValidateFolder
  ${If} $Marked != 1
    !insertmacro StopSetup "安装目录已更改，卸载已取消。"
  ${EndIf}
  SetOutPath "$TEMP"
  ClearErrors
  Delete "$INSTDIR\BenchView.exe"
  ${If} ${Errors}
    !insertmacro StopSetup "无法移除 BenchView。请退出程序后重试。"
  ${EndIf}
  !insertmacro RemoveLinks
  !insertmacro RemoveRemaining "$INSTDIR"
  DeleteRegKey HKCU "${ARP}"
SectionEnd
