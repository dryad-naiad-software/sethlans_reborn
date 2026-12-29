# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Requirement: farm launches start no remote control servers.

A project may turn on Unreal plugins that start servers of their own (Remote
Control, its web app, Storm Sync); a farm launch keeps every one of them off.
"""
import pytest

from sethlans_worker_agent.unreal_executor import command, cvars
from tests.unit.worker.unreal.test_command import ctx, _every_launch_kind  # noqa: F401 (a fixture)

SWITCHES = ('-RCWebControlDisable', '-NoStormSyncServerAutoStart')
WEB_APP = 'RCWebInterface.AutoStart=0'
KINDS = ('prep', 'warmup', 'render', 'pilot', 'audio')


def _refused(args, ctx, mutate, match):  # noqa: F811
    command.validate_args(args, ctx, phase='warmup')
    mutate(args)
    with pytest.raises(command.CommandError, match=match):
        command.validate_args(args, ctx, phase='warmup')


@pytest.mark.parametrize('kind', KINDS)
def test_every_launch_kind_keeps_the_servers_off(ctx, kind):  # noqa: F811
    launches = _every_launch_kind(ctx)
    assert tuple(launches) == KINDS
    args = list(launches[kind].args)
    for switch in SWITCHES:
        assert args.count(switch) == 1 and args.index(switch) < args.index('-notraceserver')
    assert args[-1].startswith('-DPCVars=') and args[-1].split('=', 1)[1].split(',').count(WEB_APP) == 1


@pytest.mark.parametrize('switch', SWITCHES)
@pytest.mark.parametrize('mutate', [
    lambda a, s: a.remove(s),
    lambda a, s: a.insert(3, s),                                     # twice
    lambda a, s: a.insert(3, s.lower()),                             # twice, UE ignores the case
    lambda a, s: a.__setitem__(a.index(s), s + '=0'),                # not the bare switch UE looks for
    lambda a, s: a.insert(a.index('-notraceserver'), a.pop(a.index(s))),  # after the Zen tokens
], ids=['missing', 'twice', 'twice-lower-case', 'with-a-value', 'too-late'])
def test_a_command_line_without_the_one_switch_is_refused(ctx, switch, mutate):  # noqa: F811
    _refused(list(_every_launch_kind(ctx)['warmup'].args), ctx, lambda a: mutate(a, switch), switch)


@pytest.mark.parametrize('new', [
    lambda t: t.replace(',' + WEB_APP, ''),
    lambda t: t.replace(WEB_APP, 'RCWebInterface.AutoStart=1'),
    lambda t: t + ',rcwebinterface.autostart=1',                     # UE takes the last one, in any case
], ids=['missing', 'on', 'switched-on-again'])
def test_a_command_line_that_lets_the_web_app_start_is_refused(ctx, new):  # noqa: F811
    _refused(list(_every_launch_kind(ctx)['warmup'].args), ctx, lambda a: a.__setitem__(-1, new(a[-1])), 'AutoStart')


def test_a_project_cannot_switch_the_web_app_on():
    merged = cvars.merge(overrides={'rcwebinterface.autostart': '1', 'r.A': '2'})
    token = command.dpcvars_token(merged)
    assert token.lower().count('rcwebinterface.autostart') == 1 and token.endswith(',r.A=2,' + WEB_APP)


def test_a_project_with_the_most_cvars_still_launches():
    """The farm's own entry does not count against the limit for a project's CVars."""
    merged = [(f'r.A{number}', '1') for number in range(64)]
    assert command.dpcvars_token(merged).endswith(',r.A63=1,' + WEB_APP)


def test_the_web_app_switch_is_outside_the_checked_and_the_warm_up_cvars():
    """Without the plugin the CVar reads back empty, which must not fail or warn; a warm-up mark stays valid."""
    assert 'rcwebinterface.autostart' not in {name.lower() for name, _value in cvars.merge()}
    assert 'rcwebinterface.autostart' not in cvars.critical_names()
