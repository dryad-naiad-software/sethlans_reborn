# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""``run_worker.py`` as its own process when the data folder from setup is gone (#928).

It ends before the agent is imported, so no page, no Caddy and no manager is involved.
"""
from shared import start_failure
from shared.manager_exit_codes import EXIT_DATA_FOLDER
from tests.integration._worker_cli import TIMEOUT, WorkerCli


def test_the_worker_ends_with_the_reason_and_makes_no_folder(tmp_path):
    """#928: exit 13, the sentence in the reason file the launcher reads, and nothing created in its place."""
    cli = WorkerCli(tmp_path)
    data = tmp_path / 'gone'
    cli.settings.mkdir()
    (cli.settings / 'sethlans.ini').write_text(
        '[setup]\nversion = 1\nmode = worker\ncompleted_at = 2026-11-24T10:00:00+00:00\n'
        f'[paths]\ndata_dir = {data}\n', encoding='utf-8')
    reason = tmp_path / 'worker.reason.json'

    proc = cli.start_agent({start_failure.REASON_FILE_ENV: str(reason)})
    try:
        code = proc.wait(timeout=TIMEOUT)
    finally:
        cli.stop_agent(proc)

    assert code == EXIT_DATA_FOLDER, cli.agent_text()
    assert start_failure.read(reason).startswith(f'The data folder {data} cannot be found.')
    assert start_failure.read_waits_for(reason) == start_failure.DATA_FOLDER
    assert not data.exists() and not cli.worker_dir.exists()
