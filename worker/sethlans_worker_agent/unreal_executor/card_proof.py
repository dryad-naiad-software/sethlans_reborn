# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Proof that a running Unreal is on its card, by the graphics memory it holds there (UL-CARD-6).

Unreal's log never gives a PCI address, so it cannot tell two identical cards
apart. The driver can: the memory of the start's processes is known per card
address (``gpu_memory.process_use``). ``MemoryProof`` judges the samples of one
start (``add``) and gives its ``verdict``; a sample is what
``gpu_memory.process_use.of_pids`` makes of one whole reading, not cut to the
job's card:

* **right**: at least ``HELD_MB`` on the chosen card and at most ``OTHER_MB`` on
  every other card whose figure is known. A process on an NVIDIA card also
  shows about 4 MB on the machine's first card;
* **wrong**: more than ``OTHER_MB`` on another card;
* anything else says nothing: a start that has not loaded its scene yet, one
  that gives its memory back while it ends, a card without a figure (unknown is
  never 0). It is neither proof nor mismatch.

A render's right sample counts at any time, because a sound render or one of a
single frame writes its only file at the very end. A wrong one counts from the
first output file on (``window``), and is then a mismatch at once, also after a
right one. Before that it never ends the render, and one right sample at any
time outweighs it; but a render can be over before its file was seen (#812), so
without any right sample it is a mismatch too, if it showed at least ``HELD_MB``
on the other card and less than that on the chosen one. A warm-up has no output
file: all its samples count, and its **last** right or wrong one decides at its
end. A sample taken after the editor ended (``running`` false) never counts: an ended process
holds 0. One reading is judged once, at its first sight.

A very short start can be over before a right sample was taken (#824). So at the
end, and only without any right or wrong sample, one that showed at least
``STARTED_MB`` on the chosen card is enough, if none at all showed more than
``OTHER_MB`` on another card. On a card it does not render on, Unreal was seen
with 4 MB (NVIDIA) and 0 (AMD). On its own, 110 to 112 MB (NVIDIA) and 49 to
68 MB (AMD) are there in the first seconds, before it loads anything for the
render; the next steps seen were about 139 and 186 MB. Such a sample never
outweighs one that showed another card. A memory test needs a right sample of
every start all the same (``pilot_proof``): its peak decides which cards later
renders may use.

Anything else by the end is ``MISSING``, and the result is not accepted: no
proof, no result.
"""
from typing import Dict, Mapping, Optional

from sethlans_worker_agent.cards.identity import key_address

HELD_MB = 256   # far below any render
STARTED_MB = 128    # Unreal has begun to load for its render: four times OTHER_MB
OTHER_MB = 32

RIGHT, WRONG, MISSING = 'right', 'wrong', 'missing'
PROOF_LOG_AND_MEMORY = 'log+memory'  # card_proof of an accepted result
PROOF_MISSING = 'missing'


class MemoryProof:
    """The samples of one start on the card ``key``; used by the thread that watches the start."""

    def __init__(self, key: str, is_render: bool):
        self.key, self.is_render = key, is_render
        self.problem = ''                 # what a wrong sample showed
        self.early = ''                   # what one before a render's first file showed; counts without a right one
        self.held_mb: Optional[int] = None    # the most a counted sample showed on the card
        self._address = key_address(key)
        self._last_at: Optional[float] = None
        self._right = False
        self._started = False             # a sample showed STARTED_MB on the card; counts only at the end
        self._seen_elsewhere = False      # one of any kind showed more than OTHER_MB on another card

    @property
    def right(self) -> bool:
        """The last sample that said something was right."""
        return self._right

    def add(self, vram_mb: Optional[Mapping[str, Optional[int]]], taken_at: float, *, running: bool,
            window: bool) -> bool:
        """One sample: card key -> MiB of the start's processes, ``None`` where unknown (``ProcessUse.vram_mb``).

        ``running``: the editor had not ended at ``taken_at``; ``window``: the render has written its first
        output file. True when a render is on another card: end it.
        """
        seen_before, self._last_at = taken_at == self._last_at, taken_at
        if vram_mb is None or not running or seen_before or (self.is_render and self.problem):
            return False
        by_address = {key_address(key): used for key, used in vram_mb.items() if used is not None}
        by_address.pop(None, None)  # no address, so no card to compare with
        held = by_address.pop(self._address, None)
        most = max(by_address.values(), default=0)
        self._seen_elsewhere |= most > OTHER_MB
        self._started |= (held or 0) >= STARTED_MB
        if self.is_render and not window and most > OTHER_MB:
            if most >= HELD_MB and (held or 0) < HELD_MB:  # not when it is on both cards
                self.early = self._elsewhere(by_address)
            return False
        if held is not None:
            self.held_mb = max(self.held_mb or 0, held)
        self._judge(held, by_address)
        return self.is_render and bool(self.problem)

    @staticmethod
    def _elsewhere(others: Dict) -> str:
        address, most = max(others.items(), key=lambda item: item[1])
        return (f"unknown ({most} MB of its graphics memory are on the card "
                f"{'{:04x}:{:02x}:{:02x}.{:x}'.format(*address)})")

    def _judge(self, held: Optional[int], others: Dict) -> None:
        if max(others.values(), default=0) > OTHER_MB:
            self.problem = self._elsewhere(others)
            self._right = False
        elif held is not None and held >= HELD_MB:
            self._right, self.problem = True, ''

    def verdict(self) -> str:
        """``RIGHT``, ``WRONG`` or ``MISSING``; final once the start has ended."""
        if self.problem or (self.early and not self._right):
            return WRONG
        return RIGHT if self._right or (self._started and not self._seen_elsewhere) else MISSING


def summary(key: str, log_proven: bool, memory: str) -> Dict[str, str]:
    """The summary and memory report values of one start: ``card_key`` and ``card_proof``."""
    whole = log_proven and memory == RIGHT
    return {'card_key': key, 'card_proof': PROOF_LOG_AND_MEMORY if whole else PROOF_MISSING}
