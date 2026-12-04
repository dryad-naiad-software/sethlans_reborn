# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
The animation checker of ``check_client_create`` (Blender add-on BA-MGR-6).

The serializers answer 400 before an animation on an Unreal project reaches
the checker, so the integration tests cannot reach it; here it runs on a
validated serializer stub. The checker reads both the project and the
asset's project. No database: the token is an unsaved ``ClientToken`` and
the rows are plain objects with a ``renderer``.
"""
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from rest_framework.exceptions import PermissionDenied

from workers.constants import Renderer
from workers.models import ClientKind, ClientToken
from workers.views.animations import AnimationViewSet

DENIED = "Not allowed for a Blender connection."


def _project(renderer):
    return SimpleNamespace(renderer=renderer)


def _serializer(project_renderer, asset_project_renderer):
    """A validated animation serializer stub: ``validated_data`` and a ``save`` spy."""
    data = {
        'project': _project(project_renderer),
        'asset': SimpleNamespace(project=_project(asset_project_renderer)),
    }
    return SimpleNamespace(validated_data=data, save=Mock(name='save'))


@pytest.fixture
def view():
    """The animation viewset as a Blender client token's request sees it."""
    animation_view = AnimationViewSet()
    animation_view.basename = 'animation'
    animation_view.action = 'create'
    animation_view.request = SimpleNamespace(auth=ClientToken(client_kind=ClientKind.BLENDER))
    return animation_view


def test_a_blender_project_and_asset_pass(view):
    """BA-MGR-6: a Blender project with a Blender asset passes the animation checker."""
    assert view.check_client_create(_serializer(Renderer.BLENDER, Renderer.BLENDER)) is None


@pytest.mark.parametrize('project_renderer, asset_project_renderer', [
    (Renderer.UNREAL, Renderer.BLENDER),
    (Renderer.BLENDER, Renderer.UNREAL),
], ids=['Unreal project', 'Blender project, asset of an Unreal project'])
def test_an_unreal_row_is_403_before_save(view, project_renderer, asset_project_renderer):
    """BA-MGR-6: ``perform_create`` runs the checker first; either Unreal row is 403 and nothing is saved."""
    serializer = _serializer(project_renderer, asset_project_renderer)
    with pytest.raises(PermissionDenied) as refused:
        AnimationViewSet.perform_create.__wrapped__(view, serializer)  # without its ``transaction.atomic``
    assert refused.value.detail == DENIED
    serializer.save.assert_not_called()
