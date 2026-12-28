; The setup program for Windows. Made by build.py win --installer; needs no administrator, because everything goes into the user's own folder.
Unicode true
Name "Kirinuki"
OutFile "${TO}"
InstallDir "$LOCALAPPDATA\Programs\Kirinuki"
InstallDirRegKey HKCU "Software\Kirinuki" "Folder"
RequestExecutionLevel user
SetCompressor /SOLID lzma
SetCompressorDictSize 64
ManifestDPIAware true
VIProductVersion "${VERSION}.0"
VIAddVersionKey "ProductName" "Kirinuki"
VIAddVersionKey "FileDescription" "Kirinuki setup"
VIAddVersionKey "FileVersion" "${VERSION}"
VIAddVersionKey "LegalCopyright" "Kirinuki contributors"

!include MUI2.nsh
!include x64.nsh
!define UNINSTALL "Software\Microsoft\Windows\CurrentVersion\Uninstall\Kirinuki"
!define MUI_ICON "${FROM}/kirinuki.ico"
!define MUI_UNICON "${FROM}/kirinuki.ico"
!define MUI_ABORTWARNING
!define MUI_FINISHPAGE_RUN "$INSTDIR\Kirinuki.exe"
!define MUI_FINISHPAGE_RUN_TEXT "Open Kirinuki"
!insertmacro MUI_PAGE_DIRECTORY
!insertmacro MUI_PAGE_COMPONENTS
!insertmacro MUI_PAGE_INSTFILES
!insertmacro MUI_PAGE_FINISH
!insertmacro MUI_UNPAGE_CONFIRM
!insertmacro MUI_UNPAGE_COMPONENTS
!insertmacro MUI_UNPAGE_INSTFILES
!insertmacro MUI_LANGUAGE "English"

Function .onInit
  ${IfNot} ${RunningX64}
    MessageBox MB_ICONSTOP "Kirinuki needs a 64-bit Windows." /SD IDOK
    Abort
  ${EndIf}
FunctionEnd

; Only what an earlier version put there. A folder that the user chose can hold other things.
!macro CLEAR
  ${If} ${FileExists} "$INSTDIR\kirinuki-cli.exe"
    DetailPrint "Closing Kirinuki"
    nsExec::Exec '"$INSTDIR\kirinuki-cli.exe" quit'
    Pop $0
    ; whatever still runs from here (seen only by the 64-bit PowerShell), such as a copy that was started with another data folder. Its files could not be replaced.
    System::Call 'kernel32::SetEnvironmentVariable(t "KIRINUKI_AT", t "$INSTDIR\")'
    nsExec::Exec `"$WINDIR\Sysnative\WindowsPowerShell\v1.0\powershell.exe" -NoProfile -NonInteractive -Command "Get-Process python,pythonw,ffmpeg,ffprobe,rclone,kirinuki,kirinuki-cli -ErrorAction SilentlyContinue | Where-Object { $$_.Path -and $$_.Path.StartsWith($$env:KIRINUKI_AT, 'OrdinalIgnoreCase') } | Stop-Process -Force; Start-Sleep 1"`
    Pop $0
  ${EndIf}
  ${If} ${FileExists} "$INSTDIR\app\portable"
    MessageBox MB_ICONSTOP "This folder has a portable copy that keeps its library inside it. Choose another folder." /SD IDOK
    Abort
  ${EndIf}
  RMDir /r "$INSTDIR\app"
  RMDir /r "$INSTDIR\python"
  Delete "$INSTDIR\Kirinuki.exe"
  Delete "$INSTDIR\kirinuki-cli.exe"
  Delete "$INSTDIR\kirinuki.ico"
!macroend

Section "Kirinuki" MAIN
  SectionIn RO
  !insertmacro CLEAR
  SetOutPath "$INSTDIR"
  File /r "${FROM}/*"
  WriteRegStr HKCU "Software\Kirinuki" "Folder" "$INSTDIR"
  WriteUninstaller "$INSTDIR\uninstall.exe"
  CreateShortcut "$SMPROGRAMS\Kirinuki.lnk" "$INSTDIR\Kirinuki.exe" "" "$INSTDIR\kirinuki.ico"
  WriteRegStr HKCU "${UNINSTALL}" "DisplayName" "Kirinuki"
  WriteRegStr HKCU "${UNINSTALL}" "DisplayVersion" "${VERSION}"
  WriteRegStr HKCU "${UNINSTALL}" "DisplayIcon" "$INSTDIR\kirinuki.ico"
  WriteRegStr HKCU "${UNINSTALL}" "Publisher" "Kirinuki contributors"
  WriteRegStr HKCU "${UNINSTALL}" "InstallLocation" "$INSTDIR"
  WriteRegStr HKCU "${UNINSTALL}" "UninstallString" '"$INSTDIR\uninstall.exe"'
  WriteRegStr HKCU "${UNINSTALL}" "QuietUninstallString" '"$INSTDIR\uninstall.exe" /S'
  WriteRegDWORD HKCU "${UNINSTALL}" "EstimatedSize" ${SIZE}
  WriteRegDWORD HKCU "${UNINSTALL}" "NoModify" 1
  WriteRegDWORD HKCU "${UNINSTALL}" "NoRepair" 1
SectionEnd

Section /o "Shortcut on the desktop" DESK
  CreateShortcut "$DESKTOP\Kirinuki.lnk" "$INSTDIR\Kirinuki.exe" "" "$INSTDIR\kirinuki.ico"
SectionEnd

Section "un.Kirinuki"
  SectionIn RO
  !insertmacro CLEAR
  Delete "$INSTDIR\uninstall.exe"
  RMDir "$INSTDIR"
  Delete "$SMPROGRAMS\Kirinuki.lnk"
  ${If} ${FileExists} "$DESKTOP\Kirinuki.lnk"
    Delete "$DESKTOP\Kirinuki.lnk"
  ${EndIf}
  DeleteRegKey HKCU "${UNINSTALL}"
  DeleteRegKey HKCU "Software\Kirinuki"
  DeleteRegValue HKCU "Software\Microsoft\Windows\CurrentVersion\Run" "Kirinuki"
SectionEnd

; Off unless ticked, and never in a silent removal. Videos in watched folders are not in here, uploaded ones are.
Section /o "un.My library: search data, bins and uploaded videos"
  RMDir /r "$LOCALAPPDATA\Kirinuki"
SectionEnd
