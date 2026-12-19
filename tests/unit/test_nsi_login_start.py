# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Static checks of the Windows uninstaller's start-at-login handling (FR-AL-7):
``packaging/windows/sethlans.nsi`` and ``login_start.nsh``. Never runs the installer.
"""
import re

import pytest

from tests.unit._nsis_text import installer_text
from tests.unit._nsis_text import block as _block


@pytest.fixture(scope="module")
def nsi() -> str:
    return installer_text()


def test_un_on_init_parses_upgrade_like_remove_data(nsi: str) -> None:
    """FR-AL-7: un.onInit reads /UPGRADE= with GetOptions; only "1" counts."""
    init = _block(nsi, "Function un.onInit", "FunctionEnd")
    assert 'StrCpy $UPGRADE "0"' in init
    assert '${GetOptions} $0 "/UPGRADE=" $UPGRADE' in init
    assert re.search(r'\$\{If\} \$UPGRADE != "1"\s+StrCpy \$UPGRADE "0"', init)


def test_uninstall_skips_the_entry_removal_on_upgrade(nsi: str) -> None:
    """FR-AL-7: the Uninstall section removes the entries unless /UPGRADE=1, before the files go."""
    section = _block(nsi, 'Section "Uninstall"', "SectionEnd")
    assert re.search(r'\$\{If\} \$UPGRADE == "1"\s+DetailPrint [^\n]*\s+\$\{Else\}\s+Call un\.RemoveLoginStartEntries\s+'
                     r'\$\{EndIf\}', section)
    assert section.index("un.RemoveLoginStartEntries") < section.index('RMDir /r "$INSTDIR\\bin"')


def test_hkcu_and_every_loaded_hive_are_walked(nsi: str) -> None:
    """FR-AL-7: HKCU, then each HKU subkey from EnumRegKey; the Run value is read, checked, deleted."""
    walk = _block(nsi, "Function un.RemoveLoginStartEntries", "FunctionEnd")
    run_key = r"Software\Microsoft\Windows\CurrentVersion\Run"
    assert f'LOGIN_ENTRY_REMOVE_IN HKCU "{run_key}"' in walk
    assert re.search(r'EnumRegKey \$1 HKU "" \$2\s+StrCmp \$1 "" \w+\s+IntOp \$2 \$2 \+ 1\s+'
                     r'!insertmacro LOGIN_ENTRY_REMOVE_IN HKU "\$1\\' + re.escape(run_key) + '"', walk)
    macro = _block(nsi, "!macro LOGIN_ENTRY_REMOVE_IN", "!macroend")
    assert re.search(r'ReadRegStr \$0 \$\{ROOT\} "\$\{SUBKEY\}" "Sethlans"', macro)
    assert re.search(r'Call un\.LoginEntryIsOurs\s+Pop \$0\s+\$\{If\} \$0 == "1"\s+'
                     r'DeleteRegValue \$\{ROOT\} "\$\{SUBKEY\}" "Sethlans"', macro)


def test_only_a_program_under_the_install_folder_counts(nsi: str) -> None:
    """FR-AL-7: leading quote dropped, compared with "$INSTDIR\\" including the backslash (Sethlans2 never matches)."""
    check = _block(nsi, "Function un.LoginEntryIsOurs", "FunctionEnd")
    assert re.search(r"StrCpy \$1 \$0 1\s+\$\{If\} \$1 == '\"'\s+StrCpy \$0 \$0 \"\" 1", check)
    assert re.search(r'StrCpy \$1 "\$INSTDIR\\"\s+StrLen \$2 \$1\s+StrCpy \$0 \$0 \$2\s+\$\{If\} \$0 == \$1\s+'
                     r'StrCpy \$0 "1"', check)
    assert "S==" not in check, "the compare must ignore case"
