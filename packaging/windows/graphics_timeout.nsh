; SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
;
; SPDX-License-Identifier: GPL-2.0-or-later

; The optional longer graphics timeout (issue #729). Included by
; sethlans.nsi between its sections (this file holds a section, whose place
; there is its place on the components page), after installer_helpers.nsh.
;
; Windows resets a graphics card that does not answer for 2 seconds (Timeout
; Detection and Recovery), and a heavy Unreal frame can take longer. When
; asked, the installer raises TdrDelay (Windows default 2) and TdrDdiDelay
; (default 5) to 60 seconds. Windows reads them at start, so a restart is
; needed; the installer only offers it, on the finish page.
;
; Rules:
;  - The box is never ticked by itself, and shown only on a computer with an
;    AMD card. /GRAPHICS_TIMEOUT=1 ticks it, on any computer.
;  - A value of 60 or more is never touched, so ours is never taken for the
;    original on the next install.
;  - What a value was goes under ${GRAPHICS_TIMEOUT_MEMORY_KEY} first: the
;    number, or "${GRAPHICS_TIMEOUT_NOT_SET}". Uninstalling puts it back only
;    where the value is still our 60, then forgets it.
;  - An upgrade keeps the setting and the memory (/UPGRADE=1), whether or not
;    the box is ticked again.
;
; Everything here is in the 64-bit registry view; the rest of sethlans.nsi
; uses the 32-bit one, where its DeleteRegKey of Software\Sethlans cannot
; reach the memory. Each function goes back with SetRegView lastused, so none
; may call another that changes the view in between.

!include "Sections.nsh"

!define GRAPHICS_TIMEOUT_KEY "SYSTEM\CurrentControlSet\Control\GraphicsDrivers"
!define GRAPHICS_TIMEOUT_MEMORY_PARENT "Software\Sethlans"
!define GRAPHICS_TIMEOUT_MEMORY_KEY "Software\Sethlans\GraphicsTimeout"
!define GRAPHICS_TIMEOUT_NOT_SET "not set"
!define GRAPHICS_TIMEOUT_SECONDS "60"
; Windows's setup class of display adapters: one subkey (0000, 0001, ...) per
; installed adapter. AMD's PCI vendor number is 1002.
!define DISPLAY_ADAPTERS_KEY "SYSTEM\CurrentControlSet\Control\Class\{4d36e968-e325-11ce-bfc1-08002be10318}"
!define AMD_PCI_VENDOR "VEN_1002"

; The name and the description fit the components page: a tree 98 and a text
; box 78 x 84 dialog units (about 10 lines). The README has the rest.
!define GRAPHICS_TIMEOUT_NAME "Graphics timeout 60 s"
!define GRAPHICS_TIMEOUT_DESCRIPTION "Windows resets a graphics card after 2 seconds without an answer. Heavy Unreal frames on AMD can take longer and fail. This allows 60, for the whole PC, after a restart. A real hang can freeze the screen for a minute."

; Raise one value to 60 seconds unless it is there already. The original is
; remembered before the change; when that fails, nothing is changed.
; Clobbers $0 and $1.
!macro GRAPHICS_TIMEOUT_RAISE NAME
  StrCpy $1 ""
  ClearErrors
  ReadRegDWORD $0 HKLM "${GRAPHICS_TIMEOUT_KEY}" "${NAME}"
  ${If} ${Errors}
    ; Empty: no such value. Text: somebody's value of another type, left alone.
    ${If} $0 == ""
      StrCpy $1 "${GRAPHICS_TIMEOUT_NOT_SET}"
    ${EndIf}
  ${ElseIf} $0 U< ${GRAPHICS_TIMEOUT_SECONDS}
    StrCpy $1 $0
  ${EndIf}
  ${If} $1 == ""
    DetailPrint "Graphics timeout: ${NAME} is already set to $0 and was not changed."
  ${Else}
    ClearErrors
    WriteRegStr HKLM "${GRAPHICS_TIMEOUT_MEMORY_KEY}" "${NAME}" $1
    ${IfNot} ${Errors}
      WriteRegDWORD HKLM "${GRAPHICS_TIMEOUT_KEY}" "${NAME}" ${GRAPHICS_TIMEOUT_SECONDS}
      ${If} ${Errors}
        DeleteRegValue HKLM "${GRAPHICS_TIMEOUT_MEMORY_KEY}" "${NAME}"
        DetailPrint "Graphics timeout: ${NAME} could not be changed."
      ${Else}
        SetRebootFlag true
        DetailPrint "Graphics timeout: ${NAME} set to ${GRAPHICS_TIMEOUT_SECONDS} seconds (before: $1). Restart Windows for it to work."
      ${EndIf}
    ${Else}
      DetailPrint "Graphics timeout: ${NAME} was not changed, because its old value could not be saved."
    ${EndIf}
  ${EndIf}
!macroend

Section /o "${GRAPHICS_TIMEOUT_NAME}" SEC_GRAPHICS_TIMEOUT
  SetRegView 64
  !insertmacro GRAPHICS_TIMEOUT_RAISE "TdrDelay"
  !insertmacro GRAPHICS_TIMEOUT_RAISE "TdrDdiDelay"
  SetRegView lastused
SectionEnd

; Pop "1" when any installed display adapter is an AMD one, else "0".
; Every entry counts: a second card, an AMD graphics unit inside the
; processor beside another brand's card, and the leftover of a removed card.
; Those show an unticked box that is not needed, which does no harm; which
; card Unreal will use is not known here. A card still without AMD's driver
; is not seen (Windows's basic driver matches by class, not by vendor).
Function HasAmdGraphicsCard
  Push $0
  Push $1
  Push $2
  StrCpy $0 "0"
  StrCpy $1 0
  SetRegView 64
  ${Do}
    EnumRegKey $2 HKLM "${DISPLAY_ADAPTERS_KEY}" $1
    ${If} $2 == ""
      ${ExitDo}
    ${EndIf}
    IntOp $1 $1 + 1
    ; For example PCI\VEN_1002&DEV_744C&REV_C8; empty for the other subkeys.
    ReadRegStr $2 HKLM "${DISPLAY_ADAPTERS_KEY}\$2" "MatchingDeviceId"
    Push $2
    Push "${AMD_PCI_VENDOR}"
    Call StrContains
    Pop $0
  ${LoopUntil} $0 == "1"
  SetRegView lastused
  ClearErrors
  Pop $2
  Pop $1
  Exch $0
FunctionEnd

; For .onInit: tick the box for /GRAPHICS_TIMEOUT=1, else hide it on a
; computer with no AMD card (a hidden section stays unticked, so it does
; nothing). Here, after the section, because SEC_GRAPHICS_TIMEOUT is defined
; only from there on. Preserves all registers.
Function InitGraphicsTimeout
  Push $0
  Push $1
  ${GetParameters} $0
  ${GetOptions} $0 "/GRAPHICS_TIMEOUT=" $1
  ${If} $1 == "1"
    !insertmacro SelectSection ${SEC_GRAPHICS_TIMEOUT}
  ${Else}
    Call HasAmdGraphicsCard
    Pop $1
    ${If} $1 != "1"
      SectionSetText ${SEC_GRAPHICS_TIMEOUT} ""
    ${EndIf}
  ${EndIf}
  ClearErrors
  Pop $1
  Pop $0
FunctionEnd

; Put one value back when the installer changed it and it is still our 60;
; then forget it. Clobbers $0 and $1.
!macro GRAPHICS_TIMEOUT_RESTORE NAME
  ClearErrors
  ReadRegStr $1 HKLM "${GRAPHICS_TIMEOUT_MEMORY_KEY}" "${NAME}"
  ${IfNot} ${Errors}
    ReadRegDWORD $0 HKLM "${GRAPHICS_TIMEOUT_KEY}" "${NAME}"
    ${If} ${Errors}
    ${OrIf} $0 <> ${GRAPHICS_TIMEOUT_SECONDS}
      DetailPrint "Graphics timeout: ${NAME} was changed after Sethlans set it, so it was left alone."
    ${Else}
      ${If} $1 == "${GRAPHICS_TIMEOUT_NOT_SET}"
        DeleteRegValue HKLM "${GRAPHICS_TIMEOUT_KEY}" "${NAME}"
      ${Else}
        WriteRegDWORD HKLM "${GRAPHICS_TIMEOUT_KEY}" "${NAME}" $1
      ${EndIf}
      ${If} ${Errors}
        DetailPrint "Graphics timeout: ${NAME} could not be put back (before Sethlans: $1)."
      ${Else}
        DetailPrint "Graphics timeout: ${NAME} put back (before Sethlans: $1). Restart Windows for it to work."
      ${EndIf}
    ${EndIf}
    DeleteRegValue HKLM "${GRAPHICS_TIMEOUT_MEMORY_KEY}" "${NAME}"
  ${EndIf}
!macroend

; For the Uninstall section, not on an upgrade. Preserves all registers.
Function un.RestoreGraphicsTimeout
  Push $0
  Push $1
  SetRegView 64
  !insertmacro GRAPHICS_TIMEOUT_RESTORE "TdrDelay"
  !insertmacro GRAPHICS_TIMEOUT_RESTORE "TdrDdiDelay"
  DeleteRegKey /ifempty HKLM "${GRAPHICS_TIMEOUT_MEMORY_KEY}"
  DeleteRegKey /ifempty HKLM "${GRAPHICS_TIMEOUT_MEMORY_PARENT}"
  SetRegView lastused
  ClearErrors
  Pop $1
  Pop $0
FunctionEnd
