# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
``ffmpeg -version`` execution and major-version parsing.

All subprocess invocations use ``shell=False`` and pass the binary
path as a single argv element.  No string formatting into a command
line.  No ``shell=True``.

A run that only hits its time limit is not a broken binary (issue
#411): the first start of a freshly downloaded binary can be slow
while the operating system scans it (macOS checks every new
executable, Windows Defender scans it on first run), and a busy
machine can be slow to start any program.  So a time-out is retried
with a longer limit (``VERIFY_ATTEMPT_TIMEOUTS``), and only when
every attempt timed out does the caller see ``VerifyTimedOutError``,
which it reports as a time-out, never as a broken binary.  A real
failure (missing file, non-zero exit, unreadable version) is never
retried.
"""

from __future__ import annotations

import logging
import re
import subprocess
from pathlib import Path
from typing import Callable, Optional, Sequence, Union

from shared.outside_env import outside_env

logger = logging.getLogger(__name__)

# Per-attempt limits, in seconds, for ``ffmpeg -version`` (issue #411).
# A healthy run takes well under a second.  15 s covers a busy
# Windows/Linux machine; 30 s and 60 s cover the first run of a new
# binary while macOS (or an antivirus) scans it, which on a slow
# machine has been seen to pass 10 s.
#
# The limits apply per call: one ``verify_runs`` or one
# ``parse_major_version`` call takes up to about 105 s.  One boot
# check can make several calls.  The override and PATH checks call
# both, and a PATH binary that times out falls through to the bundled
# copy, which is checked again (or downloaded and checked).  So the
# worst case is about five minutes, plus any download time, before
# the FFmpeg part is published.  Only video builds wait meanwhile:
# they stay PENDING; nothing else waits on this check.
VERIFY_ATTEMPT_TIMEOUTS: tuple[float, ...] = (15.0, 30.0, 60.0)

Runner = Callable[..., "subprocess.CompletedProcess"]

# Closed-vocabulary ``Status.error`` for a part whose verification only
# timed out (issue #411); a broken binary is ``verify_runs_failed``.
VERIFY_TIMED_OUT_ERROR = "verify_runs_timed_out"

# Matches ``ffmpeg version 8.1`` and ``ffmpeg version N-99999-...``
# style version strings.  Anchored on the ``ffmpeg version`` prefix to
# reject the ``avlib`` lines further down the output.
_VERSION_RE = re.compile(r"^ffmpeg\s+version\s+n?(\d+)\.", re.IGNORECASE)


class VerifyTimedOutError(Exception):
    """Every attempt at ``<binary> -version`` ran past its time limit."""


def _run_version(
    path_str: str, *, runner: Optional[Runner],
    timeouts: Optional[Sequence[float]], text: bool,
) -> "subprocess.CompletedProcess":
    """Run ``<path_str> -version``, retrying only on a time-out.

    ``runner`` defaults to ``subprocess.run`` and ``timeouts`` to
    ``VERIFY_ATTEMPT_TIMEOUTS``, both looked up at call time so tests
    can inject either.  ``subprocess.run`` kills the child when a limit
    passes.  ``FileNotFoundError`` / ``OSError`` propagate at once.
    FFmpeg gets the environment without our bundle's libraries (#831).
    """
    run = runner if runner is not None else subprocess.run
    limits = tuple(timeouts if timeouts is not None else VERIFY_ATTEMPT_TIMEOUTS)
    if not limits:
        raise ValueError("at least one verify time limit is needed")
    for attempt, limit in enumerate(limits, start=1):
        try:
            return run(
                [path_str, "-version"],
                capture_output=True,
                timeout=limit,
                shell=False,
                text=text,
                env=outside_env(),
            )
        except subprocess.TimeoutExpired:
            logger.warning(
                "verify_runs: %s did not answer within %g s "
                "(attempt %d of %d)", path_str, limit, attempt, len(limits),
            )
    logger.error(
        "verify_runs: %s timed out on all %d attempts (%g s in all); "
        "the binary was not shown to be broken", path_str, len(limits),
        sum(limits),
    )
    raise VerifyTimedOutError(
        f"ffmpeg -version timed out {len(limits)} times",
    )


def verify_runs(
    binary_path: Union[str, Path], *, runner: Optional[Runner] = None,
    timeouts: Optional[Sequence[float]] = None,
) -> bool:
    """Return ``True`` iff ``<binary_path> -version`` exits 0.

    Returns ``False`` at once for a real failure (missing file,
    ``OSError``, non-zero exit).  Raises ``VerifyTimedOutError`` when
    every attempt only timed out (issue #411); callers report that as
    ``verify_runs_timed_out``, not as a broken binary.  Detailed
    diagnostics go to the manager log.
    """
    path_str = str(binary_path)
    try:
        result = _run_version(
            path_str, runner=runner, timeouts=timeouts, text=False,
        )
    except FileNotFoundError:
        logger.error("verify_runs: %s does not exist", path_str)
        return False
    except OSError:
        logger.exception("verify_runs: OSError invoking %s", path_str)
        return False
    if result.returncode != 0:
        logger.error(
            "verify_runs: %s exited %d", path_str, result.returncode,
        )
        return False
    return True


def parse_major_version(
    binary_path: Union[str, Path], *, runner: Optional[Runner] = None,
    timeouts: Optional[Sequence[float]] = None,
) -> Optional[int]:
    """Run ``<binary_path> -version`` and return the parsed major int.

    Returns ``None`` if the subprocess fails or the output cannot be
    parsed.  Raises ``VerifyTimedOutError`` when every attempt timed
    out, like ``verify_runs``.  Used in tandem with ``verify_runs`` to
    enforce the ``>= 8`` version gate.
    """
    path_str = str(binary_path)
    try:
        result = _run_version(
            path_str, runner=runner, timeouts=timeouts, text=True,
        )
    except OSError:  # includes FileNotFoundError
        return None
    if result.returncode != 0:
        return None
    first_line = (result.stdout or "").splitlines()[0:1]
    if not first_line:
        return None
    match = _VERSION_RE.match(first_line[0])
    if not match:
        return None
    try:
        return int(match.group(1))
    except (TypeError, ValueError):
        return None
