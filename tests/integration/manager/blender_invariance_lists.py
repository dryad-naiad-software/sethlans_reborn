# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
The Blender API snapshot without what these answers no longer carry (#889): ``last_output``, up to 64 KB a job, which
nobody read in the admin's job list or a worker poll, and which a worker may write but not read.
"""

TO_A_WORKER = ('claim_success', 'worker_status_patch')


def without_unread_output(captures):
    """The snapshot's captures without ``last_output`` in the lists of jobs and in the answers to a worker (#889)."""
    changed = dict(captures)
    for name, entry in captures.items():
        body = entry['body']
        if name == 'admin_job_list':
            body = [_without_output(job) for job in body]
        elif name in TO_A_WORKER:
            body = _without_output(body)
        elif entry.get('compare') == 'set-by-name':  # a poll that found jobs, by name
            body = {key: _without_output(job) for key, job in body.items()}
        changed[name] = {**entry, 'body': body}
    return changed


def _without_output(job):
    return {key: value for key, value in job.items() if key != 'last_output'}
