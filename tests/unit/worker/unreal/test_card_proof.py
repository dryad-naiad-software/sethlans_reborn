# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""Proof by the graphics memory a start holds per card (UL-CARD-6)."""
import pytest

from sethlans_worker_agent.unreal_executor import card_proof
from sethlans_worker_agent.unreal_executor.card_proof import MISSING, RIGHT, WRONG, MemoryProof

FIRST, CARD = 'pci:0000:03:00.0', 'pci:0000:23:00.0'


def judged(*samples, is_render=True, **flags):
    proof = MemoryProof(CARD, is_render)
    flags = {'running': True, 'window': True, **flags}
    stops = [proof.add(sample, float(number), **flags) for number, sample in enumerate(samples)]
    return proof, stops


@pytest.mark.parametrize('sample, verdict', [
    ({FIRST: 0, CARD: 9000}, RIGHT),
    ({FIRST: 4, CARD: 9000}, RIGHT),        # what an NVIDIA process shows on the first card
    ({FIRST: 32, CARD: 256}, RIGHT),
    ({FIRST: 33, CARD: 9000}, WRONG),
    ({FIRST: 9000, CARD: 0}, WRONG),
    ({FIRST: 9000, CARD: None}, WRONG),
    ({FIRST: 0, CARD: 127}, MISSING),
    ({FIRST: None, CARD: 9000}, RIGHT),     # unknown is no 0, and no other card either
    ({FIRST: 0, CARD: None}, MISSING),
    ({}, MISSING),
    (None, MISSING),                        # the sample did not ask per process
])
def test_one_sample(sample, verdict):
    """UL-CARD-6: at least 256 MB on the card, at most 32 MB on every other."""
    proof, stops = judged(sample)
    assert proof.verdict() == verdict and stops == [verdict == WRONG]


def test_a_wrong_sample_of_a_render_stays_wrong_and_names_the_card():
    """UL-CARD-6, UL-CARD-7: the render is ended at once."""
    proof, stops = judged({FIRST: 0, CARD: 9000}, {FIRST: 500, CARD: 9000}, {FIRST: 0, CARD: 9000})
    assert stops == [False, True, False] and proof.verdict() == WRONG
    assert '500 MB' in proof.problem and '0000:03:00.0' in proof.problem


@pytest.mark.parametrize('samples, verdict', [
    (({FIRST: 500, CARD: 0}, {FIRST: 4, CARD: 900}, {FIRST: 0, CARD: 20}), RIGHT),
    (({FIRST: 4, CARD: 900}, {FIRST: 500, CARD: 900}, {FIRST: 0, CARD: 0}), WRONG),
])
def test_a_warm_up_is_judged_at_its_end(samples, verdict):
    """UL-CARD-6: by the last sample that says something; memory given back while it ends says nothing."""
    proof, stops = judged(*samples, is_render=False, window=False)
    assert proof.verdict() == verdict and not any(stops)


GOOD, BAD = {FIRST: 4, CARD: 9000}, {FIRST: 9000, CARD: 0}


def test_a_render_is_proven_before_its_only_file():
    """UL-CARD-6: a sound render or one frame writes its file at the end; a sound card must not go out for that."""
    proof, stops = judged(GOOD, BAD, {FIRST: 0, CARD: 20}, window=False)
    assert proof.verdict() == RIGHT and not any(stops) and proof.held_mb == 9000


def test_a_wrong_sample_counts_from_the_first_file_on():
    """UL-CARD-6, UL-CARD-7: before, it never stops the render, and the same reading again is not a new one; inside,
    it stops the render also after a right sample."""
    proof, stops = judged(BAD, window=False)
    assert stops == [False] and proof.verdict() == WRONG
    assert not proof.add(BAD, 0.0, running=True, window=True) and not proof.problem
    proof = judged(GOOD, window=False)[0]
    assert proof.add(BAD, 1.0, running=True, window=True) and proof.verdict() == WRONG


@pytest.mark.parametrize('samples, verdict', [
    (({FIRST: 255, CARD: 0},), MISSING),        # too little to blame the project, and no proof
    (({FIRST: 256, CARD: 0},), WRONG),
    (({FIRST: 256, CARD: None},), WRONG),
    ((BAD, GOOD), RIGHT),
    ((BAD, {FIRST: 0, CARD: 20}), WRONG),       # the memory given back at the end says nothing
    (({FIRST: 500, CARD: 9000},), MISSING),     # on both cards
], ids=['255 MB', '256 MB', 'no figure for its card', 'right later', 'nothing later', 'both cards'])
def test_a_render_that_is_over_before_its_file_was_seen(samples, verdict):
    """#812: a still or a sound render ends before a sample can count; its memory on another card is no missing proof."""
    proof, stops = judged(*samples, window=False)
    assert proof.verdict() == verdict and not any(stops)
    assert ('0000:03:00.0' in proof.early) is (samples[0] is BAD or verdict == WRONG)


def shown(*figures, other=4):
    return [{FIRST: other, CARD: held} for held in figures]


@pytest.mark.parametrize('is_render', [True, False])
@pytest.mark.parametrize('samples, verdict', [
    (shown(110, 139, 231, 238), RIGHT),             # a good render of 8 frames, NVIDIA; then 2 GB, never read
    (shown(49, 58, 68, 186, other=0), RIGHT),       # the first seconds on AMD
    (shown(110, 112), MISSING),                     # what is there before anything is loaded: NVIDIA
    (shown(49, 58, 68, other=0), MISSING),          # and AMD
    (shown(128), RIGHT),
    (shown(127), MISSING),
    ([{FIRST: None, CARD: 238}], RIGHT),            # as for a right sample: unknown is no other card
    (shown(None), MISSING),
    ([], MISSING),
    (shown(238, 20), RIGHT),                        # given back while it ends
], ids=['nvidia', 'amd', 'nvidia, too early', 'amd, too early', '128 MB', '127 MB', 'other unknown', 'own unknown',
        'no sample', 'given back'])
def test_a_start_that_was_over_before_a_right_sample(samples, verdict, is_render):
    """#824: a very short start is proven by the memory of its beginning, but only at its end."""
    proof, stops = judged(*samples, is_render=is_render, window=False)
    assert proof.verdict() == verdict and not any(stops) and not proof.right


@pytest.mark.parametrize('sample, verdict', [
    ({FIRST: 33, CARD: 4}, MISSING),
    ({FIRST: 238, CARD: 238}, MISSING),             # on both cards
    ({FIRST: 300, CARD: 300}, MISSING),
    ({FIRST: 256, CARD: 4}, WRONG),                 # #812
], ids=['a little elsewhere', 'both cards', 'much on both cards', 'elsewhere'])
@pytest.mark.parametrize('first', [True, False])
def test_memory_on_another_card_leaves_no_weak_proof(sample, verdict, first):
    """#824: whichever came first; only a right sample outweighs what a render showed before its first file."""
    samples = [sample, {FIRST: 4, CARD: 238}]
    proof, stops = judged(*(samples if first else reversed(samples)), window=False)
    assert proof.verdict() == verdict and not any(stops)


def test_a_weak_sample_after_the_end_of_the_editor_is_none():
    """#824: a start whose samples all came too late has no proof."""
    assert judged({FIRST: 4, CARD: 238}, running=False)[0].verdict() == MISSING


@pytest.mark.parametrize('sample', [GOOD, BAD])
def test_a_sample_after_the_editor_ended_does_not_count(sample):
    """UL-CARD-6: an ended process holds nothing."""
    assert judged(sample, running=False)[0].verdict() == MISSING


@pytest.mark.parametrize('log, memory, proof', [
    (True, RIGHT, 'log+memory'), (False, RIGHT, 'missing'), (True, MISSING, 'missing')])
def test_the_summary_needs_both_proofs(log, memory, proof):
    """UL-CARD-6: no proof, no accepted result."""
    assert card_proof.summary(CARD, log, memory) == {'card_key': CARD, 'card_proof': proof}
