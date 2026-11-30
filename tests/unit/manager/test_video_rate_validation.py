# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Unit tests for the video frame rates and the scene frame-rate keys
(video-output spec VO-RATE-1, VO-RATE-2, VO-RATE-4, VO-RATE-6; spec tests 9
and 10).
"""

import pytest
from rest_framework import serializers

from workers.constants_video import NTSC_RATES
from workers.serializers.validation_utils import validate_render_settings
from workers.serializers.video_settings_validation import FRAMERATE_MESSAGE, expand_and_validate_video_settings

RATE_MESSAGE = ("Framerate must be a whole number from 1 to 120, "
                "or [24000, 1001], [30000, 1001] or [60000, 1001].")


def _video(framerate):
    return expand_and_validate_video_settings({'preset': 'web_h264', 'framerate': framerate}, 'PNG')


@pytest.mark.parametrize('rate', [1, 120, [24000, 1001], [30000, 1001], [60000, 1001]], ids=str)
def test_vo_rate_1_accepted_and_stored_as_sent(rate):
    assert _video(rate)['framerate'] == rate


@pytest.mark.parametrize('rate', [0, 121, True, 23.976, '23.976', [24000.0, 1001.0], [24, 1], [25000, 1001],
                                  (24000, 1001), [24000, 1001, 1], [True, 1], None],
                         ids=['0', '121', 'true', 'float', 'text', 'float-pair', '24-1', '25000', 'tuple',
                              'three', 'bool-pair', 'none'])
def test_vo_rate_1_refused(rate):
    with pytest.raises(serializers.ValidationError) as caught:
        _video(rate)
    assert caught.value.detail['video_settings'] == RATE_MESSAGE == FRAMERATE_MESSAGE


def test_vo_rate_2_one_table_of_the_three_ntsc_rates():
    assert NTSC_RATES == {(24000, 1001): '23.976', (30000, 1001): '29.97', (60000, 1001): '59.94'}


@pytest.mark.parametrize('rate', [24, [24000, 1001]], ids=str)
def test_vo_rate_6_a_sequence_refuses_any_sent_rate(rate):
    with pytest.raises(serializers.ValidationError, match='sequence'):
        expand_and_validate_video_settings({'preset': 'web_h264', 'framerate': rate}, 'PNG', require_framerate=False)


@pytest.mark.parametrize('values', [
    {'render.fps': 1}, {'render.fps': 32767}, {'render.fps': 24, 'render.fps_base': 1.001},
    {'render.fps_base': 0.00001}, {'render.fps_base': 1000000}, {'render.fps_base': 1},
], ids=['fps-1', 'fps-max', 'ntsc', 'base-min', 'base-max', 'base-int'])
def test_vo_rate_4_scene_rate_keys_accepted_at_their_limits(values):
    assert validate_render_settings(dict(values)) == values


@pytest.mark.parametrize('values, key', [
    ({'render.fps': 0}, 'render.fps'), ({'render.fps': 32768}, 'render.fps'), ({'render.fps': True}, 'render.fps'),
    ({'render.fps': 24.0}, 'render.fps'), ({'render.fps': None}, 'render.fps'),
    ({'render.fps_base': 0.000009}, 'render.fps_base'), ({'render.fps_base': 1000000.5}, 'render.fps_base'),
    ({'render.fps_base': True}, 'render.fps_base'), ({'render.fps_base': '1.001'}, 'render.fps_base'),
    ({'render.fps_base': float('nan')}, 'render.fps_base'),
], ids=['fps-0', 'fps-over', 'fps-true', 'fps-float', 'fps-null', 'base-under', 'base-over', 'base-true',
        'base-text', 'base-nan'])
def test_vo_rate_4_scene_rate_keys_refused_outside_their_limits(values, key):
    with pytest.raises(serializers.ValidationError, match=f"'{key}' must be"):
        validate_render_settings(values)
