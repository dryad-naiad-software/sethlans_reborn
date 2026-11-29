; SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
;
; SPDX-License-Identifier: GPL-2.0-or-later

; Uninstall data removal (FR-IN-5). Included by sethlans.nsi, after the
; LAUNCHER_EXE define and the REMOVE_DATA and RemoveDataCheckbox variables.

; --- Custom MUI page: data-removal checkbox ---
; Shown only on interactive uninstalls (NSIS auto-skips custom
; UninstPage entries when the uninstaller runs with /S).
; Default: unchecked, so the data is kept.
Function un.RemoveDataPage
  !insertmacro MUI_HEADER_TEXT "Remove User Data" \
    "Choose whether to also delete your Sethlans data."

  nsDialogs::Create 1018
  Pop $0
  ${If} $0 == error
    Abort
  ${EndIf}

  ${NSD_CreateLabel} 0 0 100% 48u "By default the uninstaller KEEPS your Sethlans settings and data (database, projects, render outputs) so you can reinstall later without losing work.$\r$\n$\r$\nCheck the box to also remove them for this account only: the manager and worker folders in the data folder, then the settings folder. Other files there are kept. This cannot be undone."

  ; Name the account: only its data is removed (decision 3a).
  ReadEnvStr $1 USERNAME
  ${NSD_CreateCheckbox} 0 56u 100% 12u \
    "Also remove the Sethlans settings and data of $1"
  Pop $RemoveDataCheckbox

  nsDialogs::Show
FunctionEnd

Function un.RemoveDataPageLeave
  ${NSD_GetState} $RemoveDataCheckbox $0
  ${If} $0 == ${BST_CHECKED}
    StrCpy $REMOVE_DATA "1"
  ${Else}
    StrCpy $REMOVE_DATA "0"
  ${EndIf}
FunctionEnd

; Remove the Sethlans settings and data of the account running the
; uninstaller (FR-IN-5, owner decisions 2a and 3a), through the installed
; launcher, so it runs while bin\ is still there. A refused or partial
; removal is reported here but does not fail the uninstall.
Function un.RemoveSethlansData
  ${IfNot} ${FileExists} "${LAUNCHER_EXE}"
    DetailPrint "Sethlans data was not removed: ${LAUNCHER_EXE} is missing."
    Return
  ${EndIf}
  InitPluginsDir
  StrCpy $1 "$PLUGINSDIR\remove-data-result.json"
  ; The account's own settings folder, never one a variable points at.
  System::Call 'kernel32::SetEnvironmentVariable(t "SETHLANS_SETTINGS_FILE", p 0)'
  System::Call 'kernel32::SetEnvironmentVariable(t "SETHLANS_SETTINGS_DIR", p 0)'
  DetailPrint "Removing this account's Sethlans settings and data"
  ClearErrors
  ExecWait '"${LAUNCHER_EXE}" --remove-data --remove-data-result "$1"' $2
  ${If} ${Errors}
    StrCpy $2 "error"
  ${EndIf}
  Push $1
  Call un.ReadSethlansResult
  Pop $3
  ${If} $2 == "0"
  ${AndIf} $3 == "1"
    DetailPrint "Sethlans data removal finished. Anything listed as Left was not Sethlans's and was kept."
  ${Else}
    ${If} $3 == ""
      DetailPrint "Data removal gave no readable result (exit $2)."
    ${ElseIf} $2 == "1"
      DetailPrint "Data removal was not fully done: see Left and Error above."
    ${Else}
      DetailPrint "Data removal was refused or could not run (exit $2): see Error above."
    ${EndIf}
    MessageBox MB_OK|MB_ICONEXCLAMATION "Some Sethlans data was not removed. Show details lists what was left and why." /SD IDOK
  ${EndIf}
FunctionEnd
