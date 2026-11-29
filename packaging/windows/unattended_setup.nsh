; SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
;
; SPDX-License-Identifier: GPL-2.0-or-later

; Unattended setup at install time (FR-IN-1, OQ-1). Included by sethlans.nsi,
; after installer_helpers.nsh, the LAUNCHER_EXE define and the SETUP_FILE
; variable.

; Pop "1" when the installer runs as the SYSTEM account (SID S-1-5-18), "0"
; for any other account, and "" when the account could not be told (whoami
; failed, timed out or printed no SID), which callers refuse. whoami prints
; "<domain\name>","<SID>"; the SID is the same in every language, the name
; is not.
Function IsSystemAccount
  Push $0
  Push $1
  Push '"$SYSDIR\whoami.exe" /user /fo csv /nh'
  Call RunForOutput
  Pop $0
  Pop $1
  ${If} $0 != "0"
    StrCpy $0 ""
  ${Else}
    Push $1
    Push '"S-1-5-18"'
    Call StrContains
    Pop $0
    ${If} $0 != "1"
      Push $1
      Push ',"S-1-'
      Call StrContains
      Pop $0
      ${If} $0 == "1"
        StrCpy $0 "0"
      ${Else}
        StrCpy $0 ""
      ${EndIf}
    ${EndIf}
  ${EndIf}
  Pop $1
  Exch $0
FunctionEnd

; Refuse a /SETUP_FILE= run before anything is copied or removed:
; stop with exit code 2 and the reason.
!macro REFUSE_SETUP MESSAGE
  MessageBox MB_OK|MB_ICONSTOP "${MESSAGE}" /SD IDOK
  SetErrorLevel 2
  Abort
!macroend

; The /SETUP_FILE= checks of .onInit: the account first, then the path, which
; must name an existing file (absolute, no double quote, not a folder).
; Each refusal is exit 2 with nothing installed or removed.
!macro CHECK_SETUP_FILE
  ; The launcher refuses SYSTEM too; this runs first, so nothing is installed.
  Call IsSystemAccount
  Pop $1
  ${If} $1 == "1"
    !insertmacro REFUSE_SETUP "Sethlans does not run unattended setup as the SYSTEM account. Run the installer as the account that will use Sethlans. Nothing was installed."
  ${ElseIf} $1 == ""
    !insertmacro REFUSE_SETUP "The account running the installer could not be checked. Nothing was installed."
  ${EndIf}
  ; A double quote would break out of the launcher's command line.
  Push $SETUP_FILE
  Push '"'
  Call StrContains
  Pop $1
  ${If} $1 == "1"
    !insertmacro REFUSE_SETUP "/SETUP_FILE= must not contain a double quote. Nothing was installed."
  ${EndIf}
  ; Absolute: "X:\..." or "\\server\...".
  StrCpy $2 $SETUP_FILE 2 1
  StrCpy $3 $SETUP_FILE 2
  ${If} $2 != ":\"
  ${AndIf} $3 != "\\"
    !insertmacro REFUSE_SETUP "/SETUP_FILE= needs the absolute path of the answers file. Nothing was installed."
  ${EndIf}
  StrCpy $2 $SETUP_FILE "" -1
  ${If} $2 == "\"
  ${OrIf} ${FileExists} "$SETUP_FILE\*.*"
    !insertmacro REFUSE_SETUP "/SETUP_FILE= needs the path of the answers file, not a folder. Nothing was installed."
  ${EndIf}
  ${IfNot} ${FileExists} "$SETUP_FILE"
    !insertmacro REFUSE_SETUP "The answers file $SETUP_FILE was not found. Nothing was installed."
  ${EndIf}
!macroend

; Push nothing; Pop the exit code to use: "0" set up, "1" invalid answers,
; "2" anything else (no result, a launch failure, an unknown code).
Function RunUnattendedSetup
  Push $0
  Push $1
  Push $2
  InitPluginsDir
  ; A fresh name in this run's own new plugins folder; the launcher
  ; creates the file and refuses one that already exists.
  StrCpy $0 "$PLUGINSDIR\setup-result.json"
  DetailPrint "Setting up Sethlans for this account from $SETUP_FILE"
  ClearErrors
  ExecWait '"${LAUNCHER_EXE}" --setup-file "$SETUP_FILE" --setup-only --setup-result "$0"' $1
  ${If} ${Errors}
    StrCpy $1 "error"
  ${EndIf}
  Push $0
  Call ReadSethlansResult
  Pop $2
  ${If} $1 == "0"
  ${AndIf} $2 == "1"
    StrCpy $0 "0"
  ${ElseIf} $2 == ""
    DetailPrint "The setup gave no readable result (exit $1)."
    StrCpy $0 "2"
  ${ElseIf} $1 == "1"
    StrCpy $0 "1"
  ${Else}
    StrCpy $0 "2"
  ${EndIf}
  Pop $2
  Pop $1
  Exch $0
FunctionEnd
