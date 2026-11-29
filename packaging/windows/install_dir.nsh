; SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
;
; SPDX-License-Identifier: GPL-2.0-or-later

; The install folder rule (owner decision 2026-11-29, a: standard folders
; only). Included by sethlans.nsi.
;
; Sethlans installs only in a folder under Program Files. Only
; administrators can change files there, and the programs in it run
; elevated (the uninstaller, unattended setup) or are named in firewall
; rules (both caddy.exe and run_worker.exe). A folder elsewhere, such as
; C:\Sethlans, inherits Modify for Authenticated Users from the drive root,
; so any account could swap those programs. The data folder is a separate
; choice made at setup and can be on any drive.
;
; The check runs in .onVerifyInstDir (the directory page will not go on),
; in .onInit for every install (/D= skips the page in silent mode) before the upgrade
; path removes anything, and again first thing in the Core section.

!define INSTALL_DIR_REFUSED "Sethlans installs only under Program Files, where only administrators can change its programs. Your data folder is chosen separately during setup and can be on any drive."
!define FILE_ATTRIBUTE_REPARSE_POINT "0x400"

; Pop "" when $INSTDIR is a folder under Program Files (compared without
; case after GetFullPathName, which resolves "..", "." and "/"), and not
; itself a link or junction; else the reason.
Function InstallDirProblem
  Push $0
  Push $1
  Push $2
  Push $3
  Push $4
  StrCpy $0 ""
  ; 0 is a failure; a length of NSIS_MAX_STRLEN or more means the buffer was
  ; too small and holds no path. Either way the folder is refused.
  System::Call 'kernel32::GetFullPathName(t "$INSTDIR", i ${NSIS_MAX_STRLEN}, t .r1, p 0) i .r3'
  ${If} $3 = 0
  ${OrIf} $3 >= ${NSIS_MAX_STRLEN}
    StrCpy $1 ""
  ${EndIf}
  System::Call 'kernel32::GetFullPathName(t "$PROGRAMFILES64", i ${NSIS_MAX_STRLEN}, t .r2, p 0) i .r3'
  ${If} $3 = 0
  ${OrIf} $3 >= ${NSIS_MAX_STRLEN}
    StrCpy $2 ""
  ${EndIf}
  ; One trailing backslash goes, so "<Program Files>\" is not a folder under it.
  StrCpy $3 $1 "" -1
  ${If} $3 == "\"
    StrCpy $1 $1 -1
  ${EndIf}
  ${If} $1 == ""
  ${OrIf} $2 == ""
    StrCpy $0 "${INSTALL_DIR_REFUSED}"
  ${Else}
    StrCpy $2 "$2\"
    StrLen $3 $2
    StrCpy $4 $1 $3
    StrCpy $3 $1 "" $3
    ${If} $4 != $2
    ${OrIf} $3 == ""
      StrCpy $0 "${INSTALL_DIR_REFUSED}"
    ${EndIf}
  ${EndIf}
  ${If} $0 == ""
    System::Call 'kernel32::GetFileAttributes(t "$1") i .r3'
    ${If} $3 <> -1
      IntOp $3 $3 & ${FILE_ATTRIBUTE_REPARSE_POINT}
      ${If} $3 <> 0
        StrCpy $0 "$1 is a link or junction. Choose a plain folder under Program Files. Nothing was installed."
      ${EndIf}
    ${EndIf}
  ${EndIf}
  Pop $4
  Pop $3
  Pop $2
  Pop $1
  Exch $0
FunctionEnd

; The directory page: Next stays disabled for any other folder.
Function .onVerifyInstDir
  Push $0
  Call InstallDirProblem
  Pop $0
  ${If} $0 != ""
    Pop $0
    Abort
  ${EndIf}
  Pop $0
FunctionEnd

; Refuse a folder that is not allowed: the reason, exit code 2, nothing
; installed or removed. When a Sethlans install is registered (in .onInit
; the folder starts as its folder), say to uninstall it first. Clobbers $0
; and $1. PRODUCT_UNINST_KEY comes from sethlans.nsi at insertion.
!macro REFUSE_INSTALL_DIR
  Call InstallDirProblem
  Pop $0
  ${If} $0 != ""
    ReadRegStr $1 HKLM "${PRODUCT_UNINST_KEY}" "UninstallString"
    ${If} $1 != ""
      StrCpy $0 "$0 If Sethlans is already installed outside Program Files, uninstall it first, then run this installer again."
    ${EndIf}
    DetailPrint "$0"
    MessageBox MB_OK|MB_ICONSTOP "$0" /SD IDOK
    SetErrorLevel 2
    Abort "Sethlans was not installed."
  ${EndIf}
!macroend
