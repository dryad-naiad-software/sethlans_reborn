# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
The Blender API snapshot without what lists of jobs no longer carry (#889): ``last_output``, up to 64 KB a job,
which nobody read in the admin's job list or a worker poll.
"""


def without_list_output(captures):
    """The snapshot's captures without ``last_output`` in the admin's job list and the worker polls (#889)."""
    changed = dict(captures)
    for name, entry in captures.items():
        if name == 'admin_job_list':
            changed[name] = {**entry, 'body': [_without_output(job) for job in entry['body']]}
        elif entry.get('compare') == 'set-by-name':  # a poll that found jobs, by name
            changed[name] = {**entry, 'body': {key: _without_output(job) for key, job in entry['body'].items()}}
    return changed


def _without_output(job):
    return {key: value for key, value in job.items() if key != 'last_output'}
