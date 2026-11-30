# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
A manager set up from a clean machine through the launcher (setup-rebuild chunk 10).

The launcher loop runs from source with its real children (``setup_harness``); the test makes
the setup page's calls through the launcher's Caddy, then logs in to the running manager on the
same port. Runs on every OS; about 30-60 s.
"""
import psutil
import pytest

from shared import settings_file
from tests.e2e.setup_harness import (  # noqa: F401 - fixtures
    ADMIN_PASSWORD, OLD_WIZARD_PORTS, TIMEOUT_S, data_root, files_holding, old_setup_files, setup_run,
)
from tests.integration.manager.setup_mode.setup_process import request

pytestmark = pytest.mark.timeout(TIMEOUT_S, method="thread")

PAGE_NOT_BUILT = b"The setup page is not built"


def _setup_page_is_served(run) -> None:
    """``/setup/`` comes from setup mode through Caddy: the page, or setup mode's own
    "not built" answer where the front end was not built (CI builds it on Linux only)."""
    page = run.https("GET", "/setup/")
    assert (page.status == 200 and b"<app-root" in page.raw) or \
        (page.status == 503 and PAGE_NOT_BUILT in page.raw), (page.status, page.raw[:200])
    health = run.https("GET", "/api/health/")
    assert health.status == 200 and health.json()["mode"] == "setup", health.raw


def _assert_no_wizard(run) -> None:
    """AC-7: no ``run_wizard`` process and nothing on the old wizard ports among the loop's processes."""
    processes = run.processes()
    assert processes
    for process in processes:
        try:
            cmdline = process.cmdline()
            listening = process.net_connections(kind="inet")
        except psutil.NoSuchProcess:
            continue  # ended since it was listed (a short-lived child)
        assert not any("run_wizard" in part for part in cmdline), cmdline
        ports = {conn.laddr.port for conn in listening if conn.status == "LISTEN"}
        assert not ports & set(OLD_WIZARD_PORTS), (process.pid, sorted(ports))


def test_manager_setup_reaches_a_running_manager_with_no_secret_or_old_file_left(setup_run):  # noqa: F811
    """AC-15, AC-5, AC-7 (chunk 10, manager only): the page is served through the launcher's
    Caddy; after the submit the manager runs on the same port and the admin logs in;
    ``/api/setup/*`` answers 404 through the running manager's Caddy (GET and POST); no ``run_wizard`` process and nothing on
    8100-8104; after Quit no file in the settings folder, data folder or home (logs included)
    holds the admin password, ``sethlans.ini`` has no ``[first_admin]``, and no old setup file
    (``topology.json``, ``.setup_complete``, ``pending_setup.json``, ``.wizard_done``) exists."""
    run = setup_run.start()
    run.wait_state("SETUP", 60)
    _setup_page_is_served(run)

    resp = run.submit(run.manager_answers())
    assert resp.status == 200, resp.raw
    assert run.wait_state("RUNNING")["port"] == run.public_port
    run.session()  # the admin logs in (admin_login checks the 200)

    context = run.https_context()  # the full path list is in tests/integration/manager/test_setup_endpoints_gone.py
    for method, path, body in (("GET", "/api/setup/form/", None), ("POST", "/api/setup/submit/", {})):
        answer = request(run.public_port, method, path, body=body, ssl_context=context)
        assert answer.status == 404, (method, path, answer.status, answer.raw[:200])
    _assert_no_wizard(run)

    assert run.stop() == 0
    roots = (run.root, run.data_root)
    assert files_holding(ADMIN_PASSWORD, *roots) == []
    assert not settings_file.read_settings().has_section(settings_file.SECTION_FIRST_ADMIN)
    assert old_setup_files(*roots) == []
