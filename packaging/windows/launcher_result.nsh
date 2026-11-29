; SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
;
; SPDX-License-Identifier: GPL-2.0-or-later

; Reads the result files the launcher writes for the installer and the
; uninstaller (FR-IN-1, FR-IN-5). Included by sethlans.nsi.
;
; The Windows launcher is windowed, so its printed output is never seen;
; it writes one JSON line to a new file instead:
;   --setup-result        {"ok", "mode", "errors"[, "skipped"]}
;   --remove-data-result  {"ok", "removed": [...], "left": [[path, why]], "errors"}
; Python's json.dumps writes it as ASCII (anything else as \uXXXX), so it
; is read here one byte at a time. Every string value is DetailPrinted
; with a label ("Error:", "Removed:", "Left: <path> (<why>)", "<key>:").
; A missing, empty or malformed file, or one with no "ok": true/false,
; counts as no result.
;
; Usage:
;   Push "<result file>"
;   Call ReadSethlansResult          ; un.ReadSethlansResult in the uninstaller
;   Pop $0                           ; "1" ok true, "0" ok false, "" no result
;
; Preserves all registers.

!define SR_MAX_BYTES 65536
!define SR_MAX_TEXT 900

; Append $2 to the current string $4 (at most ${SR_MAX_TEXT} characters).
!macro _SR_APPEND
  ${If} $R5 < ${SR_MAX_TEXT}
    StrCpy $4 "$4$2"
    IntOp $R5 $R5 + 1
  ${EndIf}
!macroend

; A bare value (true, false, null, a number) ends: record "ok".
!macro _SR_FLUSH_LITERAL
  ${If} $R2 != ""
    ${If} $5 = 0
    ${AndIf} $6 == "ok"
      ${If} $R2 == "true"
        StrCpy $8 "1"
      ${ElseIf} $R2 == "false"
        StrCpy $8 "0"
      ${EndIf}
    ${EndIf}
    StrCpy $R2 ""
  ${EndIf}
!macroend

; A string ends: a key, a top-level value, a list item or half of a pair.
!macro _SR_END_STRING
  ${If} $5 = 0
    ${If} $7 == "1"
      StrCpy $6 $4
      StrCpy $7 "0"
    ${Else}
      DetailPrint "  $6: $4"
    ${EndIf}
  ${ElseIf} $5 = 1
    ${If} $6 == "errors"
      DetailPrint "  Error: $4"
    ${ElseIf} $6 == "removed"
      DetailPrint "  Removed: $4"
    ${Else}
      DetailPrint "  $6: $4"
    ${EndIf}
  ${Else}
    ${If} $R3 = 0
      StrCpy $9 $4
    ${Else}
      DetailPrint "  Left: $9 ($4)"
    ${EndIf}
    IntOp $R3 $R3 + 1
  ${EndIf}
!macroend

!macro _SETHLANS_RESULT_FUNC UN
Function ${UN}ReadSethlansResult
  Exch $R9
  Push $0
  Push $1
  Push $2
  Push $3
  Push $4
  Push $5
  Push $6
  Push $7
  Push $8
  Push $9
  Push $R0
  Push $R1
  Push $R2
  Push $R3
  Push $R4
  Push $R5
  Push $R6
  ; $3 0 outside a string, 1 inside, 2 just after a backslash; $5 list depth;
  ; $6 the current top-level key; $7 "1" while a key is expected; $8 ok;
  ; $R0 object depth; $R1 bytes read; $R2 a bare value; $R3 pair items;
  ; $R4 "1" once the object closed, "x" malformed.
  StrCpy $3 0
  StrCpy $4 ""
  StrCpy $5 0
  StrCpy $6 ""
  StrCpy $7 "0"
  StrCpy $8 ""
  StrCpy $9 ""
  StrCpy $R0 0
  StrCpy $R1 0
  StrCpy $R2 ""
  StrCpy $R3 0
  StrCpy $R4 ""
  StrCpy $R5 0
  ClearErrors
  FileOpen $0 $R9 r
  ${IfNot} ${Errors}
    ${Do}
      ClearErrors
      FileReadByte $0 $1
      ${If} ${Errors}
        ${ExitDo}
      ${EndIf}
      IntOp $R1 $R1 + 1
      ${If} $R1 > ${SR_MAX_BYTES}
      ${OrIf} $1 = 0
        StrCpy $R4 "x"
        ${ExitDo}
      ${EndIf}
      StrCpy $R6 0
      ${If} $1 = 32
      ${OrIf} $1 = 9
      ${OrIf} $1 = 10
      ${OrIf} $1 = 13
        StrCpy $R6 1
      ${EndIf}
      ${If} $3 = 2
        ${If} $1 = 110
        ${OrIf} $1 = 114
        ${OrIf} $1 = 116
        ${OrIf} $1 = 98
        ${OrIf} $1 = 102
          StrCpy $2 " "
        ${ElseIf} $1 = 117
          ; \uXXXX is kept as written; its four hex digits follow as text.
          StrCpy $2 "\u"
        ${Else}
          IntFmt $2 "%c" $1
        ${EndIf}
        !insertmacro _SR_APPEND
        StrCpy $3 1
      ${ElseIf} $3 = 1
        ${If} $1 = 34
          StrCpy $3 0
          !insertmacro _SR_END_STRING
        ${ElseIf} $1 = 92
          StrCpy $3 2
        ${Else}
          IntFmt $2 "%c" $1
          !insertmacro _SR_APPEND
        ${EndIf}
      ${ElseIf} $R4 == "1"
        ; Only whitespace may follow the closing brace.
        ${If} $R6 = 0
          StrCpy $R4 "x"
          ${ExitDo}
        ${EndIf}
      ${ElseIf} $R6 = 1
        !insertmacro _SR_FLUSH_LITERAL
      ${ElseIf} $1 = 123
        IntOp $R0 $R0 + 1
        ${If} $R0 > 1
        ${OrIf} $5 > 0
          StrCpy $R4 "x"
          ${ExitDo}
        ${EndIf}
        StrCpy $7 "1"
      ${ElseIf} $R0 = 0
        ; Anything but whitespace before the opening brace.
        StrCpy $R4 "x"
        ${ExitDo}
      ${ElseIf} $1 = 34
        StrCpy $3 1
        StrCpy $4 ""
        StrCpy $R5 0
      ${ElseIf} $1 = 125
        !insertmacro _SR_FLUSH_LITERAL
        IntOp $R0 $R0 - 1
        ${If} $5 <> 0
          StrCpy $R4 "x"
          ${ExitDo}
        ${EndIf}
        StrCpy $R4 "1"
      ${ElseIf} $1 = 91
        IntOp $5 $5 + 1
        ${If} $5 > 2
          StrCpy $R4 "x"
          ${ExitDo}
        ${EndIf}
        StrCpy $R3 0
      ${ElseIf} $1 = 93
        !insertmacro _SR_FLUSH_LITERAL
        ${If} $5 = 2
        ${AndIf} $R3 = 1
          DetailPrint "  Left: $9"
        ${EndIf}
        IntOp $5 $5 - 1
        ${If} $5 < 0
          StrCpy $R4 "x"
          ${ExitDo}
        ${EndIf}
      ${ElseIf} $1 = 58
        ${If} $5 = 0
          StrCpy $7 "0"
        ${EndIf}
      ${ElseIf} $1 = 44
        !insertmacro _SR_FLUSH_LITERAL
        ${If} $5 = 0
          StrCpy $7 "1"
        ${EndIf}
      ${Else}
        IntFmt $2 "%c" $1
        StrCpy $R2 "$R2$2"
      ${EndIf}
    ${Loop}
    FileClose $0
  ${EndIf}
  ${If} $R4 == "1"
  ${AndIf} $8 != ""
    StrCpy $R9 $8
  ${Else}
    StrCpy $R9 ""
  ${EndIf}
  Pop $R6
  Pop $R5
  Pop $R4
  Pop $R3
  Pop $R2
  Pop $R1
  Pop $R0
  Pop $9
  Pop $8
  Pop $7
  Pop $6
  Pop $5
  Pop $4
  Pop $3
  Pop $2
  Pop $1
  Pop $0
  Exch $R9
FunctionEnd
!macroend

!insertmacro _SETHLANS_RESULT_FUNC ""
!insertmacro _SETHLANS_RESULT_FUNC "un."
