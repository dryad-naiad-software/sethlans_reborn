# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""The line of a clean exit, as Unreal writes it on each system (#778)."""
import pytest

from sethlans_worker_agent.unreal_executor import render_check
from sethlans_worker_agent.unreal_executor.outcomes import JobFailure
from sethlans_worker_agent.unreal_executor.runner_types import RENDER_SUCCESS

from ._executor_fakes import outcome
from ._process_runner_world import World
from ._runner_fakes import make_launch

STAMP = '[2026.12.28-10.00.00:000][128]'
WINDOWS_EXIT = STAMP + 'LogWindows: FPlatformMisc::RequestExitWithStatus(0, 0, <NoCallSiteInfo>)'
LINUX_EXIT = STAMP + 'LogCore: FUnixPlatformMisc::RequestExit(bForce=false, ReturnCode=0, CallSite=<NoCallSiteInfo>)'
CLEAN = [pytest.param(WINDOWS_EXIT, id='windows'), pytest.param(LINUX_EXIT, id='linux')]
NOT_CLEAN = [
    pytest.param(line, id=name) for name, line in {
        'windows, code 3': WINDOWS_EXIT.replace('(0, 0,', '(0, 3,'),
        'windows, forced': WINDOWS_EXIT.replace('(0, 0,', '(1, 0,'),
        'linux, code 3': LINUX_EXIT.replace('ReturnCode=0', 'ReturnCode=3'),
        'linux, forced': LINUX_EXIT.replace('bForce=false', 'bForce=true'),
        # What every end of the program on Linux writes; its 0 is "not forced", not a return code.
        'linux, no return code': STAMP + 'LogCore: FUnixPlatformMisc::RequestExit(0, <NoCallSiteInfo>)',
        'any, no return code': STAMP + 'LogGenericPlatformMisc: FPlatformMisc::RequestExit(0, <NoCallSiteInfo>)',
    }.items()]
FINISHED = STAMP + 'LogMovieRenderPipeline: MoviePipelineLinearExecutorBase finished 2 jobs in +00:00:04.258.'


def _log(tmp_path, *lines):
    path = tmp_path / 'render.1.log'
    path.write_text(''.join(line + '\n' for line in lines), encoding='utf-8')
    return path


@pytest.mark.parametrize('line', CLEAN)
def test_a_finished_render_passes_on_each_system(tmp_path, line):
    """#778: a good render on Linux was rejected, because only the Windows line was known."""
    check = render_check.check_render(outcome(), _log(tmp_path, FINISHED, line), 2)
    assert (check.retry, check.scan.count('exit_status_zero')) == ('', 1)


@pytest.mark.parametrize('line', NOT_CLEAN)
def test_a_forced_or_failed_exit_does_not_count(tmp_path, line):
    """#778: and the text for the user names no system's own line."""
    with pytest.raises(JobFailure, match=r'did not request a clean exit \(no exit with return code 0 in its log\)'):
        render_check.check_render(outcome(), _log(tmp_path, FINISHED, line), 2)
    assert not RENDER_SUCCESS.search(line)


@pytest.mark.parametrize('line', CLEAN)
def test_a_render_that_does_not_end_after_its_clean_exit_is_ended_after_the_grace(tmp_path, line):
    """#778: without the marker it would be waited for until the hang rule or the time limit."""
    world = World(tmp_path)
    world.steps[2] = lambda: world.log(line)
    end = world.run(world.spec(launch=make_launch(tmp_path, phase='render'), quit_grace_s=60,
                               success_marker=RENDER_SUCCESS))
    assert (end.reason, end.quit_forced, end.success_marker_seen) == ('exited_after_grace', True, True)
