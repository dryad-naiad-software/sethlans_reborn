# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Where a job's ``output_file_pattern`` may point (UR-SC-1).

A pattern is a place inside the job's own output folder, so the manager
refuses one that holds ``:`` (a drive or a network scheme), ``\\`` or ``..``,
or that starts with a single ``/`` or with ``///`` (an absolute path). A
leading ``//`` (Blender's relative start) and plain relative patterns are
fine. The worker also writes only inside ``<output>/<job id>/``, whatever the
pattern says.
"""
from rest_framework import serializers

OUTPUT_PATTERN_REFUSED = (
    "The output file pattern may not hold ':', a backslash or '..', or start with a single '/'; "
    "use a relative pattern such as '//render/frame_####.png'."
)
_REFUSED_PARTS = ('\\', ':', '..')


def _absolute(pattern):
    return pattern.startswith('///') or (pattern.startswith('/') and not pattern.startswith('//'))


def validate_output_pattern_location(data):
    """Refuse (400, under ``output_file_pattern``) a pattern that leaves the job's folder.

    Runs on create and on every update that carries the pattern.
    """
    pattern = data.get('output_file_pattern')
    if isinstance(pattern, str) and (_absolute(pattern) or any(part in pattern for part in _REFUSED_PARTS)):
        raise serializers.ValidationError({'output_file_pattern': [OUTPUT_PATTERN_REFUSED]})
