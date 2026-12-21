# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Not a test module. The one table of every route, action and method with its allowed callers (UR-OW-4).

A route that is in the URLconf and not here fails ``test_route_table``; a new route therefore
cannot be added without saying who may call it.  Callers:

* ``ANYONE``: nobody has to sign in;
* ``PERSON``: an admin or an approved user (``roles.is_person``), on the objects the scope shows them;
* ``UNREAL_PERSON``: a person who may send Unreal work (an admin ticks it per user); no route is
  limited to it yet, the name is the column for the routes that will be;
* ``ADMIN``: admins only;
* ``WORKER``: an accepted worker agent's token;
* ``BLENDER`` and ``UNREAL``: the client token of that editor (the plug-in's own scope).
"""

CALLERS = ('anyone', 'person', 'unreal_person', 'admin', 'worker', 'blender', 'unreal')


def _who(text):
    who = frozenset(text.split())
    assert who <= set(CALLERS), who
    return who


def _table(rows):
    table = {}
    for route, methods in rows:
        for method, who in methods.items():
            table[(route, method.upper())] = _who(who)
    return table


_SUB = 'sequence-submissions/<pk>/'

ROUTES = _table([
    ('schema/', {'get': 'anyone'}),
    ('docs/', {'get': 'anyone'}),
    ('stats/', {'get': 'admin'}),
    ('health/', {'get': 'anyone'}),
    ('system/shutdown/', {'post': 'admin'}),
    ('ffmpeg-status/', {'get': 'person worker'}),
    ('auth/csrf/', {'get': 'anyone'}),
    ('auth/login/', {'post': 'anyone'}),
    ('auth/logout/', {'post': 'person'}),
    ('auth/user/', {'get': 'person worker'}),
    ('auth/password/', {'post': 'person'}),
    ('auth/regenerate_enrollment_key/', {'post': 'admin'}),
    ('auth/enrollment_key_notice/', {'get': 'admin', 'post': 'admin'}),
    ('enroll/', {'post': 'anyone'}),
    ('manager-defaults/', {'get': 'worker'}),
    ('manager/summary/', {'get': 'admin'}),
    ('sethlans-share/', {'get': 'person unreal', 'put': 'admin'}),
    ('blender-builds/<version>/<platform>/', {'get': 'worker'}),
    ('blender-builds/<version>/<platform>/archive/', {'get': 'worker'}),
    ('client-pairing/', {'post': 'admin'}),
    ('client-pairing/redeem/', {'post': 'anyone'}),
    ('blender-addon/', {'get': 'admin'}),
    ('unreal-plugin/', {'get': 'admin'}),
    ('unreal-plugin/<series>/<os>/', {'get': 'admin'}),
    # Projects: a person works with their own (UR-DO-1).
    ('projects/', {'get': 'person blender unreal', 'post': 'person blender unreal'}),
    ('projects/<pk>/', {'get': 'person', 'put': 'person', 'patch': 'person', 'delete': 'person'}),
    ('projects/<pk>/cancel_all_jobs/', {'post': 'person'}),
    ('projects/<pk>/pause/', {'post': 'person'}),
    ('projects/<pk>/unpause/', {'post': 'person'}),
    ('projects/<pk>/unreal-measurement/retry/', {'post': 'admin'}),
    # Jobs: a person creates, cancels, requeues, pauses and deletes; PUT and PATCH stay with admins and workers.
    ('jobs/', {'get': 'person worker', 'post': 'person blender'}),
    ('jobs/<pk>/', {'get': 'person worker', 'put': 'admin', 'patch': 'admin worker', 'delete': 'person'}),
    ('jobs/<pk>/cancel/', {'post': 'person'}),
    ('jobs/<pk>/requeue/', {'post': 'person'}),
    ('jobs/<pk>/pause/', {'post': 'person'}),
    ('jobs/<pk>/unpause/', {'post': 'person'}),
    ('jobs/<pk>/priority/', {'post': 'admin'}),
    *[(f'jobs/<pk>/{name}/', {'post': 'worker'}) for name in (
        'claim', 'frames', 'memory-report', 'piece-result', 'pilot-result', 'release', 'shots-result',
        'sound-result', 'upload_output', 'yield-requeue')],
    # Workers' own keep-alive and the admin's worker management.
    ('heartbeat/', {'get': 'admin', 'post': 'worker'}),
    ('heartbeat/benchmark/', {'post': 'worker'}),
    ('heartbeat/<uuid>/', {'delete': 'admin'}),
    *[(f'heartbeat/<uuid>/{name}/', {'post': 'admin'}) for name in (
        'accept', 'disable', 'dismiss-card-alert', 'enable', 'force_reenroll', 'rename', 'rerun-benchmarks',
        'revoke_token')],
    ('heartbeat/<uuid>/card-choice/', {'post': 'admin', 'delete': 'admin'}),
    ('heartbeat/<uuid>/yield-event/', {'post': 'worker'}),
    ('animations/', {'get': 'person', 'post': 'person blender'}),
    ('animations/<pk>/', {'get': 'person', 'put': 'admin', 'patch': 'admin', 'delete': 'person'}),
    ('animations/<pk>/download/', {'get': 'person'}),
    ('animations/<pk>/pause/', {'post': 'person'}),
    ('animations/<pk>/requeue/', {'post': 'person'}),
    ('animations/<pk>/unpause/', {'post': 'person'}),
    ('animations/<pk>/priority/', {'post': 'admin'}),
    ('animation-videos/', {'get': 'person', 'post': 'person'}),
    ('animation-videos/<pk>/', {'get': 'person', 'delete': 'person'}),
    ('animation-videos/<pk>/download/', {'get': 'person'}),
    ('animation-videos/<pk>/retry/', {'post': 'person'}),
    ('assets/', {'get': 'person worker unreal', 'post': 'person blender unreal'}),
    ('assets/<pk>/', {'get': 'person worker', 'put': 'admin', 'patch': 'admin', 'delete': 'person'}),
    ('assets/<pk>/choose-blend/', {'post': 'person'}),
    ('assets/<pk>/read-scene/', {'post': 'person'}),
    ('assets/<pk>/scene/', {'get': 'worker'}),
    ('tiled-jobs/', {'get': 'person', 'post': 'person'}),
    ('tiled-jobs/<pk>/', {'get': 'person', 'put': 'admin', 'patch': 'admin', 'delete': 'person'}),
    ('tiled-jobs/<pk>/pause/', {'post': 'person'}),
    ('tiled-jobs/<pk>/requeue/', {'post': 'person'}),
    ('tiled-jobs/<pk>/unpause/', {'post': 'person'}),
    ('tiled-jobs/<pk>/priority/', {'post': 'admin'}),
    ('queue-settings/', {'get': 'admin'}),
    ('queue-settings/pause/', {'post': 'admin'}),
    ('queue-settings/resume/', {'post': 'admin'}),
    ('supported-versions/', {'get': 'admin worker', 'post': 'admin'}),
    ('supported-versions/available_series/', {'get': 'admin worker'}),
    ('supported-versions/<pk>/', {'get': 'admin worker', 'put': 'admin', 'patch': 'admin', 'delete': 'admin'}),
    # Unreal sequence work: admins only until the Unreal column is built.
    ('sequence-discoveries/', {'get': 'admin', 'post': 'admin'}),
    ('sequence-discoveries/<pk>/', {'get': 'admin'}),
    ('sequence-submissions/', {'get': 'admin', 'post': 'admin unreal'}),
    (_SUB, {'get': 'admin', 'delete': 'admin'}),
    *[(f'{_SUB}{name}/', {'post': 'admin'}) for name in (
        'cancel', 'merge-sound', 'retry-sound', 'retry-video', 'priority')],
    *[(f'{_SUB}{name}/', {'get': 'admin'}) for name in ('download-frames', 'download-sound', 'download-video')],
    *[(f'{_SUB}shots/<index>/{name}/', {'get': 'admin'}) for name in (
        'download-frames', 'download-sound', 'download-video')],
    (f'{_SUB}shots/<index>/rerender/', {'post': 'admin'}),
    ('client-tokens/', {'get': 'admin'}),
    ('client-tokens/me/', {'get': 'blender unreal', 'delete': 'blender unreal'}),
    ('client-tokens/<pk>/', {'delete': 'admin'}),
    ('notifications/', {'get': 'admin'}),
    ('notifications/acknowledge-all/', {'post': 'admin'}),
    ('notifications/clear-all/', {'post': 'admin'}),
    ('notifications/unread-count/', {'get': 'admin'}),
    ('notifications/<pk>/', {'delete': 'admin'}),
    ('notifications/<pk>/acknowledge/', {'post': 'admin'}),
    ('', {'get': 'person worker'}),
    # Outside /api/: rendered files (session only, owner and admins) and the web app.
    ('media/<path>', {'get': 'person'}),
    ('<web-app>', {'get': 'anyone'}),
])
