# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Static checks of the uninstaller's keep-or-remove page (issue #938):
``packaging/windows/remove_data.nsh``. Never runs the installer.
"""
import re

import pytest

from tests.unit._nsis_text import block, installer_text

KEEP, REMOVE = "$KeepDataRadio", "$RemoveDataRadio"


def _function(name: str) -> str:
    """The commands of one function, without its comments."""
    body = block(installer_text(), f"Function {name}", "FunctionEnd")
    return re.sub(r"^\s*;.*\n", "", body, flags=re.MULTILINE)


@pytest.fixture(scope="module")
def page() -> str:
    return _function("un.RemoveDataPage")


def test_the_page_asks_with_two_radio_buttons_and_chooses_neither(page: str) -> None:
    """#938: a question and two answers, REMOVE names the account; nothing is checked beforehand."""
    assert 'MUI_HEADER_TEXT "What should happen to your projects and renders?"' in page
    assert "CheckBox" not in page
    assert re.search(r'NSD_CreateAdditionalRadioButton\} [^"\n]* "&Remove [^"\n]*\$1', page)
    assert "ReadEnvStr $1 USERNAME" in page
    for check in ("NSD_Check", "NSD_SetState", "NSD_SetChecked", "BM_SETCHECK", "BM_CLICK"):
        assert check not in page


def test_no_control_lies_between_the_two_radio_buttons(page: str) -> None:
    """#938: a label between them stops the arrow keys, and REMOVE could not be reached from the keyboard."""
    created = re.findall(r"\$\{NSD_Create(\w+)\}", page)
    assert created[:2] == ["FirstRadioButton", "AdditionalRadioButton"]
    assert not any("Radio" in kind for kind in created[2:])


def test_the_button_that_goes_on_is_disabled_until_a_choice(page: str) -> None:
    """#938: disabled when the page opens, after the focus left it; enabled only by what is really chosen."""
    disable = re.search(r"GetDlgItem \$0 \$HWNDPARENT 1\s+EnableWindow \$0 0", page)
    assert disable
    assert page.index(f"${{NSD_SetFocus}} {KEEP}") < disable.start() < page.index("nsDialogs::Show")
    for radio in (KEEP, REMOVE):
        assert f"${{NSD_OnClick}} {radio} un.RemoveDataChosen" in page
    chosen = _function("un.RemoveDataChosen")
    assert chosen.split()[:2] == ["Pop", "$0"]  # the control's handle waits on the stack
    assert re.search(r"NSD_GetState\} \$KeepDataRadio \$0\s+\$\{NSD_GetState\} \$RemoveDataRadio \$1\s+"
                     r"\$\{If\} \$0 == \$\{BST_CHECKED\}\s+\$\{OrIf\} \$1 == \$\{BST_CHECKED\}\s+"
                     r"GetDlgItem \$0 \$HWNDPARENT 1\s+EnableWindow \$0 1\s+\$\{EndIf\}", chosen)


def test_leaving_the_page_takes_the_choice_or_stays(page: str) -> None:
    """#938: REMOVE_DATA is 1 only for REMOVE, 0 for KEEP, and without a choice the page stays."""
    leave = _function("un.RemoveDataPageLeave")
    assert re.search(r'NSD_GetState\} \$KeepDataRadio \$0\s+\$\{NSD_GetState\} \$RemoveDataRadio \$1\s+'
                     r'\$\{If\} \$1 == \$\{BST_CHECKED\}\s+StrCpy \$REMOVE_DATA "1"\s+'
                     r'\$\{ElseIf\} \$0 == \$\{BST_CHECKED\}\s+StrCpy \$REMOVE_DATA "0"\s+'
                     r'\$\{Else\}\s+Abort\b[^\n]*\s+\$\{EndIf\}', leave)
    assert "REMOVE_DATA" not in page + _function("un.RemoveDataChosen")  # Back and Cancel change nothing


def test_an_ampersand_in_the_account_name_is_doubled(page: str) -> None:
    """#938: a button text shows a single & as an underline, so the name would be wrong."""
    assert re.search(r"ReadEnvStr \$1 USERNAME\s+Push \$1\s+Call un\.DoubleAmpersands\s+Pop \$1", page)
    assert re.search(r'\$\{If\} \$2 == "&"\s+StrCpy \$2 "&&"', _function("un.DoubleAmpersands"))
