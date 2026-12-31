# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
How a failed Blender run is reported (#238, #240).

Blender runs the worker's generated settings script with ``--python``. By
default Blender ignores a script that raises or cannot be compiled and
renders anyway, with whatever settings were in place. The worker therefore
passes ``--python-exit-code SETTINGS_SCRIPT_EXIT_CODE`` immediately before
``--python`` (``python_script_args``): a failing settings script stops
Blender before the render with that exit code, and the job fails with a
message naming the failing line and the exception.

The GPU device check (#238) runs before the user settings and leaves
through ``sys.exit(GPU_CHECK_EXIT_CODE)`` (not affected by
``--python-exit-code``) after writing a marker line at column 0. The exit
code decides first: exit ``SETTINGS_SCRIPT_EXIT_CODE`` is always a settings
failure, even when stderr contains the marker (a user's setting value is
echoed in the traceback and could forge it). For every other non-zero code
a stderr line that STARTS with the marker means the GPU check failed
(interpreter shutdown can turn its exit code into another one).

Every detail copied into a job error is made printable: line breaks become
``"; "``, tabs become spaces, and any other non-printable character (ESC,
BEL, bidi controls, lone surrogates) is replaced by its escaped form.

A plain failure names the last line that tells of an error first, because the
pages show and keep only the beginning of a reason (#889). Blender 5 writes its
own errors to the normal output, so that is searched when the error output names
none. The worker cannot know the cause, so it says "last error in its output". Then
comes the end of the error output. Account names and secrets are masked: the owner
of the project reads this text (``job_report`` masks every reason).
"""
import re
from typing import List, Optional

from shared.log_masking import mask

from sethlans_worker_agent.gpu_device_script import GPU_CHECK_MARKER

# Exit code Blender returns when the settings script fails. Distinct from
# gpu_device_script.GPU_CHECK_EXIT_CODE (87); Blender itself exits with 0,
# 1 or a signal-derived code, never with this one.
SETTINGS_SCRIPT_EXIT_CODE = 86

# The scene check (scene_guard_script, UR-SC-4) leaves with this code before the scene is evaluated,
# after one stderr line that starts with the marker and holds the reason.
SCENE_CHECK_EXIT_CODE = 88
SCENE_CHECK_MARKER = 'SETHLANS_SCENE_CHECK_FAILED: '

# Longest detail copied into a job's error message, and longest failing
# source line inside it (so the exception text always fits).
_MAX_DETAIL_CHARS = 1000
_MAX_SOURCE_CHARS = 200
# Of a plain failure: the manager keeps 500 characters with "Failed on 3 machines: " before them, so the error
# line comes first.
_MAX_ERROR_LINE_CHARS = 200
_MAX_END_CHARS = 300
_MAX_LAST_LINES_CHARS = 500  # of a settings script that left no traceback
_LOOKED_AT_CHARS = 64 * 1024  # no more than this of an output is looked at
_NO_ERROR_OUTPUT = 'No STDERR.'
# "Error: ...", "ValueError: ...", "MyException: ...", "| ERROR ..."; not "Compiled without error".
_ERROR_LINE = re.compile(r'(?i)(?<!no )(?<!without )(?:error|exception)\b|\bfatal\b')
# The progress of a render, a place in a traceback, and what Blender says about its memory when it quits after any
# error: none of them names an error.
_NOT_AN_ERROR = re.compile(r'\s*(?:Fra:\d|File "|Error: Not freed memory blocks)')
_TRACEBACK_LINE = re.compile(r'(?m)^[ \t]*(?:Traceback \(most recent call last\):|File ")')
_TRACEBACK_HEAD = 'Traceback (most recent call last):'

# Added to the job error when no OptiX entry matched a job card (FR-CB-4).
OPTIX_MISSING_DETAIL = '0 Blender device entries match OPTIX '
OPTIX_HINT = ("Blender does not offer OptiX for this card; check the graphics driver, "
              "or that this Blender version supports the card.")


def python_script_args(script_path) -> List[str]:
    """Return the Blender arguments that run ``script_path`` and stop on its failure."""
    return ['--python-exit-code', str(SETTINGS_SCRIPT_EXIT_CODE), '--python', str(script_path)]


def _printable(text, limit) -> str:
    """Join lines with "; ", turn tabs into spaces, escape other non-printables, cut to ``limit``."""
    lines = [ln.replace('\t', ' ').strip() for ln in (text or '').splitlines()]
    joined = '; '.join(ln for ln in lines if ln)
    return ''.join(c if c.isprintable() else ascii(c)[1:-1] for c in joined)[:limit]


def _gpu_check_detail(return_code, stderr_text) -> Optional[str]:
    """Return the marker line's detail if this exit is a failed GPU check, else None."""
    if not return_code or return_code == SETTINGS_SCRIPT_EXIT_CODE:
        return None
    for line in (stderr_text or '').splitlines():
        if line.startswith(GPU_CHECK_MARKER):
            return line[len(GPU_CHECK_MARKER):]
    return None


def gpu_check_failure_message(return_code, stderr_text) -> Optional[str]:
    """Return a job error message for a failed device check, else None.

    A failed check is a non-zero exit other than SETTINGS_SCRIPT_EXIT_CODE
    with a stderr line starting with the marker. Without the marker, every
    code (including GPU_CHECK_EXIT_CODE) is a plain failure.
    """
    detail = _gpu_check_detail(return_code, stderr_text)
    if detail is None:
        return None
    message = (
        "GPU device check failed: Blender did not enable the "
        "requested GPU, so the render was stopped before it "
        f"started. {_printable(detail, _MAX_DETAIL_CHARS)}"
    )
    # After the cut, so the hint is never lost to a long detail.
    return f"{message} {OPTIX_HINT}" if detail.lstrip().startswith(OPTIX_MISSING_DETAIL) else message


def _last_lines(lines) -> str:
    return '; '.join(ln.strip() for ln in lines if ln.strip())[-_MAX_LAST_LINES_CHARS:] or _NO_ERROR_OUTPUT


def _error_line(text) -> str:
    """The last line of an output that names an error, masked, else ''."""
    for line in reversed(text.splitlines()):
        if _ERROR_LINE.search(line) and not _NOT_AN_ERROR.match(line):
            return mask(line)
    return ''


def _plain_failure(return_code, stderr_text, error_line) -> str:
    end = _printable(mask(stderr_text), None)
    if len(end) > _MAX_END_CHARS:
        end = '...' + end[3 - _MAX_END_CHARS:]
    if not error_line:
        return f"Blender exited with code {return_code}. Details: {end or _NO_ERROR_OUTPUT}"
    line = _printable(error_line, _MAX_ERROR_LINE_CHARS)
    rest = f" (end of the error output: {end})" if end and end != line else ''
    return f"Blender exited with code {return_code}. Last error in its output: {line}{rest}"


def _settings_failure_text(stderr_text, stdout_text, error_line) -> str:
    """The output with the traceback; without one the error line, else the error output."""
    for text in (stderr_text, stdout_text):
        if _TRACEBACK_LINE.search(text):
            return text
    return error_line or stderr_text


def _is_source_line(line) -> bool:
    """An indented traceback source line (not a ``File`` line or a repeat note)."""
    text = line.strip()
    return (line[:1].isspace() and bool(text) and not text.startswith('File "')
            and not text.startswith('[Previous line repeated'))


def _traceback_tail(stderr_text) -> str:
    """Return the failing source line and the exception from the last traceback.

    Blender prints a normal Python traceback for a failing ``--python``
    script: ``File "...", line 27`` / the indented source line / a caret line /
    ``AttributeError: ...``. A script that cannot be compiled prints the
    ``File`` line, the source line and ``SyntaxError: ...`` without the
    ``Traceback`` header. The source line counts only when it is indented
    and is not itself a ``File "..."`` line (a frame without a source line)
    or a ``[Previous line repeated ...]`` note, and is cut to
    ``_MAX_SOURCE_CHARS`` so the exception always fits. Falls back to the
    last lines of stderr.
    """
    lines = [ln.rstrip() for ln in (stderr_text or '').splitlines()]
    start = max((i for i, ln in enumerate(lines) if ln.strip() == _TRACEBACK_HEAD), default=None)
    if start is None:
        start = max((i for i, ln in enumerate(lines) if ln.lstrip().startswith('File "')), default=None)
    if start is None:
        return _last_lines(lines)
    block = lines[start:]
    code = ''
    for i, ln in enumerate(block[:-1]):
        nxt = block[i + 1]
        if ln.lstrip().startswith('File "') and _is_source_line(nxt):
            code = nxt.strip()
    exception = next((ln for ln in block[1:] if ln and not ln[0].isspace()), '').strip()
    if not code and not exception:
        return _last_lines(lines)
    if len(code) > _MAX_SOURCE_CHARS:
        code = code[:_MAX_SOURCE_CHARS] + '...'
    return '; '.join(part for part in (code and f"Failing line: {code}", exception) if part)


def settings_script_failure_message(return_code, stderr_text) -> Optional[str]:
    """Return the job error message for a failed settings script, else None."""
    if return_code != SETTINGS_SCRIPT_EXIT_CODE:
        return None
    detail = _printable(mask(_traceback_tail(stderr_text)), _MAX_DETAIL_CHARS)
    return (
        "The render settings script failed, so the render was stopped before "
        f"it started. {detail}"
    )


def scene_check_failure_message(return_code, stderr_text) -> Optional[str]:
    """Return the job error message for a scene the guard refused (UR-SC-4: exit code and marker line), else None."""
    if return_code != SCENE_CHECK_EXIT_CODE:
        return None
    for line in (stderr_text or '').splitlines():
        if line.startswith(SCENE_CHECK_MARKER):
            detail = _printable(line[len(SCENE_CHECK_MARKER):], _MAX_DETAIL_CHARS)
            return f"The scene was refused before it rendered. {detail}"
    return None  # without its marker line, a plain failure


def describe_blender_failure(return_code, stderr_text, stdout_text='') -> str:
    """Return the job error message for a non-zero Blender exit.

    The markers of the two checks count only in the error output.
    """
    errors, normal = ((text or '')[-_LOOKED_AT_CHARS:] for text in (stderr_text, stdout_text))
    error_line = _error_line(errors) or _error_line(normal)
    if not error_line and not errors.strip() and _TRACEBACK_LINE.search(normal):
        error_line = mask(_traceback_tail(normal))
    message = (scene_check_failure_message(return_code, stderr_text)
               or gpu_check_failure_message(return_code, stderr_text)
               or settings_script_failure_message(
                   return_code, _settings_failure_text(errors, normal, error_line)))
    if message:
        return message
    return _plain_failure(return_code, errors, error_line)


def request_recheck_if_check_failed(return_code, stderr_text) -> bool:
    """Ask for an immediate GPU list comparison after a failed device check.

    Called from the job thread when Blender exits non-zero. If the exit was
    the GPU device check (same rule as ``gpu_check_failure_message``), the
    card list this worker uses may be stale, so the agent loop is asked to
    compare it with a fresh detection on its next iteration (#239). Only
    sets a threading.Event; the detection itself runs in the agent loop
    thread. Returns True when the request was made.
    """
    if _gpu_check_detail(return_code, stderr_text) is None:
        return False
    from sethlans_worker_agent.capacity import recheck
    recheck.request_gpu_list_recheck()
    return True
