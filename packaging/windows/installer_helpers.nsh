; SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
;
; SPDX-License-Identifier: GPL-2.0-or-later

; Small installer-side helpers. Included by sethlans.nsi.

!define RUN_FOR_OUTPUT_TIMEOUT_MS "60000"
!define RUN_FOR_OUTPUT_MARK "<sethlans-stack-mark>"

; Push "<text>" "<part>"; Call StrContains; Pop "1" when <part> is in <text>.
; Case-insensitive, like every NSIS string compare. Preserves all registers.
Function StrContains
  Exch $R1
  Exch
  Exch $R0
  Push $R2
  Push $R3
  Push $R4
  Push $R5
  StrLen $R2 $R1
  StrLen $R3 $R0
  IntOp $R3 $R3 - $R2
  StrCpy $R4 "0"
  ${DoWhile} $R3 >= 0
    StrCpy $R5 $R0 $R2 $R3
    ${If} $R5 == $R1
      StrCpy $R4 "1"
      ${ExitDo}
    ${EndIf}
    IntOp $R3 $R3 - 1
  ${Loop}
  StrCpy $R0 $R4
  Pop $R5
  Pop $R4
  Pop $R3
  Pop $R2
  ; The stack holds the old $R1, then the old $R0 on top.
  Exch $R0
  Exch
  Pop $R1
FunctionEnd

; Push "<command line>"; Call RunForOutput; Pop <exit code>; Pop <output>.
; The exit code is "error" when the program could not start and "timeout"
; when it ran too long; treat anything but "0" as a failure. A mark pushed
; first keeps the stack balanced whether or not nsExec pushed any output.
; Preserves all registers.
Function RunForOutput
  Exch $R0
  Push $R1
  Push $R2
  Push "${RUN_FOR_OUTPUT_MARK}"
  nsExec::ExecToStack /TIMEOUT=${RUN_FOR_OUTPUT_TIMEOUT_MS} $R0
  Pop $R0
  Pop $R1
  ${If} $R1 == "${RUN_FOR_OUTPUT_MARK}"
    StrCpy $R1 ""
  ${Else}
    Pop $R2
  ${EndIf}
  Pop $R2
  ; The stack holds the old $R0, then the old $R1 on top.
  Exch $R1
  Exch
  Exch $R0
FunctionEnd
