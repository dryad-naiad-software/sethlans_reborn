# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
One sound run's record and its warnings (Unreal sequence rendering
FR-SA-11).  Pure functions, no database access.

The correction a run's cuts use (``applied_samples``, positive = the sound
leads the picture):

* ``measured`` -- the run's measured ``offset_samples``;
* otherwise the preset's override (``Project.unreal_sound_offsets``, copied
  to the submission as ``sound_offset_ms`` for its preset and rate), as
  ``round(ms * rate / 1000)``, when one is set within +-10,000 ms
  (``override``), added to the known lead below;
* otherwise the known lead alone (``known_lead``), or 0 (``none``).

The known lead (``known_lead_samples``, #854) is what Unreal itself takes
away: the first 7 frames of the sound of a Movie Render Graph run with
lead-in. A run without it (the first part of a video) needs no such
correction, so the override of a preset is one number for every part.

A run that is not ``measured`` gets the warning naming its shots, the
status, the reason and the correction used.  A ``measured`` run whose
confident shots lie more than 64 samples from its offset gets the
disagreement warning naming them.  Both rules are
``shared.unreal.sound_result``'s (``applied_offset``,
``disagreeing_shots``), the ones the worker uses; shots are reported by
index and named from the run's shots.  The worker's text is untrusted: it is
cleaned of control characters and NUL, and every warning is capped.

The audio job's own warnings (the sound export's among them, #284) come
from the ``summary`` form field, the worker's summary text: one
``[sethlans-unreal] key=value`` line per key, each warning a ``warning=``
line (``unreal_executor/summary.py``; the worker replaces control
characters in a value, so a warning never spans lines).  Only those lines
are read, at most 64 distinct ones, each cleaned and cut to 512 characters;
at most 16 of them follow the run's offset warnings, so one run cannot push
the version's other warnings off, and the text is never interpreted.
"""

from shared.unreal.shots_result import MAX_WARNINGS as SUMMARY_WARNINGS_MAX
from shared.unreal.shots_result import WARNING_MAX_CHARS as SUMMARY_WARNING_CHARS
from shared.unreal.shots_result import clean_text
from shared.unreal.sound_result import LATENCY_FRAMES, MEASURED, applied_offset, disagreeing_shots

from ..constants_sequence import SOUND_APPLIED_SOURCES, SOUND_OFFSET_MS_MAX

WARNING_MAX_CHARS = 1000
NAMES_MAX = 16
SUMMARY_WARNING = '[sethlans-unreal] warning='
SUMMARY_WARNINGS_PER_RUN = 16      # the summary's share of a run's warnings on the version
APPLIED_MEASURED, APPLIED_OVERRIDE, APPLIED_KNOWN_LEAD, APPLIED_NONE = SOUND_APPLIED_SOURCES

NOT_LINED_UP = "Sound for shots {first}–{last} could not be lined up automatically ({status}: {reason}); "
NO_CORRECTION = "no correction was applied. Set a sound offset for preset {preset} to correct it."
OVERRIDE_USED = "the preset's sound offset of {ms} ms was applied."
LEAD_USED = (
    "it was moved {ms} ms later, because Unreal leaves out the first {frames} frames of this part's sound. ")
OVERRIDE_ADDED = "The preset's sound offset of {ms} ms was added. "
MAY_REMAIN = (
    "Sounds may still start up to about one frame late, on a very busy computer two. To correct that, set a sound "
    "offset for preset {preset}; a negative number moves the sound earlier.")
DISAGREEING = "Sound offset: shots {names} differ from the run's offset by up to {ms} ms; check the sound there."
SILENT = "The sound render is silent."


def override_ms(value):
    """The submission's ``sound_offset_ms`` when it is a usable override, else ``None`` (within its bounds)."""
    if isinstance(value, int) and not isinstance(value, bool) and abs(value) <= SOUND_OFFSET_MS_MAX:
        return value
    return None


def applied(offset, rate, override, lead=0):
    """``(applied_samples, applied_source)`` for a checked ``offset`` object; ``lead``: the run's known lead."""
    return applied_offset(offset, override_ms(override), rate, lead)


def _cap(text):
    return clean_text(text)[:WARNING_MAX_CHARS]


def _disagreement(offset, rate, run_names):
    shots = disagreeing_shots(offset)
    if not shots:
        return []
    lags = {row['shot']: row['lag_samples'] for row in offset['shots']}
    worst = max(abs(lags[shot] - offset['offset_samples']) for shot in shots)
    listed = ', '.join(run_names.get(shot, f'#{shot}') for shot in shots[:NAMES_MAX])
    return [_cap(DISAGREEING.format(names=listed, ms=round(worst * 1000 / rate)))]


def _correction(rate, source, applied_samples, preset, lead):
    """What was applied to a run that is not ``measured``, and what may remain."""
    own = OVERRIDE_ADDED if lead else OVERRIDE_USED
    override = own.format(ms=round((applied_samples - lead) * 1000 / rate)) if source == APPLIED_OVERRIDE else ''
    if lead:
        moved = LEAD_USED.format(ms=round(lead * 1000 / rate), frames=LATENCY_FRAMES)
        return moved + override + MAY_REMAIN.format(preset=clean_text(preset))
    return override or NO_CORRECTION.format(preset=clean_text(preset))


def run_warnings(offset, rate, source, applied_samples, run_names, preset, lead=0):
    """The warnings of one run; ``run_names`` maps the run's shot indexes to names, in edit order."""
    if offset['status'] == MEASURED:
        return _disagreement(offset, rate, run_names)
    names = list(run_names.values())
    first, last = (names[0], names[-1]) if names else ('?', '?')
    reason = clean_text(offset['reason']).strip() or 'no reason given'
    head = NOT_LINED_UP.format(first=first, last=last, status=offset['status'], reason=reason)
    return [_cap(head + _correction(rate, source, applied_samples, preset, lead))]


def summary_warnings(text):
    """The ``warning=`` lines of the worker's summary ``text``: cleaned, cut, deduplicated, at most 64, in order."""
    found = {}
    for line in (text or '').split('\n'):
        if len(found) >= SUMMARY_WARNINGS_MAX:
            break
        if line.startswith(SUMMARY_WARNING):
            item = clean_text(line[len(SUMMARY_WARNING):]).strip()[:SUMMARY_WARNING_CHARS]
            if item:
                found.setdefault(item)
    return list(found)


def with_summary_warnings(warnings, summary, limit):
    """The run's ``warnings`` first, then at most 16 new ones from the summary; deduplicated, at most ``limit``.

    The summary's share is capped so one run cannot push the version's other warnings off (the cap of 64).
    """
    run = list(dict.fromkeys(warnings))
    extra = [text for text in summary_warnings(summary) if text not in run][:SUMMARY_WARNINGS_PER_RUN]
    return (run + extra)[:limit]


def run_entry(job, offset, rate, override, extra, lead=0):
    """The FR-SA-11 ``sound_runs`` entry of an audio ``job`` (run ``[start, end)`` from ``r0``)."""
    lead = 0 if offset['status'] == MEASURED else lead
    samples, source = applied(offset, rate, override, lead)
    entry = {
        'job': job.pk, 'start': job.start_frame, 'end': job.end_frame + 1,
        'r0': job.start_frame - job.unreal_lead_in_frames, 'rate': rate, 'offset': offset,
        'applied_samples': samples, 'applied_source': source, 'known_lead_samples': lead,
    }
    entry.update(extra)
    return entry


def merged_runs(runs, entry):
    """``sound_runs`` with ``entry`` replacing the one of the same job, ordered by start."""
    kept = [run for run in runs or [] if isinstance(run, dict) and run.get('job') != entry['job']]
    return sorted(kept + [entry], key=lambda run: (run.get('start', 0), run.get('job', 0)))


def merged_warnings(warnings, old_entry, new_warnings, limit):
    """The submission's warnings without the run's earlier ones, then its new ones; deduplicated, capped.

    When the cap is reached the older warnings give way, so a run's sound warning is never lost.
    """
    fresh = list(dict.fromkeys(new_warnings))[:limit]
    stale = set((old_entry or {}).get('warnings') or []) | set(fresh)
    kept = list(dict.fromkeys(w for w in warnings or [] if w not in stale))
    return kept[:limit - len(fresh)] + fresh
