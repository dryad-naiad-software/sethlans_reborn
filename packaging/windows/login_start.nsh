; SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
;
; SPDX-License-Identifier: GPL-2.0-or-later

; Start-at-login entry removal on uninstall (FR-AL-7). Included by sethlans.nsi.
; The launcher writes the value Sethlans under
; HKCU\Software\Microsoft\Windows\CurrentVersion\Run as
; "<program>" --no-browser. The uninstaller removes it in the running
; account's HKCU and in every loaded HKU\<SID> hive, each only when its program
; is under $INSTDIR. Users not logged on keep a dead value (it names a program
; that no longer exists).

!define LOGIN_RUN_KEY "Software\Microsoft\Windows\CurrentVersion\Run"
!define LOGIN_RUN_VALUE "Sethlans"

; un.LoginEntryIsOurs: pops the Run value, pushes "1" when its program is under
; $INSTDIR, else "0". The leading quote is dropped and the rest compared with
; "$INSTDIR\" (trailing backslash, so a sibling folder such as Sethlans2 does
; not match); NSIS string compares ignore case.
Function un.LoginEntryIsOurs
  Exch $0
  Push $1
  Push $2
  StrCpy $1 $0 1
  ${If} $1 == '"'
    StrCpy $0 $0 "" 1
  ${EndIf}
  StrCpy $1 "$INSTDIR\"
  StrLen $2 $1
  StrCpy $0 $0 $2
  ${If} $0 == $1
    StrCpy $0 "1"
  ${Else}
    StrCpy $0 "0"
  ${EndIf}
  Pop $2
  Pop $1
  Exch $0
FunctionEnd

!macro LOGIN_ENTRY_REMOVE_IN ROOT SUBKEY
  ClearErrors
  ReadRegStr $0 ${ROOT} "${SUBKEY}" "${LOGIN_RUN_VALUE}"
  ${IfNot} ${Errors}
    Push $0
    Call un.LoginEntryIsOurs
    Pop $0
    ${If} $0 == "1"
      DeleteRegValue ${ROOT} "${SUBKEY}" "${LOGIN_RUN_VALUE}"
    ${EndIf}
  ${EndIf}
!macroend

Function un.RemoveLoginStartEntries
  Push $0
  Push $1
  Push $2
  !insertmacro LOGIN_ENTRY_REMOVE_IN HKCU "${LOGIN_RUN_KEY}"
  ; Every loaded hive; HKU\<SID>_Classes has no Run key, so its read just fails.
  StrCpy $2 0
  login_next_hive:
    EnumRegKey $1 HKU "" $2
    StrCmp $1 "" login_hives_done
    IntOp $2 $2 + 1
    !insertmacro LOGIN_ENTRY_REMOVE_IN HKU "$1\${LOGIN_RUN_KEY}"
    Goto login_next_hive
  login_hives_done:
  Pop $2
  Pop $1
  Pop $0
FunctionEnd
