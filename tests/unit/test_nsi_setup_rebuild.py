# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Static checks of the Windows installer scripts after the setup rebuild
(``packaging/windows/sethlans.nsi`` and its includes; FR-IN-1, FR-IN-2, FR-IN-5, AC-18,
the 8d reviews' process and planting findings, and the owner's install-folder rule).

makensis is not available on every development machine, so the script
compiles only in CI (``build-installers.yml``); these tests read its text.
No-argument macros and the scripts' own ``!define`` values are expanded
first, so a check sees the commands the installer really runs.
"""
import re
from pathlib import Path

import pytest

from tests.unit._nsis_text import block as _block
from tests.unit._nsis_text import expand_defines, expand_macros

WINDOWS_DIR = Path(__file__).resolve().parents[2] / "packaging" / "windows"
NSI_PATH = WINDOWS_DIR / "sethlans.nsi"
RESULT_NSH_PATH = WINDOWS_DIR / "launcher_result.nsh"
INCLUDES = ("installer_helpers.nsh", "unattended_setup.nsh", "install_dir.nsh", "remove_data.nsh")

LAUNCHER = r"$INSTDIR\bin\launcher\run_launcher.exe"
MANAGER_CADDY = r"$INSTDIR\bin\launcher\_internal\caddy.exe"
WORKER = r"$INSTDIR\bin\worker\run_worker.exe"
WORKER_CADDY = r"$INSTDIR\bin\worker\_internal\caddy.exe"
NETSH = r'"$SYSDIR\netsh.exe"'
TASKKILL = r'"$SYSDIR\taskkill.exe"'
# The wizard's old rule is checked in test_installers_no_wizard_bundle.py.
OLD_RULE_NAMES = (
    "Sethlans Manager (TCP 8080)",
    "Sethlans Worker (TCP 8081)",
    "Sethlans Broadcast (UDP 8082)",
)
INSTALL_DIR_REFUSED = ("Sethlans installs only under Program Files, where only administrators can change its "
                       "programs. Your data folder is chosen separately during setup and can be on any drive.")
_EXEC_LINE = re.compile(r"^\s*(?:nsExec::Exec(?:ToLog|ToStack)?|ExecWait|ExecShell|Exec)\b(?:\s+/[A-Z]+=\S+)?\s+(.+)$",
                        re.MULTILINE)


@pytest.fixture(scope="module")
def raw() -> str:
    return NSI_PATH.read_text(encoding="utf-8")


@pytest.fixture(scope="module")
def sources(raw: str) -> str:
    """sethlans.nsi, then the includes that hold its helpers, setup, install-folder and data-removal code."""
    texts = [raw]
    for name in INCLUDES:
        assert f'!include "{name}"' in raw, f"sethlans.nsi does not include {name}"
        texts.append((WINDOWS_DIR / name).read_text(encoding="utf-8"))
    return "\n".join(texts)


@pytest.fixture(scope="module")
def nsi(sources: str) -> str:
    return expand_defines(expand_macros(sources))


def _code(text: str) -> str:
    return "\n".join(line for line in text.splitlines() if line.strip() and not line.lstrip().startswith(";"))


def _adds(text: str) -> list:
    return re.findall(r"advfirewall firewall add rule [^']*", _code(text))


def _executable(command: str) -> str:
    """The program a command line starts: the first quoted path or word."""
    command = command.strip()
    if command.startswith("'"):
        command = command[1:command.index("'", 1)]
    return command[1:command.index('"', 1)] if command.startswith('"') else command.split()[0]


class TestUnicodeAndRemovedSwitches:

    def test_unicode_true_is_the_first_instruction(self, raw: str) -> None:
        """FR-IN-1: a Unicode installer, so paths with non-ASCII names work."""
        assert _code(raw).splitlines()[0].strip() == "Unicode true"

    def test_old_switches_and_first_run_steps_are_gone(self, sources: str) -> None:
        """FR-IN-1: the old switches, the topology/sentinel/enroll steps and the elevated "Run" box are removed."""
        for gone in ("topology", ".setup_complete", "--enroll-and-exit", "MUI_FINISHPAGE_RUN",
                     "/SKIP_WIZARD", "/TOPOLOGY", "/MANAGER_HOST", "/AUTOSTART"):
            assert gone.lower() not in sources.lower(), f"the Windows installer still mentions {gone}"


class TestUnattendedSetup:

    def test_setup_file_parsed_and_system_refused_before_anything_is_touched(self, nsi: str) -> None:
        """FR-IN-1 (OQ-1): /SETUP_FILE= is read, and SYSTEM is refused before the upgrade or any copy."""
        on_init = _block(nsi, "Function .onInit", "FunctionEnd")
        assert '${GetOptions} $0 "/SETUP_FILE=" $SETUP_FILE' in on_init
        check = on_init.index("Call IsSystemAccount")
        assert on_init.index('${If} $SETUP_FILE != ""') < check < on_init.index("ReadRegStr $R0")
        assert re.search(r'Call IsSystemAccount\s+Pop \$1\s+\$\{If\} \$1 == "1"\s+!insertmacro REFUSE_SETUP',
                         on_init[check:])
        refuse = _block(nsi, "!macro REFUSE_SETUP", "!macroend")
        assert "SetErrorLevel 2" in refuse and refuse.index("SetErrorLevel 2") < refuse.index("Abort")

    def test_an_account_that_cannot_be_checked_is_refused(self, nsi: str) -> None:
        """FR-IN-1 (security W2): a failed or unreadable whoami fails closed instead of passing as "not SYSTEM"."""
        on_init = _block(nsi, "Function .onInit", "FunctionEnd")
        assert re.search(r'\$\{ElseIf\} \$1 == ""\s+!insertmacro REFUSE_SETUP '
                         r'"The account running the installer could not be checked\.', on_init)
        system = _block(nsi, "Function IsSystemAccount", "FunctionEnd")
        assert re.search(r"Push '\"\$SYSDIR\\whoami\.exe\" /user /fo csv /nh'\s+Call RunForOutput", system)
        # "0" (another account) only for exit 0 with a SID in the output; anything else is "".
        assert re.search(r'\$\{If\} \$0 != "0"\s+StrCpy \$0 ""', system)
        assert "Push ',\"S-1-'" in system and "Push '\"S-1-5-18\"'" in system
        run = _block(nsi, "Function RunForOutput", "FunctionEnd")
        # A mark under nsExec's results keeps the stack balanced whether or not it pushed output.
        assert re.search(r'Push "<sethlans-stack-mark>"\s+nsExec::ExecToStack /TIMEOUT=\d+ \$R0', run)
        assert re.search(r'\$\{If\} \$R1 == "<sethlans-stack-mark>"\s+StrCpy \$R1 ""\s+\$\{Else\}\s+Pop \$R2', run)

    def test_setup_file_must_name_an_existing_file(self, nsi: str) -> None:
        """FR-IN-1 (gatekeeper W3): a quote, a relative path, a folder or a trailing backslash is refused."""
        on_init = _block(nsi, "Function .onInit", "FunctionEnd")
        assert re.search(r'StrCpy \$2 \$SETUP_FILE "" -1\s+\$\{If\} \$2 == "\\"\s+'
                         r'\$\{OrIf\} \$\{FileExists\} "\$SETUP_FILE\\\*\.\*"\s+'
                         r'!insertmacro REFUSE_SETUP "/SETUP_FILE= needs the path of the answers file, not a folder\.',
                         on_init)
        for message in ("must not contain a double quote", "needs the absolute path", "was not found"):
            assert message in on_init
        assert on_init.index("not a folder") < on_init.index("ReadRegStr $R0")

    def test_launcher_runs_with_the_three_flags_and_a_fresh_result_path(self, nsi: str) -> None:
        """FR-IN-1 (OQ-1): ExecWait as the installing account, with a result file that does not exist yet."""
        body = _block(nsi, "Function RunUnattendedSetup", "FunctionEnd")
        command = (f"ExecWait '\"{LAUNCHER}\" --setup-file \"$SETUP_FILE\" --setup-only "
                   "--setup-result \"$0\"' $1")
        assert command in body
        fresh = body.index('StrCpy $0 "$PLUGINSDIR\\setup-result.json"')
        assert body.index("InitPluginsDir") < fresh < body.index(command)
        assert "nsExec::" not in body and "Exec " not in body.replace("ExecWait ", "")

    def test_success_needs_exit_zero_and_ok_true(self, nsi: str) -> None:
        """FR-IN-1: an empty or invalid result file, or ok false, is a failure even after exit 0 (8c)."""
        body = _block(nsi, "Function RunUnattendedSetup", "FunctionEnd")
        assert re.search(r'Push \$0\s+Call ReadSethlansResult\s+Pop \$2', body)
        assert re.search(r'\$\{If\} \$1 == "0"\s+\$\{AndIf\} \$2 == "1"\s+StrCpy \$0 "0"\s+'
                         r'\$\{ElseIf\} \$2 == ""\s+DetailPrint [^\n]+\s+StrCpy \$0 "2"', body)
        assert '!include "launcher_result.nsh"' in nsi
        nsh = RESULT_NSH_PATH.read_text(encoding="utf-8")
        for half in ('""', '"un."'):
            assert f"!insertmacro _SETHLANS_RESULT_FUNC {half}" in nsh

    def test_failed_setup_fails_the_install_after_the_files_are_in(self, nsi: str) -> None:
        """FR-IN-1: the exit code and the reasons reach the caller; the program stays installed."""
        setup = _block(nsi, 'Section "-Unattended setup"', "SectionEnd")
        failure = setup[setup.index("${Else}"):]
        assert "unattended-setup.log" in failure
        assert failure.index("SetErrorLevel $0") < failure.index("Abort")
        assert nsi.index('Section "-Unattended setup"') > nsi.index('Section /o "Desktop Shortcut"')
        assert nsi.index('Section "-Unattended setup"') < nsi.index('Section "Uninstall"')


class TestInstallFolder:
    """Owner decision 2026-11-29 (a): Sethlans installs only under Program Files."""

    def test_only_a_plain_folder_under_program_files_is_accepted(self, nsi: str) -> None:
        """Install-folder rule: normalised, compared without case, the root itself and links refused."""
        assert f'!define INSTALL_DIR_REFUSED "{INSTALL_DIR_REFUSED}"' in nsi
        check = _block(nsi, "Function InstallDirProblem", "FunctionEnd")
        for folder, out in (("$INSTDIR", "r1"), ("$PROGRAMFILES64", "r2")):
            assert f"System::Call 'kernel32::GetFullPathName(t \"{folder}\", i ${{NSIS_MAX_STRLEN}}, t .{out}, p 0)" \
                in check
        # "<Program Files>\" plus a non-empty rest; NSIS string compares ignore case.
        assert re.search(r'StrCpy \$2 "\$2\\"\s+StrLen \$3 \$2\s+StrCpy \$4 \$1 \$3\s+StrCpy \$3 \$1 "" \$3\s+'
                         r'\$\{If\} \$4 != \$2\s+\$\{OrIf\} \$3 == ""\s+StrCpy \$0 "' + re.escape(INSTALL_DIR_REFUSED),
                         check)
        assert re.search(r"GetFileAttributes\(t \"\$1\"\) i \.r3'\s+\$\{If\} \$3 <> -1\s+IntOp \$3 \$3 & 0x400", check)

    def test_refused_on_the_page_in_silent_mode_and_before_core_touches_anything(self, nsi: str) -> None:
        """Install-folder rule: the page will not go on, and /D= in a silent install is refused with exit 2."""
        page = _block(nsi, "Function .onVerifyInstDir", "FunctionEnd")
        assert re.search(r'Call InstallDirProblem\s+Pop \$0\s+\$\{If\} \$0 != ""\s+Pop \$0\s+Abort', page)
        refuse = _block(nsi, "!macro REFUSE_INSTALL_DIR", "!macroend")
        assert re.search(r'Call InstallDirProblem\s+Pop \$0\s+\$\{If\} \$0 != ""', refuse)
        assert refuse.index("SetErrorLevel 2") < refuse.index("Abort")
        on_init = _block(nsi, "Function .onInit", "FunctionEnd")
        silent = re.search(r"\$\{If\} \$\{Silent\}\s+Call InstallDirProblem", on_init)
        assert silent and silent.start() < on_init.index("ReadRegStr $R0")
        core = _block(nsi, 'Section "Sethlans Core"', "SectionEnd")
        assert core.index("Call InstallDirProblem") < min(core.index("SetOutPath"), core.index("File /r"))
        assert "SetErrorLevel 2" in core[:core.index("SetOutPath")]


class TestStopProcesses:

    @pytest.mark.parametrize("start,end", [("Function .onInit", "FunctionEnd"), ('Section "Uninstall"', "SectionEnd")])
    def test_launcher_and_worker_are_stopped_with_their_children(self, nsi: str, start: str, end: str) -> None:
        """Security W3: /T ends the Caddy children too; caddy.exe itself is never stopped by name."""
        body = _block(nsi, start, end)
        for exe in ("run_launcher.exe", "run_worker.exe"):
            assert f"{TASKKILL} /F /T /IM {exe}'" in body
        assert not re.search(r"taskkill[^']*caddy", nsi, re.IGNORECASE)


class TestNoPlanting:

    def test_every_program_is_started_by_its_full_path(self) -> None:
        """Gatekeeper planting fix: a bare name is searched for in the installer's own folder (Downloads) first."""
        text = expand_defines("\n".join(path.read_text(encoding="utf-8")
                                        for path in sorted(WINDOWS_DIR.glob("*.ns[ih]"))))
        code = _code(text)
        programs = [_executable(command) for command in _EXEC_LINE.findall(code)]
        programs += [_executable(pushed) for pushed in re.findall(r"Push\s+('[^']*')\s+Call RunForOutput", code)]
        assert len(programs) > 20, programs
        for program in programs:
            assert program.startswith(("$SYSDIR\\", "$INSTDIR\\")) or program == "$R0", program
        # $R0: RunForOutput's command (checked above through its callers) and the previous
        # install's uninstaller from HKLM UninstallString, which only administrators can set.
        assert programs.count("$R0") == 2
        assert 'ReadRegStr $R0 HKLM "${PRODUCT_UNINST_KEY}" "UninstallString"' in NSI_PATH.read_text(encoding="utf-8")


class TestFirewall:

    def test_exactly_three_program_rules_on_private_and_domain(self, nsi: str) -> None:
        """FR-IN-2 (O6, IN-1): manager Caddy (any port), UDP 8082 on run_worker, worker Caddy."""
        adds = _adds(nsi)
        assert len(adds) == 3, adds
        by_program = {re.search(r'program="([^"]+)"', add).group(1): add for add in adds}
        assert set(by_program) == {MANAGER_CADDY, WORKER, WORKER_CADDY}
        for add in adds:
            assert "dir=in action=allow" in add and " profile=private,domain " in add
        assert "protocol=TCP" in by_program[MANAGER_CADDY] and "localport" not in by_program[MANAGER_CADDY]
        assert "protocol=UDP localport=8082" in by_program[WORKER]
        assert "protocol=TCP" in by_program[WORKER_CADDY]
        assert _adds(nsi[nsi.index('Section "Uninstall"'):]) == []

    @pytest.mark.parametrize("section", ['Section "Sethlans Core"', 'Section "Uninstall"'])
    def test_every_rule_on_the_three_programs_is_deleted(self, nsi: str, section: str) -> None:
        """FR-IN-2: block rules left by dismissed prompts go, before the adds and on uninstall."""
        body = _block(nsi, section, "SectionEnd")
        for program in (MANAGER_CADDY, WORKER, WORKER_CADDY):
            delete = f"{NETSH} advfirewall firewall delete rule name=all program=\"{program}\"'"
            assert delete in body, f"{section} does not delete the rules on {program}"
            if _adds(body):
                assert body.index(delete) < body.index("firewall add rule")

    @pytest.mark.parametrize("section", ['Section "Sethlans Core"', 'Section "Uninstall"'])
    def test_old_rule_names_are_deleted(self, nsi: str, section: str) -> None:
        """FR-IN-2: the rule names of older installs go before every install adds its rules, and on uninstall."""
        body = _block(nsi, section, "SectionEnd")
        for name in OLD_RULE_NAMES:
            delete = f"{NETSH} advfirewall firewall delete rule name=\"{name}\"'"
            assert delete in body
            if _adds(body):
                assert body.index(delete) < body.index("firewall add rule")


class TestUninstallDataRemoval:

    def test_data_is_kept_unless_asked(self, nsi: str) -> None:
        """FR-IN-5 (decision 2a): data removal runs only under /REMOVE_DATA=1 or the checkbox."""
        assert 'StrCpy $REMOVE_DATA "0"' in _block(nsi, "Function un.onInit", "FunctionEnd")
        uninstall = _block(nsi, 'Section "Uninstall"', "SectionEnd")
        assert re.search(r'\$\{If\} \$REMOVE_DATA == "1"\s+Call un\.RemoveSethlansData\s+\$\{Else\}', uninstall)
        assert uninstall.count("RemoveSethlansData") == 1

    def test_remove_data_runs_the_launcher_before_bin_is_removed(self, nsi: str) -> None:
        """FR-IN-5 (decision 3a): the installed launcher removes this account's data while bin\\ is still there."""
        uninstall = _block(nsi, 'Section "Uninstall"', "SectionEnd")
        assert uninstall.index("Call un.RemoveSethlansData") < uninstall.index('RMDir /r "$INSTDIR\\bin"')
        body = _block(nsi, "Function un.RemoveSethlansData", "FunctionEnd")
        command = f"ExecWait '\"{LAUNCHER}\" --remove-data --remove-data-result \"$1\"' $2"
        assert command in body
        assert body.index('StrCpy $1 "$PLUGINSDIR\\remove-data-result.json"') < body.index(command)
        for name in ("SETHLANS_SETTINGS_FILE", "SETHLANS_SETTINGS_DIR"):
            clear = f"System::Call 'kernel32::SetEnvironmentVariable(t \"{name}\", p 0)'"
            assert body.index(clear) < body.index(command)
        assert re.search(r'Push \$1\s+Call un\.ReadSethlansResult\s+Pop \$3', body)
        # A refused or partial removal is reported, never a failed uninstall.
        assert "Abort" not in body and "SetErrorLevel" not in body

    def test_no_recursive_delete_outside_bin(self, sources: str) -> None:
        """FR-IN-5, AC-18: no RMDir /r of the user's folder; only the install's own bin\\ is removed whole."""
        targets = re.findall(r"^\s*RMDir\s+/r\s+(.+?)\s*$", _code(sources), re.MULTILINE)
        assert targets and set(targets) == {'"$INSTDIR\\bin"'}
