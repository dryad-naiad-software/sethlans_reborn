; SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
;
; SPDX-License-Identifier: GPL-2.0-or-later

; Uninstall data removal (FR-IN-5). Included by sethlans.nsi, after the
; LAUNCHER_EXE define and the REMOVE_DATA, KeepDataRadio and RemoveDataRadio
; variables.

; --- Custom MUI page: keep or remove the data (issue #938) ---
; Shown only on interactive uninstalls (NSIS auto-skips custom
; UninstPage entries when the uninstaller runs with /S).
; Nothing is chosen beforehand, and the button that goes on is disabled until
; one of the two is, so nobody can click past the question.

; The text on the stack with every & doubled: a button shows "&&" as one &,
; and a single one as an underline. An account name may hold one.
Function un.DoubleAmpersands
  Exch $0
  Push $1
  Push $2
  StrCpy $1 ""
  ${DoWhile} $0 != ""
    StrCpy $2 $0 1
    StrCpy $0 $0 "" 1
    ${If} $2 == "&"
      StrCpy $2 "&&"
    ${EndIf}
    StrCpy $1 "$1$2"
  ${Loop}
  StrCpy $0 $1
  Pop $2
  Pop $1
  Exch $0
FunctionEnd

Function un.RemoveDataPage
  !insertmacro MUI_HEADER_TEXT "What should happen to your projects and renders?" \
    "Choose one to go on. The program itself is removed either way."

  nsDialogs::Create 1018
  Pop $0
  ${If} $0 == error
    Abort
  ${EndIf}

  ; Name the account: only its data is removed (decision 3a).
  ReadEnvStr $1 USERNAME
  Push $1
  Call un.DoubleAmpersands
  Pop $1

  ; The two radio buttons one right after the other, with no label between:
  ; the arrow keys stop at a label, and REMOVE has no tab stop of its own.
  ; Each is two lines high, for a long account name.
  ${NSD_CreateFirstRadioButton} 0 2u 100% 18u "&Keep my settings, projects and renders"
  Pop $KeepDataRadio
  ${NSD_CreateAdditionalRadioButton} 0 50u 100% 18u "&Remove them for good (account $1)"
  Pop $RemoveDataRadio
  CreateFont $2 "$(^Font)" "$(^FontSize)" "700"
  SendMessage $KeepDataRadio ${WM_SETFONT} $2 0
  SendMessage $RemoveDataRadio ${WM_SETFONT} $2 0

  ${NSD_CreateLabel} 12u 20u 276u 18u "They stay on this computer for a later install."
  Pop $0
  ${NSD_CreateLabel} 12u 68u 276u 36u "This cannot be undone. Your own files inside Sethlans's folders go too; files beside those folders stay."
  Pop $0

  ; The focus is on the button that goes on. Move it before that button is
  ; disabled, or no control has it.
  ${NSD_SetFocus} $KeepDataRadio
  GetDlgItem $0 $HWNDPARENT 1
  EnableWindow $0 0
  ${NSD_OnClick} $KeepDataRadio un.RemoveDataChosen
  ${NSD_OnClick} $RemoveDataRadio un.RemoveDataChosen

  nsDialogs::Show
FunctionEnd

; A radio button also reports a click when it only gets the focus, so this
; looks at what is chosen.
Function un.RemoveDataChosen
  Pop $0
  ${NSD_GetState} $KeepDataRadio $0
  ${NSD_GetState} $RemoveDataRadio $1
  ${If} $0 == ${BST_CHECKED}
  ${OrIf} $1 == ${BST_CHECKED}
    GetDlgItem $0 $HWNDPARENT 1
    EnableWindow $0 1
  ${EndIf}
FunctionEnd

Function un.RemoveDataPageLeave
  ${NSD_GetState} $KeepDataRadio $0
  ${NSD_GetState} $RemoveDataRadio $1
  ${If} $1 == ${BST_CHECKED}
    StrCpy $REMOVE_DATA "1"
  ${ElseIf} $0 == ${BST_CHECKED}
    StrCpy $REMOVE_DATA "0"
  ${Else}
    Abort ; nothing chosen: stay on the page
  ${EndIf}
FunctionEnd

; Remove the Sethlans settings and data of the account running the
; uninstaller (FR-IN-5), through the installed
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
