# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
The state of a render as a project card shows it (#859): plain values in, one ``RenderState`` out.

An animation, a tiled job and an Unreal sequence version keep the state of their own row
(``parent_status_rules``, ``sequence_status_rules``); their render jobs only say whether something
runs, waits or is paused.
"""

from dataclasses import dataclass

from ..constants_project_cards import RenderState

_OPEN = ('QUEUED', 'RENDERING', 'DISCOVERING')


@dataclass(frozen=True)
class Pieces:
    """Counts of a render's pieces: ``ready`` ones wait, ``held`` ones are paused themselves.

    ``sound_runs`` and ``sound_waits`` count the sound jobs of an Unreal sequence, which are no pieces.
    """

    running: int = 0
    ready: int = 0
    held: int = 0
    done: int = 0
    failed: int = 0
    canceled: int = 0
    sound_runs: int = 0
    sound_waits: int = 0

    @property
    def total(self):
        return self.running + self.ready + self.held + self.done + self.failed + self.canceled


def _open_state(status, pieces, held_back):
    if pieces.running:
        return RenderState.RENDERING
    if status == 'RENDERING' and not pieces.ready and not pieces.held:
        # Every piece has ended: tiles are joined or the sound is made.
        sound_held = held_back and pieces.sound_waits and not pieces.sound_runs
        return RenderState.PAUSED if sound_held else RenderState.ASSEMBLING
    if held_back or (pieces.held and not pieces.ready):
        return RenderState.PAUSED
    return RenderState.RENDERING if status == 'RENDERING' else RenderState.WAITING


def render_state(status, pieces, held_back=False, video_open=False):
    """The state of a render whose own row has ``status``.

    Args:
        held_back: the project or the whole queue is paused, or the version is on hold (#785).
        video_open: a video of the finished animation is waiting or being built.
    """
    if status in _OPEN:
        return _open_state(status, pieces, held_back)
    if status == 'ASSEMBLING' or (video_open and status == 'DONE'):
        return RenderState.ASSEMBLING
    if status == 'DONE':
        return RenderState.DONE
    if status == 'CANCELED' or (pieces.canceled and not pieces.failed):
        return RenderState.CANCELED  # also one whose pieces were canceled one by one
    return RenderState.FAILED
