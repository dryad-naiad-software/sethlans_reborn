# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
``/media/``: rendered files for the project's owner and for admins (UR-OW-6).

Session only, ``GET`` and ``HEAD``. Anonymous callers get 401. The path is
checked before anything is looked up: a ``\\``, ``:`` or NUL, or an empty,
``.`` or ``..`` segment is a 404. A path ``assets/<uuid>/...`` or
``sequences/<uuid>/...`` (a lower-case project uuid) is served to the owner
of that project and to admins; to everybody else it is a 404, exactly as a
file that is not there. Any other path (an old eight-character folder,
``assets/unknown_project/``) is admin-only. The resolved file must lie
under its folder. The check runs before the file's ``Last-Modified`` is
compared, so a 304 is never given to someone who may not read the file.
Answers carry ``Cache-Control: private, no-cache``: a browser revalidates
(#252) and no shared cache keeps the file.

A browser shows the known kinds of picture, video and sound; every other file
is a download (``media_types``).
"""
import re
from pathlib import Path

from django.conf import settings
from django.http import Http404, JsonResponse
from django.views.decorators.http import require_http_methods
from django.views.static import serve as static_serve

from .. import media_types, roles
from ..models import Project
from ..refusals import refusal_response

TOP_FOLDERS = ('assets', 'sequences')
PROJECT_FOLDER_RE = re.compile(r'[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}')
FORBIDDEN_CHARACTERS = ('\\', ':', '\0')
NOT_FOUND = {'detail': 'Not found.'}


def _private(response):
    response['Cache-Control'] = 'private, no-cache'
    return media_types.restrict(response)


def _not_found():
    return _private(JsonResponse(NOT_FOUND, status=404))


def _segments(path: str):
    """The path's segments, or ``None`` when a character or a segment is not allowed."""
    if not path or any(char in path for char in FORBIDDEN_CHARACTERS):
        return None
    segments = path.split('/')
    if any(segment in ('', '.', '..') for segment in segments):
        return None
    return segments


def _inside(root: Path, path: str) -> bool:
    """True when the resolved ``root/path`` is a file below the resolved ``root``."""
    try:
        resolved_root = root.resolve()
        target = (root / path).resolve()
        return target.is_file() and target.is_relative_to(resolved_root)
    except (OSError, ValueError):
        return False


def _project_folder(segments):
    """The project uuid of ``assets/<uuid>/<file>`` or ``sequences/<uuid>/<file>``, else ``None``."""
    if len(segments) >= 3 and segments[0] in TOP_FOLDERS and PROJECT_FOLDER_RE.fullmatch(segments[1]):
        return segments[1]
    return None


def _may_read(user, folder) -> bool:
    """Admins read everything; a person reads the files of their own project; others nothing."""
    if roles.is_admin(user):
        return True
    return bool(folder and roles.is_person(user) and Project.objects.filter(pk=folder, owner_id=user.pk).exists())


@require_http_methods(['GET', 'HEAD'])
def media_file_view(request, path):
    """Serve ``MEDIA_ROOT/<path>`` to the project's owner or an admin; 404 for everyone else."""
    if not request.user.is_authenticated:
        return _private(refusal_response(401, 'login_required', 'Sign in to see this file.'))
    segments = _segments(path)
    folder = _project_folder(segments) if segments else None
    if segments is None or not _may_read(request.user, folder):
        return _not_found()
    root = Path(settings.MEDIA_ROOT)
    relative = '/'.join(segments)
    if folder:
        root = root / segments[0] / folder
        relative = '/'.join(segments[2:])
    if not _inside(root, relative):
        return _not_found()
    try:
        response = static_serve(request, relative, document_root=str(root))
    except Http404:
        return _not_found()
    media_types.set_type(response, segments[-1])
    return _private(response)
