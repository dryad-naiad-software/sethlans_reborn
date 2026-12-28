# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Unit tests: ``services/streaming_retry`` and the two body keys of a pilot
result behind the second memory test with texture streaming on (#732), and
the same rule for a render's memory report (#787).

Each condition of the rule alone refuses the second test; the reserve is
named only when it is the only reason a second test does not fit.
"""

from types import SimpleNamespace

import pytest

from workers.serializers.unreal_measurement import PilotResultRequestSerializer
from workers.services import streaming_retry

from .test_pilot_result_render_context import _body

RECORD = {'current': True, 'stale_reason': '', 'streaming_forced': False}
DATA = {'verdict': 'does_not_fit', 'streaming_possible': True, 'peak_source': 'card', 'peak_phase': 'render'}
SECOND = {'streaming_forced': True, 'texture_streaming': 'fully_load', 'verdict': 'does_not_fit',
          'verdict_source': 'pilot', 'streaming_reserve_mb': 512}


@pytest.mark.parametrize('record, data, reason', [
    ({}, {}, 'try_streaming'),
    ({}, {'peak_source': 'csv', 'peak_phase': 'warmup'}, 'try_streaming'),  # UE's own figure is the render's
    ({}, {'peak_phase': 'warmup'}, ''),
    ({}, {'peak_phase': 'prep'}, ''),
    ({}, {'verdict': 'fits'}, ''),
    ({}, {'streaming_possible': False}, ''),
    ({'streaming_forced': True}, {}, ''),
    ({'current': False}, {}, ''),
    ({'stale_reason': 'driver_changed'}, {}, 'driver_changed'),
], ids=['all-hold', 'csv-peak-named-warmup', 'peak-in-warmup', 'peak-in-prep', 'fits', 'not-possible', 'second-test',
        'superseded', 'driver-changed'])
def test_when_a_result_asks_for_a_second_test(record, data, reason):
    locked = SimpleNamespace(**{**RECORD, **record})
    assert streaming_retry.reason_after_result(locked, {**DATA, **data}) == reason


@pytest.mark.parametrize('record, data, reason', [
    ({}, {}, 'try_streaming'),
    ({}, {'spill_cause': 'contention'}, 'try_streaming'),  # with its own peak over the line, or nothing is written
    ({}, {'streaming_possible': False}, ''),
    ({}, {'streaming_possible': None}, ''),  # not in the report of an older worker
    ({'streaming_forced': True}, {}, ''),
    ({'stale_reason': 'driver_changed'}, {}, 'driver_changed'),
], ids=['self', 'another-program', 'not-possible', 'not-known', 'second-test', 'driver-changed'])
@pytest.mark.parametrize('cause', ['self', None], ids=['spill', 'job-peak'])
def test_when_a_render_asks_for_a_second_test(cause, record, data, reason):
    sent = {key: value for key, value in {'spill_cause': cause, 'streaming_possible': True, **data}.items()
            if key == 'spill_cause' or value is not None}
    assert streaming_retry.reason_after_report(SimpleNamespace(**{**RECORD, **record}), sent) == reason


@pytest.mark.parametrize('record, expected', [
    (None, False), ({'stale_reason': 'try_streaming'}, True), ({'stale_reason': 'driver_changed'}, False),
    ({'stale_reason': ''}, False),
])
def test_only_this_reason_streams_the_next_test(record, expected):
    assert streaming_retry.next_test_streams(record) is expected


@pytest.mark.parametrize('changed, reserve', [
    ({}, 512), ({'streaming_reserve_mb': 0}, 0), ({'verdict': 'fits'}, 0), ({'verdict_source': 'spill'}, 0),
    ({'texture_streaming': 'unknown'}, 0), ({'streaming_forced': False}, 0),
], ids=['only-the-reserve', 'no-reserve', 'fits', 'a-later-spill', 'did-not-stream', 'first-test'])
def test_the_reserve_is_named_only_when_it_decided(changed, reserve):
    values = {**SECOND, **changed}
    assert streaming_retry.decisive_reserve_mb(values) == reserve
    assert streaming_retry.decisive_reserve_mb(SimpleNamespace(**values)) == reserve


@pytest.mark.parametrize('name, bad', [
    ('streaming_possible', None), ('streaming_possible', 1), ('streaming_reserve_mb', -1),
    ('streaming_reserve_mb', 513), ('streaming_reserve_mb', True),
])
def test_the_body_keys_are_strict_and_required(name, bad):
    body = _body(**{name: bad})
    for sent in (body, {key: value for key, value in body.items() if key != name}):
        serializer = PilotResultRequestSerializer(data=sent)
        assert not serializer.is_valid() and list(serializer.errors) == [name]
    assert PilotResultRequestSerializer(data=_body(streaming_possible=True, streaming_reserve_mb=512)).is_valid()
