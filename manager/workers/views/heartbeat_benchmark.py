# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
The heartbeat's benchmark hooks (BM-14, BM-19), kept out of ``heartbeat.py``.

* :func:`apply_benchmark_sig` stores the worker's live compute settings
  signature; it is never a 400 (a refused heartbeat would stop
  ``last_seen``).
* :func:`accepted_answer_fields` is what only an accepted worker's answer
  carries: the wanted Blender versions and its benchmark rows and epoch.
"""

from django.db import models

from ..constants_worker import WorkerApproval
from ..models import SupportedBlenderVersion
from ..services import benchmarks
from .heartbeat_validators import validate_settings_sig


def apply_benchmark_sig(worker, data, registration=False):
    """Set the reported ``benchmark_settings_sig`` on the bound row; return the fields to save (BM-19).

    On the registration heartbeat the field is optional (the worker has no profile yet): absent keeps
    the stored value and logs nothing.  Anywhere else a missing or malformed value is stored blank,
    with a WARNING, and a blank value makes no benchmark row current.
    """
    if registration and 'benchmark_settings_sig' not in data:
        return []
    worker.benchmark_settings_sig = validate_settings_sig(data.get('benchmark_settings_sig'))
    return ['benchmark_settings_sig']


def accepted_answer_fields(worker):
    """The answer fields only an accepted worker gets (#496, BM-14); a pending worker gets none."""
    if worker.approval != WorkerApproval.ACCEPTED:
        return {}
    versions = SupportedBlenderVersion.objects.values('series', version=models.F('resolved_version'))
    return {'required_blender_versions': list(versions), **benchmarks.answer_fields(worker)}
