# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
The age of a warm-up mark (#726): Unreal's cache drops entries nobody used for two weeks, so a mark counts for ten
days. The renewal by a render is in ``sequence/test_range_flow.py``.
"""
import json

import pytest

from sethlans_worker_agent.unreal_executor import farm_defaults, warm_ranges, warmup
from tests.unit.worker.unreal._executor_fakes import params

NOW = 1_800_000_000.0
DAY = 24 * 3600


@pytest.fixture
def clock(monkeypatch):
    at = [NOW]
    monkeypatch.setattr(warmup, 'now', lambda: at[0])
    return at


@pytest.fixture
def path(tmp_path):
    return warmup.marker_path(tmp_path, '', 'b')


def _write(path, *pairs):
    path.parent.mkdir(parents=True)
    path.write_text(json.dumps({'warmed': list(pairs), 'farm_defaults_version': farm_defaults.FARM_DEFAULTS_VERSION,
                                'cvars_sha256': 'sha'}), encoding='utf-8')


@pytest.mark.parametrize('later,needed', [(10 * DAY, False), (10 * DAY + 1, True), (-1, True)])
def test_a_mark_counts_for_ten_days_and_never_from_the_future(path, clock, later, needed):
    """#726: the bug (a mark counted for ever), and a clock that was set back."""
    job = params()
    warmup.record_success(path, job.map, job.sequence, 'sha')
    clock[0] = NOW + later
    assert (warmup.decide(path, job, 'sha') is not None) is needed


def test_a_mark_from_before_the_rule_expires_once(path, clock):
    """#726, #802: an old marker's time does not say which frames were warmed, so it proves nothing."""
    _write(path, {'map': '/m', 'sequence': '/s', 'warm_at': NOW})
    assert warmup.needs_warmup(path, '/m', '/s', 'sha')
    warmup.record_success(path, '/m', '/s', 'sha')
    assert not warmup.needs_warmup(path, '/m', '/s', 'sha')


@pytest.mark.parametrize('warm_at', [None, 'yesterday', True, float('nan'), 10 ** 400, -10 ** 400])
def test_an_unusable_time_does_not_count(path, clock, warm_at):
    """#726: the marker is a file; whatever number it holds, the answer is a warm-up and not a crash."""
    _write(path, {'map': '/m', 'sequence': '/s', 'ranges': [[*warm_ranges.WHOLE, warm_at]]})
    assert warmup.needs_warmup(path, '/m', '/s', 'sha')


def test_each_pair_has_its_own_age(path, clock):
    """#726: warming, renewing or removing one sequence leaves the others' ages alone."""
    warmup.record_success(path, '/m', '/old', 'sha')
    clock[0] = NOW + 9 * DAY
    warmup.record_success(path, '/m', '/new', 'sha')
    warmup.record_success(path, '/m', '/gone', 'sha')
    warmup.remove_pair(path, '/m', '/gone')
    clock[0] = NOW + 11 * DAY
    assert warmup.needs_warmup(path, '/m', '/old', 'sha')
    assert not warmup.needs_warmup(path, '/m', '/new', 'sha')
    warmup.record_success(path, '/m', '/new', 'sha')
    assert len(json.loads(path.read_text(encoding='utf-8'))['warmed']) == 2  # renewed, not added twice


def test_a_failed_renewal_is_only_logged(path, clock, monkeypatch, caplog):
    """#726: the render is finished; a full disk must not fail it."""
    def refuse(*_args):
        raise OSError('disk full')
    monkeypatch.setattr(warmup, '_write', refuse)
    warmup.record_success(path, '/m', '/s', 'sha')
    assert 'Could not update the warm-up marker' in caplog.text
