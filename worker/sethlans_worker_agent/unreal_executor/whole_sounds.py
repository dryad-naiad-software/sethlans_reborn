# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
What a sound job says about sounds that may start late (#844).

``read(data)`` checks the prep result's ``whole_sounds``
(``ue_scripts/sethlans_whole_sounds.py``), which a UE process running project
code wrote, so it is **untrusted**: exactly the keys below, numbers from 0 to
``MAX_NUMBER``, the first ``MAX_NAMED`` of the ``left_count`` sounds, each with a
known word for the reason. Anything else raises ``JobFailure``. A sound that
could not be prepared never fails the job; ``note`` puts one warning for
all of them into the job's summary.

``note_late`` warns about the sounds that Unreal itself reported as not
loaded in time during the render (``wav_check.scan_log``). With every sound
prepared there is none, so such a line means a sound that was not found.
A sound the first warning named is not named again.
"""
from dataclasses import dataclass
from typing import Iterable, Optional, Tuple

from sethlans_worker_agent.unreal_executor import queue_prep
from sethlans_worker_agent.unreal_executor.outcomes import JobFailure

KEYS = frozenset({'changed', 'left', 'left_count', 'incomplete', 'seconds'})
REASONS = frozenset({'outside', 'time', 'disk', 'copy', 'load', 'set', 'save'})
MAX_NAMED = 20
MAX_NUMBER = 1_000_000
SHOWN, NAME_CHARS = 5, 60
NOT_PREPARED = ("Sethlans could not prepare {sounds}, so {they} may start about 0.1 to 0.15 seconds late if {they} "
                "{begin} in the middle of the sound: {names}.")
INCOMPLETE = "Sethlans could not look through everything this project uses for its sounds, so some may start slightly late."
LATE = "{sounds} may start about 0.1 to 0.15 seconds late, because Unreal had not loaded {them} in time: {names}."


@dataclass(frozen=True)
class WholeSounds:
    changed: int
    left: Tuple[Tuple[str, str], ...]   # (asset name, reason)
    left_count: int
    incomplete: bool
    seconds: float


def _count(value) -> bool:
    return isinstance(value, int) and not isinstance(value, bool) and 0 <= value <= MAX_NUMBER


def _left(rows) -> Optional[Tuple[Tuple[str, str], ...]]:
    if not isinstance(rows, list) or len(rows) > MAX_NAMED:
        return None
    if not all(isinstance(row, list) and len(row) == 2 and all(isinstance(item, str) for item in row)
               and row[1] in REASONS for row in rows):
        return None
    return tuple((name_of(row[0]), row[1]) for row in rows)


def name_of(package: str) -> str:
    return queue_prep.sanitize(package.rsplit('/', 1)[-1], NAME_CHARS)


def read(data: Optional[dict]) -> WholeSounds:
    raw = (data or {}).get('whole_sounds')
    if isinstance(raw, dict) and set(raw) == KEYS:
        left, seconds = _left(raw['left']), raw['seconds']
        if (left is not None and _count(raw['changed']) and _count(raw['left_count'])
                and len(left) == min(raw['left_count'], MAX_NAMED) and isinstance(raw['incomplete'], bool)
                and isinstance(seconds, (int, float)) and not isinstance(seconds, bool)
                and 0 <= seconds <= MAX_NUMBER):  # refuses NaN too
            return WholeSounds(raw['changed'], left, raw['left_count'], raw['incomplete'], seconds)
    raise JobFailure(str(queue_prep.invalid('whole_sounds')))


def _names(names: Iterable[str], count: int) -> str:
    shown = list(names)[:SHOWN]
    return ', '.join(shown) + (f" and {count - len(shown)} more" if count > len(shown) else '')


def _sounds(count: int) -> str:
    return "1 sound" if count == 1 else f"{count} sounds"


def note(found: WholeSounds, summary) -> None:
    summary.update({'whole_sounds': found.changed, 'whole_sounds_left': found.left_count,
                    'whole_sounds_incomplete': found.incomplete, 'whole_sounds_s': found.seconds})
    if found.left:
        summary.set('whole_sounds_reasons', ','.join(sorted({reason for _name, reason in found.left})))
        one = found.left_count == 1
        summary.warn(NOT_PREPARED.format(sounds=_sounds(found.left_count), they='it' if one else 'they',
                                         begin='begins' if one else 'begin',
                                         names=_names((name for name, _reason in found.left), found.left_count)))
    if found.incomplete:
        summary.warn(INCOMPLETE)


def note_late(late: Iterable[str], found: Optional[WholeSounds], summary) -> None:
    """``late``: the names in Unreal's log. A render that is repeated reports them again; the warning comes once."""
    known = {name for name, _reason in found.left} if found is not None else set()
    names = [name for name in dict.fromkeys(name_of(name) for name in late)]
    summary.set('late_sounds', len(names))
    new = [name for name in names if name not in known]
    if new:
        text = LATE.format(sounds=_sounds(len(new)), them='it' if len(new) == 1 else 'them', names=_names(new, len(new)))
        if text not in summary.warnings():
            summary.warn(text)
