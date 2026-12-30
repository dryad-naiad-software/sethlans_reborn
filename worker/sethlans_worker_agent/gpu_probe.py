# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Asks one Blender which GPUs Cycles can use (``utils/detect_gpus.py``).

``detect(executable)`` returns the raw device list, one record per device and
backend, or raises ``GpuDetectionError`` when that Blender gave no usable
answer. An empty list is an answer: Blender ran and found no GPU. Used by the
first detection (``hardware_detection``) and by the periodic card check
(``capacity.drift``); which Blender is asked, and what a failure means, is
theirs. What Blender wrote goes to the log here (``blender_output``, #827).
Any other exception is a bug, not a detection result, and propagates.
"""
import json
import logging
import os
import subprocess

from sethlans_worker_agent import blender_output, blender_process, env_cleanup

logger = logging.getLogger(__name__)

TIMEOUT_SECONDS = 90
_SCRIPT = os.path.join(os.path.dirname(__file__), 'utils', 'detect_gpus.py')
_FIELDS = {'index': int, 'name': str, 'type': str, 'id': str}  # what detect_gpus.py writes for each device


class GpuDetectionError(Exception):
    """This Blender did not start, did not finish, or printed no usable device list."""


def _failed(reason, output):
    """The error for ``reason``, after logging what Blender wrote (``output``: a result or an exception with it)."""
    blender_output.log_failure(reason, output.stdout, output.stderr)
    return GpuDetectionError(reason)


def _run(executable):
    """Run the detection script in ``executable``; its completed process."""
    command = [executable, '--background', '--factory-startup', '--disable-autoexec', '--python', _SCRIPT]
    try:
        return blender_process.run(  # Blender's Python writes UTF-8 whatever the locale
            command, capture_output=True, text=True, encoding='utf-8', errors='replace', check=True,
            timeout=TIMEOUT_SECONDS, env=env_cleanup.clean_env_for_blender(),
        )
    except subprocess.TimeoutExpired as exc:
        raise _failed(f'Blender did not finish within {TIMEOUT_SECONDS} s', exc) from exc
    except subprocess.CalledProcessError as exc:
        raise _failed(f'Blender ended with exit code {exc.returncode}', exc) from exc
    except (subprocess.SubprocessError, OSError, ValueError) as exc:  # ValueError: a bad path, undecodable output
        raise GpuDetectionError(f'Blender could not be run: {exc}') from exc


def _parse(result):
    """The first line of the result's ``stdout`` that is a JSON list."""
    error = None
    for line in result.stdout.splitlines():
        line = line.strip()
        if line.startswith('[') and line.endswith(']'):
            try:
                return json.loads(line)
            except ValueError as exc:
                error = exc
    raise _failed('no device list in the output of detect_gpus.py', result) from error


def _is_device(record):
    return isinstance(record, dict) and all(isinstance(record.get(name), kind) for name, kind in _FIELDS.items())


def detect(executable):
    """The raw device records ``executable`` reports (possibly none); ``GpuDetectionError`` on any failure."""
    result = _run(executable)
    logger.debug("detect_gpus.py stdout:\n%s", result.stdout)
    logger.debug("detect_gpus.py stderr:\n%s", result.stderr)
    devices = _parse(result)
    if not all(_is_device(record) for record in devices):
        raise _failed('detect_gpus.py returned an unusable device list', result)
    blender_output.remember(result.stdout, result.stderr)
    return devices
