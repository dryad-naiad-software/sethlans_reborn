# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
The Unreal tick at the API (UR-DO-4): 403 ``unreal_not_allowed`` for a person an admin has not allowed.

The judge is ``roles.may_send_unreal``; a view or serializer asks it through these functions, in the
place where the request is first known to be Unreal work.  Reading, downloads, pause, cancel and delete
never call them.
"""

from .constants import Renderer
from .refusals import Refusal
from . import roles

CODE = 'unreal_not_allowed'
DETAIL = "An admin has not allowed you to send Unreal work yet."


def require_unreal(request):
    """Raise the 403 unless the caller of ``request`` may send Unreal work."""
    if not roles.may_send_unreal(request.user):
        raise Refusal(403, CODE, DETAIL)


def is_unreal(renderer) -> bool:
    """Whether ``renderer`` names Unreal work (views and serializers do not compare renderers themselves)."""
    return renderer == Renderer.UNREAL


def require_unreal_for(request, renderer):
    """``require_unreal`` when ``renderer`` is Unreal; Blender work needs no tick."""
    if is_unreal(renderer):
        require_unreal(request)
