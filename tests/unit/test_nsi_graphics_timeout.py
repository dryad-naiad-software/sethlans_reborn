# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Static checks of the Windows installer's optional longer graphics timeout (issue #729):
``packaging/windows/graphics_timeout.nsh`` and its places in ``sethlans.nsi``. Never runs the
installer; the real round trip is in ``tools/ci/install_check_win_*.ps1``.
"""
import re

import pytest

from tests.unit._nsis_text import NSI_PATH, WINDOWS_DIR, installer_text
from tests.unit._nsis_text import block as _block

GRAPHICS = r"SYSTEM\CurrentControlSet\Control\GraphicsDrivers"
MEMORY = r"Software\Sethlans\GraphicsTimeout"
SECTION = 'Section /o "Graphics timeout 60 s"'
CI_DIR = WINDOWS_DIR.parents[1] / "tools" / "ci"


@pytest.fixture(scope="module")
def nsi() -> str:
    return installer_text()


@pytest.fixture(scope="module")
def raise_macro(nsi: str) -> str:
    return _block(nsi, "!macro GRAPHICS_TIMEOUT_RAISE", "!macroend")


@pytest.fixture(scope="module")
def restore_macro(nsi: str) -> str:
    return _block(nsi, "!macro GRAPHICS_TIMEOUT_RESTORE", "!macroend")


class TestTheBox:

    def test_off_by_itself_and_only_the_section_changes_the_setting(self, nsi: str) -> None:
        """#729: an unticked (/o) section on the components page raises both values, and nothing else does."""
        section = _block(nsi, SECTION, "SectionEnd")
        raised = re.findall(r'!insertmacro GRAPHICS_TIMEOUT_RAISE "(\w+)"', nsi)
        assert raised == re.findall(r'!insertmacro GRAPHICS_TIMEOUT_RAISE "(\w+)"', section) == ["TdrDelay", "TdrDdiDelay"]
        raw = NSI_PATH.read_text(encoding="utf-8")
        assert raw.index("SEC_DESKTOP") < raw.index('!include "graphics_timeout.nsh"') < raw.index('"-Unattended setup"')

    def test_ticked_by_the_switch_else_hidden_without_an_amd_card(self, nsi: str) -> None:
        """#729: /GRAPHICS_TIMEOUT=1 ticks it on any computer; without it the box shows only with an AMD card."""
        assert re.search(r"upgrade_done:\s+(?:;[^\n]*\s+)*Call InitGraphicsTimeout\s*$",
                         _block(nsi, "Function .onInit", "FunctionEnd"))
        init = _block(nsi, "Function InitGraphicsTimeout", "FunctionEnd")
        assert re.search(r'\$\{GetOptions\} \$0 "/GRAPHICS_TIMEOUT=" \$1\s+\$\{If\} \$1 == "1"\s+'
                         r'!insertmacro SelectSection \$\{SEC_GRAPHICS_TIMEOUT\}\s+\$\{Else\}\s+'
                         r'Call HasAmdGraphicsCard\s+Pop \$1\s+\$\{If\} \$1 != "1"\s+'
                         r'SectionSetText \$\{SEC_GRAPHICS_TIMEOUT\} ""\s+\$\{EndIf\}\s+\$\{EndIf\}', init)

    def test_amd_card_found_in_any_display_adapter_entry(self, nsi: str) -> None:
        """#729: every subkey of the display adapter class is looked at, for PCI vendor 1002, in the 64-bit view."""
        find = _block(nsi, "Function HasAmdGraphicsCard", "FunctionEnd")
        adapters = re.escape(r"SYSTEM\CurrentControlSet\Control\Class\{4d36e968-e325-11ce-bfc1-08002be10318}")
        assert re.search(r'SetRegView 64\s+\$\{Do\}\s+EnumRegKey \$2 HKLM "' + adapters + r'" \$1\s+'
                         r'\$\{If\} \$2 == ""\s+\$\{ExitDo\}\s+\$\{EndIf\}\s+IntOp \$1 \$1 \+ 1', find)
        assert re.search(r'ReadRegStr \$2 HKLM "' + adapters + r'\\\$2" "MatchingDeviceId"\s+Push \$2\s+'
                         r'Push "VEN_1002"\s+Call StrContains\s+Pop \$0\s+\$\{LoopUntil\} \$0 == "1"\s+'
                         r'SetRegView lastused', find)

    def test_the_description_says_what_it_is_and_fits_its_box(self, nsi: str) -> None:
        """#729: plain words for the reset, the whole computer, the restart and the freeze; about 10 lines fit."""
        text = re.search(r'MUI_DESCRIPTION_TEXT \$\{SEC_GRAPHICS_TIMEOUT\} "([^"]*)"', nsi).group(1)
        for fact in ("resets a graphics card after 2 seconds", "whole PC", "restart", "freeze the screen"):
            assert fact in text
        assert len(text) <= 220


class TestRaise:

    def test_never_lowers_and_never_remembers_a_60(self, raise_macro: str) -> None:
        """#729: only a missing value or a number below 60 (unsigned) is changed; so our own 60 is never "original".

        ReadRegDWORD gives "" for a QWORD or binary value too, so "missing" is only what RegGetValue calls not found (2).
        """
        ask = (f"System::Call 'advapi32::RegGetValue(p 0x80000002, t \"{GRAPHICS}\", t \"${{NAME}}\", i 0xFFFF, "
               "p 0, p 0, p 0) i .r0'")
        assert re.search(r'StrCpy \$1 ""\s+ClearErrors\s+ReadRegDWORD \$0 HKLM "' + re.escape(GRAPHICS) + r'" "\$\{NAME\}"\s+'
                         r'\$\{If\} \$\{Errors\}\s+(?:;[^\n]*\s+)*\$\{If\} \$0 == ""\s+' + re.escape(ask)
                         + r'\s+\$\{If\} \$0 == "2"\s+StrCpy \$1 "not set"\s+\$\{EndIf\}\s+StrCpy \$0 "[^"]+"\s+\$\{EndIf\}\s+'
                         r'\$\{ElseIf\} \$0 U< 60\s+StrCpy \$1 \$0\s+\$\{EndIf\}\s+'
                         r'\$\{If\} \$1 == ""\s+DetailPrint [^\n]*\s+\$\{Else\}', raise_macro)

    def test_original_is_saved_before_the_change_and_a_restart_only_offered(self, nsi: str, raise_macro: str) -> None:
        """#729: no change without its memory; the reboot flag is set only after a change, and nothing restarts."""
        assert re.search(r'WriteRegStr HKLM "' + re.escape(MEMORY) + r'" "\$\{NAME\}" \$1\s+\$\{IfNot\} \$\{Errors\}\s+'
                         r'WriteRegDWORD HKLM "' + re.escape(GRAPHICS) + r'" "\$\{NAME\}" 60\s+'
                         r'\$\{If\} \$\{Errors\}\s+DeleteRegValue HKLM "' + re.escape(MEMORY) + r'" "\$\{NAME\}"\s+'
                         r'DetailPrint [^\n]*\s+\$\{Else\}\s+SetRebootFlag true', raise_macro)
        assert nsi.count("SetRebootFlag") == 1
        assert not re.search(r"^\s*(Reboot|Quit)\b", nsi, re.MULTILINE)
        assert "SetErrorLevel" not in raise_macro and "Abort" not in raise_macro

    def test_finish_page_preselects_restart_later(self) -> None:
        """#729: clicking Finish must not restart the computer; the MUI default would be "now"."""
        raw = NSI_PATH.read_text(encoding="utf-8")
        page = raw.index("!insertmacro MUI_PAGE_FINISH")
        assert 0 < raw.index("!define MUI_FINISHPAGE_REBOOTLATER_DEFAULT") < page
        assert 0 < raw.index("!define MUI_FINISHPAGE_TEXT_REBOOT ") < page


class TestUninstall:

    def test_restored_on_uninstall_but_kept_on_upgrade(self, nsi: str) -> None:
        """#729: the previous uninstaller, run by an upgrade, leaves the setting and its memory alone."""
        section = _block(nsi, 'Section "Uninstall"', "SectionEnd")
        assert re.search(r'\$\{If\} \$UPGRADE == "1"\s+DetailPrint [^\n]*\s+\$\{Else\}\s+Call un\.RestoreGraphicsTimeout\s+'
                         r'\$\{EndIf\}', section)

    def test_only_our_own_60_is_put_back_then_forgotten(self, nsi: str, restore_macro: str) -> None:
        """#729: a value changed since stays; ours goes back to the number, or is deleted when there was none.

        The memory goes in both cases, but not when putting the value back failed.
        """
        value = r'HKLM "' + re.escape(GRAPHICS) + r'" "\$\{NAME\}"'
        memory = r'HKLM "' + re.escape(MEMORY) + r'" "\$\{NAME\}"'
        assert re.search(r'ClearErrors\s+ReadRegStr \$1 ' + memory + r'\s+\$\{IfNot\} \$\{Errors\}\s+ReadRegDWORD \$0 ' + value
                         + r'\s+\$\{If\} \$\{Errors\}\s+\$\{OrIf\} \$0 <> 60\s+DetailPrint [^\n]*\s+'
                         r'DeleteRegValue ' + memory + r'\s+\$\{Else\}\s+'
                         r'\$\{If\} \$1 == "not set"\s+DeleteRegValue ' + value + r'\s+\$\{Else\}\s+WriteRegDWORD ' + value
                         + r' \$1\s+\$\{EndIf\}', restore_macro)
        assert re.search(r'\$1\s+\$\{EndIf\}\s+\$\{If\} \$\{Errors\}\s+DetailPrint [^\n]*\s+\$\{Else\}\s+DetailPrint [^\n]*\s+'
                         r'DeleteRegValue ' + memory + r'\s+\$\{EndIf\}\s+\$\{EndIf\}\s+\$\{EndIf\}\s*$', restore_macro)
        assert restore_macro.count(f'DeleteRegValue HKLM "{MEMORY}"') == 2
        restore = _block(nsi, "Function un.RestoreGraphicsTimeout", "FunctionEnd")
        assert re.findall(r'GRAPHICS_TIMEOUT_RESTORE "(\w+)"', restore) == ["TdrDelay", "TdrDdiDelay"]
        assert re.findall(r'DeleteRegKey (.*)', restore) == [f'/ifempty HKLM "{MEMORY}"', '/ifempty HKLM "Software\\Sethlans"']

    def test_every_change_of_the_registry_view_is_undone(self) -> None:
        """#729: the rest of the installer needs the 32-bit view (its uninstall key), so each 64 has its lastused."""
        text = (WINDOWS_DIR / "graphics_timeout.nsh").read_text(encoding="utf-8")
        views = re.findall(r"^\s*SetRegView (\w+)", text, re.MULTILINE)
        assert views == ["64", "lastused"] * 3


@pytest.mark.parametrize("script, checks", [
    ("install_check_win_install.ps1", ("Set-GraphicsTimeoutPreset\n", "'install without /GRAPHICS_TIMEOUT'",
                                       "/S /GRAPHICS_TIMEOUT=1 /SETUP_FILE=", "'QWord:30' 'String:05'",
                                       "Test-InstallAgain\n")),
    ("install_check_win_uninstall.ps1", ("Test-GraphicsTimeoutRestored\n",)),
])
def test_the_real_install_checks_the_round_trip(script: str, checks: tuple) -> None:
    """#729: the CI install job runs it for real: preset, no switch, switch, switch again, uninstall."""
    text = (CI_DIR / script).read_text(encoding="utf-8")
    for check in checks:
        assert check in text, f"{script} does not have {check!r}"
