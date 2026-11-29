# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Static checks of the Windows installer's install-folder rule and upgrade path
(``packaging/windows/sethlans.nsi`` and ``install_dir.nsh``; owner decision
2026-11-29 a, issue #379). Split from ``test_nsi_setup_rebuild.py``, which
holds the rest of the setup-rebuild installer checks.
"""
import re

import pytest

from tests.unit._nsis_text import NSI_PATH, installer_text
from tests.unit._nsis_text import block as _block

INSTALL_DIR_REFUSED = ("Sethlans installs only under Program Files, where only administrators can change its "
                       "programs. Your data folder is chosen separately during setup and can be on any drive.")


@pytest.fixture(scope="module")
def nsi() -> str:
    return installer_text()


class TestInstallFolder:
    """Owner decision 2026-11-29 (a): Sethlans installs only under Program Files."""

    def test_only_a_plain_folder_under_program_files_is_accepted(self, nsi: str) -> None:
        """Install-folder rule: normalised, compared without case, the root itself and links refused."""
        assert f'!define INSTALL_DIR_REFUSED "{INSTALL_DIR_REFUSED}"' in nsi
        check = _block(nsi, "Function InstallDirProblem", "FunctionEnd")
        for folder, out in (("$INSTDIR", "r1"), ("$PROGRAMFILES64", "r2")):
            call = f"System::Call 'kernel32::GetFullPathName(t \"{folder}\", i ${{NSIS_MAX_STRLEN}}, t .{out}, p 0) i .r3'"
            # A failed call, or a path too long for the buffer, leaves no folder, so it is refused.
            assert re.search(re.escape(call) + r'\s+\$\{If\} \$3 = 0\s+\$\{OrIf\} \$3 >= \$\{NSIS_MAX_STRLEN\}\s+'
                             r'StrCpy \$' + out[1] + ' ""', check)
        # "<Program Files>\" plus a non-empty rest; NSIS string compares ignore case.
        assert re.search(r'StrCpy \$2 "\$2\\"\s+StrLen \$3 \$2\s+StrCpy \$4 \$1 \$3\s+StrCpy \$3 \$1 "" \$3\s+'
                         r'\$\{If\} \$4 != \$2\s+\$\{OrIf\} \$3 == ""\s+StrCpy \$0 "' + re.escape(INSTALL_DIR_REFUSED),
                         check)
        assert re.search(r"GetFileAttributes\(t \"\$1\"\) i \.r3'\s+\$\{If\} \$3 <> -1\s+IntOp \$3 \$3 & 0x400", check)

    def test_refused_on_the_page_in_on_init_and_before_core_touches_anything(self, nsi: str) -> None:
        """Install-folder rule: the page will not go on; /D= or an old install elsewhere is refused with exit 2."""
        page = _block(nsi, "Function .onVerifyInstDir", "FunctionEnd")
        assert re.search(r'Call InstallDirProblem\s+Pop \$0\s+\$\{If\} \$0 != ""\s+Pop \$0\s+Abort', page)
        refuse = _block(nsi, "!macro REFUSE_INSTALL_DIR", "!macroend")
        assert re.search(r'Call InstallDirProblem\s+Pop \$0\s+\$\{If\} \$0 != ""', refuse)
        assert refuse.index("SetErrorLevel 2") < refuse.index("Abort")
        on_init = _block(nsi, "Function .onInit", "FunctionEnd")
        # Every install, interactive too, so an old install outside Program Files is not uninstalled first.
        assert on_init.index("Call InstallDirProblem") < on_init.index("ReadRegStr $R0")
        assert not re.search(r"\$\{If\} \$\{Silent\}\s+Call InstallDirProblem", on_init)
        core = _block(nsi, 'Section "Sethlans Core"', "SectionEnd")
        assert core.index("Call InstallDirProblem") < min(core.index("SetOutPath"), core.index("File /r"))
        assert "SetErrorLevel 2" in core[:core.index("SetOutPath")]


class TestUpgrade:

    def test_previous_uninstaller_path_is_quoted_once(self, nsi: str) -> None:
        """Issue #379: UninstallString is stored quoted, so reusing it inside quotes made ""...uninstall.exe""."""
        assert "WriteRegStr HKLM \"${PRODUCT_UNINST_KEY}\" \"UninstallString\" '\"$INSTDIR\\uninstall.exe\"'" \
            in NSI_PATH.read_text(encoding="utf-8")
        on_init = _block(nsi, "Function .onInit", "FunctionEnd")
        call = "ExecWait '\"$R0\" /S _?=$INSTDIR'"
        assert on_init.count("ExecWait") == 1 and call in on_init
        unquote = re.search(r'StrCpy \$R1 \$R0 1\s+\$\{If\} \$R1 == \'"\'\s+StrCpy \$R0 \$R0 "" 1\s+'
                            r'StrCpy \$R1 \$R0 "" -1\s+\$\{If\} \$R1 == \'"\'\s+StrCpy \$R0 \$R0 -1\s+'
                            r'\$\{EndIf\}\s+\$\{EndIf\}\s+' + re.escape(call), on_init)
        assert unquote, "the stored quotes must be dropped right before the ExecWait"
        # The empty-key check still skips the whole upgrade.
        assert on_init.index('StrCmp $R0 "" upgrade_done') < unquote.start()
