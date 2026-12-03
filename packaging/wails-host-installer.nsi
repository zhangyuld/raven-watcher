Unicode True
!include "MUI2.nsh"
!include "FileFunc.nsh"

!define APP_KEY "Software\Raven-Watcher\WailsHost"
!define UNINSTALL_KEY "Software\Microsoft\Windows\CurrentVersion\Uninstall\Raven-Watcher-WailsHost"
!define APP_EXE "Raven-Watcher-Host.exe"
!define INSTALL_MARKER ".raven-wails-install"

Name "渡鸦主机"
OutFile "${OUTPUT_EXE}"
InstallDir "$LOCALAPPDATA\Programs\Raven-Watcher-Host"
InstallDirRegKey HKCU "${APP_KEY}" "InstallLocation"
RequestExecutionLevel user
SetCompressor /SOLID lzma
!define MUI_ICON "${APP_ICON}"
!define MUI_FINISHPAGE_RUN "$INSTDIR\${APP_EXE}"
!define MUI_FINISHPAGE_RUN_TEXT "运行渡鸦主机"

!insertmacro MUI_PAGE_WELCOME
!define MUI_PAGE_CUSTOMFUNCTION_LEAVE VerifyFolder
!insertmacro MUI_PAGE_DIRECTORY
!insertmacro MUI_PAGE_INSTFILES
!insertmacro MUI_PAGE_FINISH
!insertmacro MUI_UNPAGE_CONFIRM
!insertmacro MUI_UNPAGE_INSTFILES
!insertmacro MUI_LANGUAGE "SimpChinese"

VIProductVersion "${PRODUCT_VERSION}.0"
VIAddVersionKey /LANG=${LANG_SIMPCHINESE} "ProductName" "渡鸦主机"
VIAddVersionKey /LANG=${LANG_SIMPCHINESE} "FileDescription" "渡鸦主机安装程序"
VIAddVersionKey /LANG=${LANG_SIMPCHINESE} "FileVersion" "${PRODUCT_VERSION}"
VIAddVersionKey /LANG=${LANG_SIMPCHINESE} "ProductVersion" "${PRODUCT_VERSION}"
VIAddVersionKey /LANG=${LANG_SIMPCHINESE} "LegalCopyright" "Raven Watcher"

Function VerifyFolder
  IfFileExists "$INSTDIR\*.*" 0 done
  IfFileExists "$INSTDIR\${INSTALL_MARKER}" done
  MessageBox MB_OK|MB_ICONEXCLAMATION "请选择空目录，或选择已安装渡鸦主机的目录。" /SD IDOK
  Abort
done:
FunctionEnd

Section "渡鸦主机"
  Call VerifyFolder
  SetShellVarContext current
  SetOutPath "$INSTDIR"
  ClearErrors
  FileOpen $0 "$INSTDIR\${INSTALL_MARKER}" w
  IfErrors failed
  FileClose $0
  File "${HOST_DIR}\${APP_EXE}"
  ClearErrors
  IfFileExists "$INSTDIR\resources\backend\*.*" 0 +2
  RMDir /r "$INSTDIR\resources\backend"
  IfErrors failed
  SetOutPath "$INSTDIR\resources\backend"
  File /r "${HOST_DIR}\resources\backend\*.*"
  SetOutPath "$INSTDIR\resources\frontend"
  File /r "${HOST_DIR}\resources\frontend\*.*"
  SetOutPath "$INSTDIR\resources\knowledge"
  File /r "${HOST_DIR}\resources\knowledge\*.*"
  SetOverwrite off
  SetOutPath "$INSTDIR\resources\tools"
  File /r "${HOST_DIR}\resources\tools\*.*"
  SetOutPath "$INSTDIR\resources\skills"
  File /r "${HOST_DIR}\resources\skills\*.*"
  SetOverwrite on
  SetOutPath "$INSTDIR"
  WriteUninstaller "$INSTDIR\Uninstall.exe"
  CreateShortcut "$SMPROGRAMS\渡鸦主机.lnk" "$INSTDIR\${APP_EXE}"
  WriteRegStr HKCU "${APP_KEY}" "InstallLocation" "$INSTDIR"
  WriteRegStr HKCU "${UNINSTALL_KEY}" "DisplayName" "渡鸦主机"
  WriteRegStr HKCU "${UNINSTALL_KEY}" "DisplayVersion" "${PRODUCT_VERSION}"
  WriteRegStr HKCU "${UNINSTALL_KEY}" "InstallLocation" "$INSTDIR"
  WriteRegStr HKCU "${UNINSTALL_KEY}" "DisplayIcon" "$INSTDIR\${APP_EXE}"
  WriteRegStr HKCU "${UNINSTALL_KEY}" "UninstallString" '"$INSTDIR\Uninstall.exe"'
  WriteRegDWORD HKCU "${UNINSTALL_KEY}" "NoModify" 1
  WriteRegDWORD HKCU "${UNINSTALL_KEY}" "NoRepair" 1
  Goto done
failed:
  MessageBox MB_OK|MB_ICONSTOP "无法写入安装目录，请检查目录权限。" /SD IDOK
  Abort
done:
SectionEnd

Section "Uninstall"
  IfFileExists "$INSTDIR\${INSTALL_MARKER}" 0 done
  SetShellVarContext current
  ClearErrors
  Delete "$INSTDIR\${APP_EXE}"
  IfErrors blocked
  Delete "$INSTDIR\${INSTALL_MARKER}"
  Delete "$INSTDIR\Uninstall.exe"
  RMDir /r "$INSTDIR\resources"
  RMDir "$INSTDIR"
  ReadRegStr $0 HKCU "${APP_KEY}" "InstallLocation"
  StrCmp $0 "$INSTDIR" 0 done
  Delete "$SMPROGRAMS\渡鸦主机.lnk"
  DeleteRegKey HKCU "${APP_KEY}"
  DeleteRegKey HKCU "${UNINSTALL_KEY}"
  Goto done
blocked:
  MessageBox MB_OK|MB_ICONEXCLAMATION "请退出渡鸦主机后重试。" /SD IDOK
  Abort
done:
SectionEnd
