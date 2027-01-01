# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later

"""Static checks on the install smoke steps of ``build-installers.yml``.

The install smoke is (``tools/install_smoke.py``: the frozen
launcher's unattended ``--setup-file`` start through to RUNNING) after
the setup-mode smoke in every build job and every local build script,
the real-install jobs that install the built artifacts on fresh runners
(``tools/ci/install_check_*``), and the release gate on those jobs.
"""

import re

import pytest
import yaml

from tests.unit.test_build_installers_workflow import (
    BUILD_JOBS,
    INSTALL_STEP,
    NOTARIZE_DMG_STEP,
    REPO_ROOT,
    SETUP_SMOKE_STEP,
    WORKFLOW,
    _names,
    _step,
)

INSTALL_SMOKE_STEP = "Install smoke"
BUILD_SCRIPTS = ("build_windows_installer.sh", "build_macos_installer.sh", "build_linux_installer.sh")
# Each real-install job: the build job whose artifact it installs, that
# artifact's name, and the tools/ci scripts its steps run, in order.
INSTALL_CHECK_JOBS = {
    "install-check-windows": (
        "build-windows",
        "windows-installer",
        ("install_check_win_install.ps1", "install_check_win_run.ps1", "install_check_win_uninstall.ps1"),
    ),
    "install-check-linux": (
        "build-linux",
        "linux-installer",
        ("install_check_linux_install.sh", "install_check_linux_tray.sh", "install_check_linux_run.sh",
         "install_check_linux_uninstall.sh"),
    ),
}
_SMOKE_CALL_RE = re.compile(r"python tools/(setup|install)_smoke\.py\b")


@pytest.fixture(scope="module")
def workflow() -> dict:
    if not WORKFLOW.is_file():
        # The Docker test image excludes .github/ (.dockerignore).
        pytest.skip(f"workflow not present at {WORKFLOW}")
    return yaml.safe_load(WORKFLOW.read_text(encoding="utf-8"))


def _needs(job: dict) -> list[str]:
    needs = job.get("needs", [])
    return [needs] if isinstance(needs, str) else list(needs)


def _uses(steps: list[dict], action: str) -> list[dict]:
    return [s for s in steps if s.get("uses", "").startswith(f"actions/{action}@")]


class TestInstallSmokeSteps:
    """Every build job takes the frozen launcher through unattended setup to RUNNING."""

    @pytest.mark.parametrize("job", BUILD_JOBS)
    def test_install_smoke_runs_after_the_setup_smoke(self, workflow, job):
        """FR-IN-1, FR-IN-3, FR-IN-4: each OS runs install_smoke.py once the
        setup-mode smoke has passed, on the bundles the job just built."""
        steps = workflow["jobs"][job]["steps"]
        names = _names(steps)
        assert names.count(INSTALL_SMOKE_STEP) == 1
        assert names.index(SETUP_SMOKE_STEP) < names.index(INSTALL_SMOKE_STEP)
        assert "python tools/install_smoke.py --bin-root " in _step(steps, INSTALL_SMOKE_STEP)["run"]

    def test_macos_install_smoke_runs_the_launcher_from_the_dmg_copy(self, workflow):
        """FR-IN-4: macOS has no installer-level setup, so CI takes Contents/MacOS/sethlans
        --setup-file to RUNNING from the app copied out of the DMG (#236), before notarizing."""
        steps = workflow["jobs"]["build-macos"]["steps"]
        names = _names(steps)
        assert names.index(INSTALL_STEP) < names.index(INSTALL_SMOKE_STEP) < names.index(NOTARIZE_DMG_STEP)
        run = _step(steps, INSTALL_SMOKE_STEP)["run"]
        assert '--bin-root "${SMOKE_BIN}" --launcher-dir "${SMOKE_APP}/Contents/MacOS"' in run

    @pytest.mark.parametrize("script", BUILD_SCRIPTS)
    def test_build_script_runs_the_install_smoke_after_the_setup_smoke(self, script):
        """A local build runs the same two smokes as CI, setup mode first."""
        text = (REPO_ROOT / "tools" / script).read_text(encoding="utf-8")
        calls = [
            match.group(1)
            for line in text.splitlines()
            if not line.lstrip().startswith("#")
            for match in _SMOKE_CALL_RE.finditer(line)
        ]
        assert calls == ["setup", "install"]


class TestInstallCheckJobs:
    """The built installers are installed for real on fresh runners."""

    @pytest.mark.parametrize("job_id", sorted(INSTALL_CHECK_JOBS))
    def test_job_installs_its_build_jobs_artifact(self, workflow, job_id):
        """AC-11 / AC-12: each check job waits for its build job and downloads the
        installer artifact that build job uploads, never one built in place."""
        build_job, artifact, _ = INSTALL_CHECK_JOBS[job_id]
        job = workflow["jobs"][job_id]
        assert _needs(job) == [build_job]
        uploaded = [s["with"]["name"] for s in _uses(workflow["jobs"][build_job]["steps"], "upload-artifact")]
        downloaded = [s["with"]["name"] for s in _uses(job["steps"], "download-artifact")]
        assert artifact in uploaded
        assert downloaded == [artifact]

    @pytest.mark.parametrize("job_id", sorted(INSTALL_CHECK_JOBS))
    def test_job_runs_install_run_and_uninstall_scripts_in_order(self, workflow, job_id):
        """AC-11 / AC-12 / AC-18: install, the installed launcher running, then uninstall
        with data removal, each from a tools/ci script that exists in the checkout."""
        _, _, scripts = INSTALL_CHECK_JOBS[job_id]
        runs = [s["run"] for s in workflow["jobs"][job_id]["steps"] if "tools/ci/install_check_" in s.get("run", "")]
        ran = [re.search(r"tools/ci/(install_check_\w+\.(?:ps1|sh))", run).group(1) for run in runs]
        assert ran == list(scripts)
        for script in scripts:
            assert (REPO_ROOT / "tools" / "ci" / script).is_file(), f"tools/ci/{script} is missing"


@pytest.mark.parametrize("job", BUILD_JOBS)
def test_ffmpeg_is_fetched_for_the_manager_bundle_and_checked_before_signing(workflow, job):
    """#835 A-6, A-7: each build fetches the pinned FFmpeg before PyInstaller packs the manager and checks the
    packed one: on macOS in the app from the DMG, elsewhere before signing changes the file."""
    names = _names(workflow["jobs"][job]["steps"])
    assert names.index("Fetch FFmpeg") < names.index("Run PyInstaller — Manager") < names.index("Assert FFmpeg bundled")
    earlier, later = {"build-windows": ("Run PyInstaller — Manager", "Sign executables (Authenticode)"),
                      "build-macos": (INSTALL_STEP, NOTARIZE_DMG_STEP),
                      "build-linux": ("Run PyInstaller — Manager", "Build .run installer")}[job]
    assert names.index(earlier) < names.index("Assert FFmpeg bundled") < names.index(later)


def test_the_linux_check_runs_offline_or_fails():
    """#835 A-1: the installed Sethlans starts only after the script proved that it has no network; a runner
    without network namespaces fails the check instead of passing with a network."""
    text = (REPO_ROOT / "tools" / "ci" / "install_check_linux_run.sh").read_text(encoding="utf-8")
    main = [line for line in text.splitlines() if line and not line.startswith((" ", "#", "}"))]
    enter = main.index('[ "${1:-}" = "--inside-namespace" ] || enter_namespace')
    assert enter < main.index("prove_offline") < main.index("LAUNCHER_PID=$!") < main.index("check_ffmpeg")
    assert re.search(r"ip netns add \S+ \|\| fail ", text)


def test_release_waits_on_both_install_checks(workflow):
    """AC-12, AC-11: no release is cut unless the real Windows and Linux installs passed."""
    needs = _needs(workflow["jobs"]["release"])
    for job_id in INSTALL_CHECK_JOBS:
        assert job_id in needs, f"release must need {job_id!r}"


def test_windows_checks_caddy_in_launcher_and_worker_bundles(workflow):
    """Both the launcher's and the worker's Caddy must be bundled, since
    sethlans.nsi ties a firewall rule to each caddy.exe; a missing one fails the build."""
    steps = workflow["jobs"]["build-windows"]["steps"]
    run = _step(steps, "Assert Caddy binary bundled (Windows)")["run"]
    loop = re.search(r"foreach \(\$bundle in ([^)]*)\)", run)
    assert loop is not None
    assert set(re.findall(r"'(\w+)'", loop.group(1))) == {"launcher", "worker"}
    assert '"dist\\$bundle\\_internal\\caddy.exe"' in run
    assert "Test-Path $caddy" in run and "exit 1" in run


@pytest.mark.parametrize("script, installs, removes", [
    ("install_check_win_install.ps1", ("start_at_login = true", "Test-LoginEntry", "--no-browser"), None),
    ("install_check_linux_install.sh", ("start_at_login = true", "check_login_entry", "TryExec="), None),
    ("install_check_win_uninstall.ps1", (), "Get-LoginRunValue"),
    ("install_check_linux_uninstall.sh", (), "AUTOSTART_FILE"),
])
def test_install_checks_assert_the_login_entry(script, installs, removes):
    """FR-AL-2, FR-AL-4, FR-AL-7: the install checks turn start at login on and assert the
    entry afterwards; the uninstall checks assert it is gone."""
    text = (REPO_ROOT / "tools" / "ci" / script).read_text(encoding="utf-8")
    for needle in installs:
        assert needle in text, f"{script} does not check {needle!r}"
    if removes:
        assert removes in text
