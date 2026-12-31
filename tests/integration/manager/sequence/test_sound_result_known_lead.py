# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Integration tests for the known lead of a sound run (#854):
``POST /api/jobs/{id}/sound-result/`` corrects a run that could not be
measured by the 7 frames Unreal dropped, from what the shots job reported
about the preset and the job's own lead-in.

Covers: a later part of a Movie Render Graph version with and without the
preset's sound offset, and its first part; Movie Render Queue; a version
whose preset kind is not known; the drop that Unreal reported as skipped;
a measured run.  Shots at 30 fps, 1,600 samples a frame.
"""

import pytest

from workers.models import SequenceDiscovery

from ..unreal_helpers import unreal_asset
from .sequence_helpers import PRESET
from .sound_helpers import claimed_audio, offset, post_sound, run_samples, unmeasured, wav_file
from .submission_helpers import small_shots_body

LEAD = 7 * 1_600
SHOTS = [['sh010', 0, 12], ['sh020', 12, 24]]


@pytest.fixture
def asset(db, settings, tmp_path):
    settings.MEDIA_ROOT = str(tmp_path / 'media')
    return unreal_asset()


@pytest.fixture
def result(admin_client, asset, worker_with_token):
    """Submit one shot, claim its audio job, post its sound; returns ``(lead-in, run, answer)``."""
    worker, client = worker_with_token

    def send(shot='sh020', kind='graph', preset_offset=None, value=None, skipped=False):
        if preset_offset is not None:
            asset.project.unreal_sound_offsets = {f'{PRESET}@30/1': preset_offset}
            asset.project.save(update_fields=['unreal_sound_offsets'])
        body = small_shots_body(shots=SHOTS, preset_kind=kind or 'graph')
        submission, job = claimed_audio(admin_client, asset, worker, client, body=body, shots=[shot])
        if kind is None:
            SequenceDiscovery.objects.filter(pk=submission.discovery_id).update(preset_facts={})
        samples = run_samples(job) + (LEAD if skipped else 0)
        resp = post_sound(client, job, file_obj=wav_file(samples), skipped='true' if skipped else 'false',
                          offset_value=value or unmeasured('low_confidence', 'shots disagree'))
        assert resp.status_code == 200, resp.data
        submission.refresh_from_db()
        [run] = submission.sound_runs
        assert run['warnings'] == [text for text in submission.warnings if text in run['warnings']]
        return job.unreal_lead_in_frames, run, (resp.data['applied_samples'], resp.data['applied_source'])
    return send


@pytest.mark.django_db
class TestKnownLead:
    """#854."""

    def test_a_later_part_of_a_graph_version(self, result):
        lead_in, run, answer = result()
        assert (lead_in, answer, run['known_lead_samples']) == (12, (LEAD, 'known_lead'), LEAD)
        assert 'it was moved 233 ms later' in run['warnings'][0]

    def test_the_presets_offset_is_added(self, result):
        _lead_in, run, answer = result(preset_offset=-40)
        assert answer == (LEAD - 1_920, 'override')
        assert "sound offset of -40 ms was added" in run['warnings'][0]

    @pytest.mark.parametrize('preset_offset, expected', [(None, (0, 'none')), (-40, (-1_920, 'override'))])
    def test_the_first_part_has_only_the_presets_offset(self, result, preset_offset, expected):
        lead_in, _run, answer = result(shot='sh010', preset_offset=preset_offset)
        assert (lead_in, answer) == (0, expected)

    @pytest.mark.parametrize('kwargs', [{'kind': 'legacy'}, {'kind': None}, {'skipped': True}])
    def test_as_before_without_the_drop_or_the_fact(self, result, kwargs):
        lead_in, run, answer = result(**kwargs)
        assert (lead_in, answer) == (12, (0, 'none'))
        assert 'no correction was applied' in run['warnings'][0]

    def test_a_measured_run_keeps_its_own_offset(self, result):
        _lead_in, run, answer = result(value=offset(shots=[]), preset_offset=-40)
        assert (answer, run['warnings']) == ((9418, 'measured'), [])
