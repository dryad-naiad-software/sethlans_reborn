; SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
;
; SPDX-License-Identifier: GPL-2.0-or-later

; Sethlans NSIS Installer Script
; Builds a Windows installer from PyInstaller output directories.

Unicode true

!include "MUI2.nsh"
!include "FileFunc.nsh"
!include "LogicLib.nsh"
!include "nsDialogs.nsh"
; Unreal Engine editor firewall rules (issue #233); defines
; AddUnrealEditorFirewallRules and (un.)DeleteUnrealEditorFirewallRules.
!include "unreal_firewall.nsh"
; (un.)ReadSethlansResult: reads the launcher's JSON result files.
!include "launcher_result.nsh"
; InstallDirProblem, .onVerifyInstDir, REFUSE_INSTALL_DIR: Program Files only.
!include "install_dir.nsh"

; --- Installer metadata ---
!define PRODUCT_NAME "Sethlans"
!define PRODUCT_PUBLISHER "Dryad and Naiad Software LLC"
!define PRODUCT_WEB_SITE "https://github.com/dryad-naiad-software/sethlans_reborn"
!define PRODUCT_UNINST_KEY "Software\Microsoft\Windows\CurrentVersion\Uninstall\${PRODUCT_NAME}"
!define PRODUCT_REG_KEY "Software\Sethlans"

; Version is injected at build time via /DPRODUCT_VERSION=x.y.z
!ifndef PRODUCT_VERSION
  !define PRODUCT_VERSION "0.1.0"
!endif

; Root directory containing the four PyInstaller bundle dirs
; (manager/, worker/, tray_helper/, launcher/). Defaults to the
; legacy location at repo root; the build script overrides this to
; ../../.tmp/dist so generated files stay in the gitignored .tmp/.
!ifndef DIST_ROOT
  !define DIST_ROOT "..\..\dist"
!endif

Name "${PRODUCT_NAME} ${PRODUCT_VERSION}"
OutFile "sethlans-${PRODUCT_VERSION}-windows-x64.exe"
InstallDir "$PROGRAMFILES64\Sethlans"
InstallDirRegKey HKLM "${PRODUCT_REG_KEY}" "InstallDir"
RequestExecutionLevel admin

; --- UI configuration ---
; No "Run Sethlans" box on the finish page: the installer is elevated, and Sethlans must
; never start with its token (FR-IN-1). People start it from the Start
; Menu as themselves.
!define MUI_ABORTWARNING
!define MUI_ICON "sethlans.ico"
!define MUI_UNICON "sethlans.ico"

; --- Pages ---
!insertmacro MUI_PAGE_WELCOME
!insertmacro MUI_PAGE_LICENSE "..\..\LICENSE"
; Only folders under Program Files are accepted (install_dir.nsh).
!define MUI_DIRECTORYPAGE_TEXT_TOP "${INSTALL_DIR_REFUSED}"
!insertmacro MUI_PAGE_DIRECTORY
!insertmacro MUI_PAGE_COMPONENTS
!insertmacro MUI_PAGE_INSTFILES
; The finish page asks about a restart only when the graphics timeout was
; changed (graphics_timeout.nsh sets the reboot flag); "later" is preselected.
!define MUI_FINISHPAGE_TEXT_REBOOT "Sethlans is installed and ready to use. The longer graphics timeout starts to work after Windows is restarted.$\r$\n$\r$\nRestart Windows now?"
!define MUI_FINISHPAGE_TEXT_REBOOTNOW "Restart now"
!define MUI_FINISHPAGE_TEXT_REBOOTLATER "I will restart later"
!define MUI_FINISHPAGE_REBOOTLATER_DEFAULT
!insertmacro MUI_PAGE_FINISH

!insertmacro MUI_UNPAGE_CONFIRM
; Custom page: keep or remove the data (interactive uninstall only).
; Skipped on silent uninstalls; the silent path reads /REMOVE_DATA=1
; from the command line in un.onInit instead.
UninstPage custom un.RemoveDataPage un.RemoveDataPageLeave
!insertmacro MUI_UNPAGE_INSTFILES

!insertmacro MUI_LANGUAGE "English"

; --- Install parameters ---
; /S                  silent install (NSIS built-in)
; /SETUP_FILE=<path>  after installing, set Sethlans up from this answers
;                     file (absolute path) for the account running the
;                     installer, which becomes the Sethlans user:
;                       run_launcher.exe --setup-file <path> --setup-only
;                                        --setup-result <new file>
;                     Refused for the SYSTEM account. Secrets come from the
;                     file's *_file entries or SETHLANS_SETUP_* variables,
;                     never from this command line. A silent caller gets
;                     the exit code (0 set up, 1 invalid answers, 2 any
;                     other failure) and the reasons in
;                     <settings folder>\logs\unattended-setup.log. A refusal
;                     before installing (SYSTEM, an account that cannot be
;                     checked, a bad path) is exit 2 with nothing installed.
;                     Interactive runs also list the reasons in the details.
; /GRAPHICS_TIMEOUT=1 raise the Windows graphics timeout to 60 seconds, on any
;                     computer (graphics_timeout.nsh). Only 1 counts. Works
;                     after a restart, which a silent install never does or
;                     reports; the exit code is the same as without it.
;
; --- Uninstall parameters ---
; /S                  silent uninstall (NSIS built-in)
; /REMOVE_DATA=1      also remove the Sethlans settings and data of the
;                     account running the uninstaller (FR-IN-5), through
;                     run_launcher.exe --remove-data. Only Sethlans's own
;                     names go; other files, and the folders that hold
;                     them, stay. Default: keep everything.
;
; Example (silent + remove data):
;   uninstall.exe /S /REMOVE_DATA=1

; The three programs the firewall rules are tied to (FR-IN-2). PyInstaller 6
; puts a bundle's binaries in its _internal contents directory.
!define MANAGER_CADDY_EXE "$INSTDIR\bin\launcher\_internal\caddy.exe"
!define WORKER_EXE "$INSTDIR\bin\worker\run_worker.exe"
!define WORKER_CADDY_EXE "$INSTDIR\bin\worker\_internal\caddy.exe"
!define LAUNCHER_EXE "$INSTDIR\bin\launcher\run_launcher.exe"

Var SETUP_FILE
Var REMOVE_DATA
Var UPGRADE
Var KeepDataRadio
Var RemoveDataRadio
Var ExecCode

; StrContains and RunForOutput.
!include "installer_helpers.nsh"
; IsSystemAccount, REFUSE_SETUP, CHECK_SETUP_FILE and RunUnattendedSetup.
!include "unattended_setup.nsh"
; un.RemoveDataPage, its callbacks and un.RemoveSethlansData.
!include "remove_data.nsh"
; un.RemoveLoginStartEntries (FR-AL-7).
!include "login_start.nsh"

; Stop every Sethlans process so files can be replaced or removed; used by
; the upgrade path and the uninstaller. The launcher goes first, so it
; restarts nothing; /T also ends the Caddy children of the launcher and the
; worker, and the FFmpeg of a manager whose launcher is gone (issue #835: it
; lies in bin\ and would keep its file locked). caddy.exe and ffmpeg.exe are
; never stopped by name: other programs use them too.
!macro SETHLANS_STOP_PROCESSES
  nsExec::ExecToLog '"$SYSDIR\taskkill.exe" /F /T /IM run_launcher.exe'
  Pop $ExecCode
  nsExec::ExecToLog '"$SYSDIR\taskkill.exe" /F /T /IM run_manager.exe'
  Pop $ExecCode
  nsExec::ExecToLog '"$SYSDIR\taskkill.exe" /F /T /IM run_worker.exe'
  Pop $ExecCode
  nsExec::ExecToLog '"$SYSDIR\taskkill.exe" /F /IM run_tray_helper.exe'
  Pop $ExecCode
  ; Older installs shipped a separate setup wizard; stop it too so its
  ; files can go. Kept for good, like its firewall rule delete.
  nsExec::ExecToLog '"$SYSDIR\taskkill.exe" /F /IM run_wizard.exe'
  Pop $ExecCode
!macroend

; Delete every Sethlans firewall rule (FR-IN-2); used before the install adds
; its rules and by the uninstaller. First every rule on the three programs,
; which also clears "Block" rules Windows made when someone dismissed a
; firewall prompt (a block rule beats an allow rule); then the rule names
; of older installs (Windows Firewall accepts duplicate names).
!macro SETHLANS_DELETE_FIREWALL_RULES
  nsExec::ExecToLog '"$SYSDIR\netsh.exe" advfirewall firewall delete rule name=all program="${MANAGER_CADDY_EXE}"'
  Pop $ExecCode
  nsExec::ExecToLog '"$SYSDIR\netsh.exe" advfirewall firewall delete rule name=all program="${WORKER_EXE}"'
  Pop $ExecCode
  nsExec::ExecToLog '"$SYSDIR\netsh.exe" advfirewall firewall delete rule name=all program="${WORKER_CADDY_EXE}"'
  Pop $ExecCode
  nsExec::ExecToLog '"$SYSDIR\netsh.exe" advfirewall firewall delete rule name="Sethlans Manager (TCP 8080)"'
  Pop $ExecCode
  nsExec::ExecToLog '"$SYSDIR\netsh.exe" advfirewall firewall delete rule name="Sethlans Worker (TCP 8081)"'
  Pop $ExecCode
  nsExec::ExecToLog '"$SYSDIR\netsh.exe" advfirewall firewall delete rule name="Sethlans Broadcast (UDP 8082)"'
  Pop $ExecCode
  ; Added only by older installs (the old setup wizard); never re-added.
  nsExec::ExecToLog '"$SYSDIR\netsh.exe" advfirewall firewall delete rule name="Sethlans Wizard (Setup)"'
  Pop $ExecCode
!macroend

Function .onInit
  ${GetParameters} $0
  StrCpy $SETUP_FILE ""
  ${GetOptions} $0 "/SETUP_FILE=" $SETUP_FILE

  ; --- Unattended setup checks (FR-IN-1), before any file is touched ---
  ${If} $SETUP_FILE != ""
    !insertmacro CHECK_SETUP_FILE
  ${EndIf}

  ; The Program Files rule, before the upgrade removes anything. A silent
  ; install skips the directory page (/D= sets the folder); an interactive
  ; one starts from the previous install's folder, so an old install
  ; elsewhere is refused here rather than uninstalled first (uninstall it,
  ; then install again). The page checks any folder chosen later.
  !insertmacro REFUSE_INSTALL_DIR

  ; --- Auto-upgrade: detect and remove prior installation ---
  ReadRegStr $R0 HKLM "${PRODUCT_UNINST_KEY}" "UninstallString"
  StrCmp $R0 "" upgrade_done

    ; Confirm upgrade with user (skip prompt for silent installs)
    ${IfNot} ${Silent}
      MessageBox MB_OKCANCEL|MB_ICONEXCLAMATION \
        "${PRODUCT_NAME} is already installed.$\n$\nClick OK to remove the previous version, or Cancel to abort this upgrade." \
        IDOK upgrade_proceed
      Abort
      upgrade_proceed:
    ${EndIf}

    ; Kill running Sethlans processes to release file locks BEFORE uninstaller runs
    !insertmacro SETHLANS_STOP_PROCESSES

    ; Remove the Unreal editor rules named in the prior install's record
    ; file (issue #233) before its uninstaller deletes that file. Older
    ; installs have no record file, which makes this a no-op.
    Call DeleteUnrealEditorFirewallRules

    ; Run the previous uninstaller silently with _?=$INSTDIR so it blocks until done
    ; and does not self-delete. It keeps the user's data (no /REMOVE_DATA) and,
    ; given /UPGRADE=1, the start-at-login entry (FR-AL-7) and the graphics
    ; timeout with what it was before (issue #729).
    ; We then clean up the leftover uninstaller + bin dir.
    ; UninstallString is stored already quoted ('"$INSTDIR\uninstall.exe"'),
    ; so drop those quotes first and quote the path once here; quoting it
    ; twice made the command ""...\uninstall.exe"" (issue #379).
    StrCpy $R1 $R0 1
    ${If} $R1 == '"'
      StrCpy $R0 $R0 "" 1
      StrCpy $R1 $R0 "" -1
      ${If} $R1 == '"'
        StrCpy $R0 $R0 -1
      ${EndIf}
    ${EndIf}
    ExecWait '"$R0" /S /UPGRADE=1 _?=$INSTDIR'

    Delete "$INSTDIR\uninstall.exe"
    RMDir /r "$INSTDIR\bin"
    ; The old firewall rules go in the Core section, on every install.
  upgrade_done:

  ; The graphics timeout box: ticked, shown or hidden.
  Call InitGraphicsTimeout
FunctionEnd

; --- Main install section ---
Section "Sethlans Core" SEC_CORE
  SectionIn RO  ; Required, cannot be deselected

  ; The Program Files rule once more, before any file goes in
  ; (install_dir.nsh); a refusal stops here with exit code 2.
  !insertmacro REFUSE_INSTALL_DIR

  SetOutPath "$INSTDIR"

  ; Copy PyInstaller output directories
  SetOutPath "$INSTDIR\bin\manager"
  File /r "${DIST_ROOT}\manager\*.*"

  SetOutPath "$INSTDIR\bin\worker"
  File /r "${DIST_ROOT}\worker\*.*"

  SetOutPath "$INSTDIR\bin\tray_helper"
  File /r "${DIST_ROOT}\tray_helper\*.*"

  SetOutPath "$INSTDIR\bin\launcher"
  File /r "${DIST_ROOT}\launcher\*.*"

  ; Copy license and version metadata
  SetOutPath "$INSTDIR"
  File "..\..\LICENSE"

  ; Write version.json
  FileOpen $0 "$INSTDIR\version.json" w
  FileWrite $0 '{"version": "${PRODUCT_VERSION}", "platform": "windows-x64"}'
  FileClose $0

  ; Write registry keys
  WriteRegStr HKLM "${PRODUCT_REG_KEY}" "InstallDir" "$INSTDIR"
  WriteRegStr HKLM "${PRODUCT_REG_KEY}" "Version" "${PRODUCT_VERSION}"

  ; Register uninstaller in Add/Remove Programs
  WriteUninstaller "$INSTDIR\uninstall.exe"
  WriteRegStr HKLM "${PRODUCT_UNINST_KEY}" "DisplayName" "${PRODUCT_NAME}"
  WriteRegStr HKLM "${PRODUCT_UNINST_KEY}" "UninstallString" '"$INSTDIR\uninstall.exe"'
  WriteRegStr HKLM "${PRODUCT_UNINST_KEY}" "DisplayIcon" "$INSTDIR\bin\launcher\run_launcher.exe"
  WriteRegStr HKLM "${PRODUCT_UNINST_KEY}" "DisplayVersion" "${PRODUCT_VERSION}"
  WriteRegStr HKLM "${PRODUCT_UNINST_KEY}" "Publisher" "${PRODUCT_PUBLISHER}"
  WriteRegStr HKLM "${PRODUCT_UNINST_KEY}" "URLInfoAbout" "${PRODUCT_WEB_SITE}"
  WriteRegDWORD HKLM "${PRODUCT_UNINST_KEY}" "NoModify" 1
  WriteRegDWORD HKLM "${PRODUCT_UNINST_KEY}" "NoRepair" 1

  ; Calculate install size
  ${GetSize} "$INSTDIR" "/S=0K" $0 $1 $2
  IntFmt $0 "0x%08X" $0
  WriteRegDWORD HKLM "${PRODUCT_UNINST_KEY}" "EstimatedSize" $0

  ; --- Windows Firewall (FR-IN-2) ---
  ; First every Sethlans rule, old names included.
  !insertmacro SETHLANS_DELETE_FIREWALL_RULES
  ; Then three inbound allow rules, private and domain profiles only
  ; (networks classed Public are not covered):
  ;  - the manager's Caddy: the setup page and the manager, on whichever
  ;    port they use (8080, or the first free of 8080-8089 for setup);
  ;  - the worker's discovery receiver, multicast on UDP 8082;
  ;  - the worker's own Caddy: the worker page (8081 by default).
  nsExec::ExecToLog '"$SYSDIR\netsh.exe" advfirewall firewall add rule name="Sethlans Manager (Caddy)" dir=in action=allow protocol=TCP profile=private,domain program="${MANAGER_CADDY_EXE}"'
  Pop $ExecCode
  nsExec::ExecToLog '"$SYSDIR\netsh.exe" advfirewall firewall add rule name="Sethlans Discovery (UDP 8082)" dir=in action=allow protocol=UDP localport=8082 profile=private,domain program="${WORKER_EXE}"'
  Pop $ExecCode
  nsExec::ExecToLog '"$SYSDIR\netsh.exe" advfirewall firewall add rule name="Sethlans Worker Page (Caddy)" dir=in action=allow protocol=TCP profile=private,domain program="${WORKER_CADDY_EXE}"'
  Pop $ExecCode

  ; One rule per supported Unreal Engine editor on this machine (issue #233).
  ; Engines installed later get theirs when the installer is re-run.
  Call AddUnrealEditorFirewallRules
SectionEnd

; --- Start Menu shortcuts ---
Section "Start Menu Shortcuts" SEC_STARTMENU
  CreateDirectory "$SMPROGRAMS\${PRODUCT_NAME}"
  CreateShortCut "$SMPROGRAMS\${PRODUCT_NAME}\Sethlans.lnk" "$INSTDIR\bin\launcher\run_launcher.exe"
  CreateShortCut "$SMPROGRAMS\${PRODUCT_NAME}\Uninstall.lnk" "$INSTDIR\uninstall.exe"
SectionEnd

; --- Desktop shortcut (optional) ---
Section /o "Desktop Shortcut" SEC_DESKTOP
  CreateShortCut "$DESKTOP\Sethlans.lnk" "$INSTDIR\bin\launcher\run_launcher.exe"
SectionEnd

; --- Longer graphics timeout (optional, issue #729) ---
; The section SEC_GRAPHICS_TIMEOUT, InitGraphicsTimeout and
; un.RestoreGraphicsTimeout.
!include "graphics_timeout.nsh"

; --- Unattended setup (FR-IN-1), last, so a failure leaves the
; program installed and only the setup undone ---

Section "-Unattended setup" SEC_SETUP
  ${If} $SETUP_FILE != ""
    SetOutPath "$INSTDIR"
    Call RunUnattendedSetup
    Pop $0
    ${If} $0 == "0"
      DetailPrint "Unattended setup finished."
    ${Else}
      ReadEnvStr $1 SETHLANS_SETTINGS_DIR
      ${If} $1 == ""
        ReadEnvStr $1 LOCALAPPDATA
        StrCpy $1 "$1\Sethlans"
      ${EndIf}
      DetailPrint "Unattended setup failed; the log is $1\logs\unattended-setup.log"
      SetErrorLevel $0
      MessageBox MB_OK|MB_ICONSTOP "Sethlans is installed, but unattended setup from $SETUP_FILE failed. See the details here and $1\logs\unattended-setup.log." /SD IDOK
      Abort "Unattended setup failed."
    ${EndIf}
  ${EndIf}
SectionEnd

; --- Section descriptions ---
!insertmacro MUI_FUNCTION_DESCRIPTION_BEGIN
  !insertmacro MUI_DESCRIPTION_TEXT ${SEC_CORE} "Core Sethlans application files (required)."
  !insertmacro MUI_DESCRIPTION_TEXT ${SEC_STARTMENU} "Create Start Menu shortcuts."
  !insertmacro MUI_DESCRIPTION_TEXT ${SEC_DESKTOP} "Create a Desktop shortcut."
  !insertmacro MUI_DESCRIPTION_TEXT ${SEC_GRAPHICS_TIMEOUT} "${GRAPHICS_TIMEOUT_DESCRIPTION}"
!insertmacro MUI_FUNCTION_DESCRIPTION_END

; --- Uninstall: parse /REMOVE_DATA=1 from silent invocations ---
Function un.onInit
  StrCpy $REMOVE_DATA "0"
  StrCpy $UPGRADE "0"

  ${GetParameters} $0
  ${GetOptions} $0 "/REMOVE_DATA=" $REMOVE_DATA
  ${GetOptions} $0 "/UPGRADE=" $UPGRADE
  ${If} $UPGRADE != "1"
    StrCpy $UPGRADE "0"
  ${EndIf}

  ; Treat any non-empty, non-"0" value as truthy. NSIS has no native
  ; bool type and operators have historically passed e.g. "yes" or
  ; "true" expecting it to work; normalize to "0" or "1" here.
  ${If} $REMOVE_DATA != "0"
  ${AndIf} $REMOVE_DATA != ""
    StrCpy $REMOVE_DATA "1"
  ${Else}
    StrCpy $REMOVE_DATA "0"
  ${EndIf}
FunctionEnd

; --- Uninstaller ---
Section "Uninstall"
  ; Stop services if running. run_launcher.exe is included alongside
  ; the worker/manager/tray execs because it holds the
  ; single-instance lock and supervises the others; without killing
  ; it first, RMDir /r on $INSTDIR\bin can fail with file-locked
  ; errors and leave a zombie launcher process running. The .onInit
  ; upgrade path already kills it for the same reason.
  !insertmacro SETHLANS_STOP_PROCESSES

  ; User data: kept unless asked (silent: /REMOVE_DATA=1 in un.onInit;
  ; interactive: the keep-or-remove page). Runs before bin\ goes, since it
  ; needs the launcher.
  ${If} $REMOVE_DATA == "1"
    Call un.RemoveSethlansData
  ${Else}
    DetailPrint "Sethlans settings and data were kept. Uninstall with /REMOVE_DATA=1 to remove them."
  ${EndIf}

  ; The start-at-login entry (FR-AL-7). An upgrade keeps it: the new install
  ; starts from the same program path.
  ${If} $UPGRADE == "1"
    DetailPrint "Upgrade: the start-at-login entry was kept."
  ${Else}
    Call un.RemoveLoginStartEntries
  ${EndIf}

  ; The graphics timeout, when the installer raised it (issue #729). An
  ; upgrade keeps it, and what it was before.
  ${If} $UPGRADE == "1"
    DetailPrint "Upgrade: the graphics timeout was kept as it is."
  ${Else}
    Call un.RestoreGraphicsTimeout
  ${EndIf}

  ; Remove Windows Firewall rules (FR-IN-2), the same list the install clears.
  !insertmacro SETHLANS_DELETE_FIREWALL_RULES
  ; Unreal editor rules listed in $INSTDIR's record file (issue #233);
  ; also deletes the record file so RMDir "$INSTDIR" below can succeed.
  Call un.DeleteUnrealEditorFirewallRules

  ; Remove files
  RMDir /r "$INSTDIR\bin"
  Delete "$INSTDIR\LICENSE"
  Delete "$INSTDIR\version.json"
  Delete "$INSTDIR\uninstall.exe"
  RMDir "$INSTDIR"

  ; Remove shortcuts
  Delete "$SMPROGRAMS\${PRODUCT_NAME}\Sethlans.lnk"
  Delete "$SMPROGRAMS\${PRODUCT_NAME}\Uninstall.lnk"
  RMDir "$SMPROGRAMS\${PRODUCT_NAME}"
  Delete "$DESKTOP\Sethlans.lnk"

  ; Remove registry keys
  DeleteRegKey HKLM "${PRODUCT_UNINST_KEY}"
  DeleteRegKey HKLM "${PRODUCT_REG_KEY}"
SectionEnd
