# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
A stand-in worker for ``test_early_end_real``, run as its own program on Linux.

It owns the cache folder, handles SIGTERM as the agent does and runs one "Unreal" in a job thread with the worker's
own runner and cancel watcher. When the job has ended it writes the reason and the survivors to the report.

argv: the cache folder, the engine folder, the file that stands for "the manager says CANCELED", the report.
"""
import dataclasses
import json
import os
import signal
import sys
import threading
from pathlib import Path

import pytest

from sethlans_worker_agent import agent_shutdown
from sethlans_worker_agent.project_archive import owner_lock
from sethlans_worker_agent.unreal_executor import process_runner, zen_private
from sethlans_worker_agent.unreal_executor.cancel_watch import CancelCause, CancelWatcher

from tests.integration.worker.unreal_launch._linux_engine import EDITOR_CODE, IDLE, stand_in_rules
from tests.integration.worker.unreal_launch.test_linux_editor_real import make_spec

ZEN = 'zenserver'
# Unreal runs the farm's cache server from a copy it puts into the farm's profile, below the farm's cache folder.
INSTALLED_ZEN = f'ueprofile/home/.config/Epic/UnrealEngine/Common/Zen/Install/{ZEN}'
# The editor of the other tests, which first starts its cache server as Unreal does: as a child that stays in its
# session. argv[4]: the cache server's data folder, argv[5]: its program.
EDITOR_WITH_ZEN = f'''
import os, subprocess, sys
subprocess.Popen([sys.argv[5], '-c', {IDLE!r}, '--data-dir', sys.argv[4]],
                 stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL)
{EDITOR_CODE}'''


def _spec(cache: Path, root: Path, cause: CancelCause):
    spec = make_spec(cache, root / 'Engine' / 'Binaries' / 'Linux', timeout_s=120, cancel=lambda: cause.cause,
                     shutdown_event=agent_shutdown._shutdown_event,
                     excluded_images=zen_private.zenserver_images([root], cache / 'ueprofile'))
    editor, option, _code, *rest = spec.launch.args
    args = (editor, option, EDITOR_WITH_ZEN, *rest, zen_private.zen_data_dir(str(cache)), str(cache / INSTALLED_ZEN))
    return dataclasses.replace(spec, launch=dataclasses.replace(spec.launch, args=args))


def main(cache: Path, root: Path, canceled: Path, report: Path) -> None:
    stand_in_rules(pytest.MonkeyPatch())
    process_runner.TICK_SECONDS = 0.2
    if not owner_lock.acquire_for_process(cache):
        sys.exit('the cache folder is in use')
    signal.signal(signal.SIGTERM, agent_shutdown._shutdown_handler)
    stop, cause, registry = agent_shutdown._shutdown_event, CancelCause(), process_runner.RunnerRegistry()
    watcher = CancelWatcher(1, cause, worker_id=1, shutdown_event=stop, poll_seconds=0.1,
                            get_assignment=lambda _job: ('CANCELED' if canceled.exists() else 'RENDERING', 1))

    def job():
        try:
            outcome = process_runner.run(_spec(cache, root, cause), registry)
        finally:
            watcher.stop()
        text = json.dumps({'reason': outcome.reason, 'survivors': registry.confirm_all()})
        report.with_suffix('.tmp').write_text(text)
        os.replace(report.with_suffix('.tmp'), report)

    thread = threading.Thread(target=job, name='unreal-job')
    agent_shutdown._active_threads.append(thread)
    watcher.start()
    thread.start()
    while thread.is_alive() and not stop.wait(0.1):
        pass
    agent_shutdown._wait_for_active_threads()


if __name__ == '__main__':
    main(*map(Path, sys.argv[1:]))
