# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Limits of the scene reader (Blender scenes SC-RD-3, SC-RD-5).

``ReaderLimits`` holds every byte, count and time bound. Tests build
lowered copies with ``dataclasses.replace``. ``Deadline`` checks the wall
time with an injectable clock: on every block, every 1 MiB read or
skipped, every DNA struct and every external path.

Kept memory is bounded in two pots that together make the 64 MiB kept
total: the scenes' ``DATA`` runs (``runs_total``, at most ``run_bytes``
per run) and every other kept prefix (``kept_total``), so a long scene
run cannot push out the object and external-file prefixes after it. Each
kept block also costs ``block_overhead`` bytes, so many tiny blocks are
bounded too. ``DNA1`` has its own caps (``dna_*``).

The sequencer walk (SC-RD-11) has its own caps: ``max_strips`` strips per
file, ``strip_elements`` element names per image strip,
``strip_element_reads`` element reads per file and ``meta_depth`` nested
meta strips. ``STRIP_STRIDE_MAX`` bounds the ``StripElem`` stride taken
from the file's DNA, and ``MAX_MISSES`` the reads past a kept prefix that
``sdna.Accessor`` records. The values marked [Proposed] are the spec's
proposed values (chunk 1b).
"""
import time
from dataclasses import dataclass
from typing import Callable

from shared.archive_rules.limits import SCENE_MAX_UNCOMPRESSED
from shared.blend_reader.errors import BlendReadError

KIB = 1024
MIB = 1024 * KIB

STRIP_STRIDE_MAX = 4 * KIB  # [Proposed] the largest StripElem stride accepted (SC-RD-11, F3)
MAX_MISSES = 1_000          # [Proposed] reads past a kept prefix recorded by name; the rest are counted

READ_SECONDS = 120  # the one read time limit: the child's deadline, the parent's kill and the message
TIMEOUT_MESSAGE = f"reading the scene took longer than {READ_SECONDS} s"
JOB_MEMORY_LIMIT = 1024 * MIB  # Windows: the parent's Job ProcessMemoryLimit; the child refuses to read without it


@dataclass(frozen=True)
class ReaderLimits:
    max_decompressed: int = SCENE_MAX_UNCOMPRESSED
    max_blocks: int = 5_000_000
    dna_bytes: int = 16 * MIB
    dna_names: int = 100_000          # names and types, each (Blender 5.0: about 5,300 names)
    dna_name_chars: int = KIB
    dna_fields: int = 200_000         # field references over all structs (Blender 5.0: about 9,700)
    glob_bytes: int = 64 * KIB
    scene_bytes: int = MIB
    max_scenes: int = 1_000
    data_bytes: int = MIB
    run_bytes: int = 4 * MIB          # one scene's DATA run
    runs_total: int = 16 * MIB        # all scenes' DATA runs
    object_bytes: int = KIB
    external_bytes: int = 4 * KIB
    kept_total: int = 48 * MIB        # every other kept prefix
    block_overhead: int = 256         # charged per kept block
    list_steps: int = 10_000
    pattern_checks: int = 1_000_000   # tile-name comparisons in resolve_external
    max_strips: int = 10_000          # [Proposed] sequencer strips walked per file, all scenes and metas
    strip_elements: int = 4_096       # [Proposed] element names read per image strip
    strip_element_reads: int = 65_536  # [Proposed] element reads per file
    meta_depth: int = 32              # [Proposed] nested meta strips
    seconds: float = float(READ_SECONDS)


class Deadline:
    """Raises ``BlendReadError`` once ``seconds`` have passed on ``clock``."""

    def __init__(self, seconds: float, clock: Callable[[], float] = time.monotonic):
        self._clock = clock
        self._end = clock() + seconds

    def check(self) -> None:
        if self._clock() > self._end:
            raise BlendReadError(TIMEOUT_MESSAGE)


NO_DEADLINE = Deadline(float('inf'))
