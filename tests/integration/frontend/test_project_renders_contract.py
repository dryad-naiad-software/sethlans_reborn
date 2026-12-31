# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""The renders of a project (#867) as ``project-renders.service.ts`` declares them, against the real answers."""
import pytest

from workers.constants_project_cards import RenderAction
from workers.models import JobStatus

from tests.integration.manager import estimate_helpers as estimates

from ._ts_shape_checker import TsShapes
from .test_project_renderer_contract import SERVICES

SOURCES = ('priority.util.ts', 'project.service.ts', 'project-renders.service.ts')
SHAPES = TsShapes(''.join((SERVICES / name).read_text(encoding='utf-8') for name in SOURCES))

pytestmark = pytest.mark.django_db


def test_a_render_and_its_pictures_have_the_declared_shape(admin_client, asset):
    row = estimates.animation(asset, {'status': JobStatus.DONE}, {'status': JobStatus.RENDERING}, name='Final')
    base = f'/api/projects/{asset.project_id}/renders/'
    answer = admin_client.get(base).json()
    assert SHAPES.object_errors(answer, 'ProjectRenders') == []
    assert set(answer['results'][0]) == set(SHAPES.fields('ProjectRender'))
    pictures = admin_client.get(f'{base}animation/{row.pk}/pictures/').json()
    assert len(pictures['pictures']) == 1
    assert SHAPES.object_errors(pictures, 'RenderPictures') == []
    assert set(pictures['pictures'][0]) == set(SHAPES.fields('RenderPicture'))


def test_the_frames_of_a_render_have_the_declared_shape(admin_client, asset):
    row = estimates.animation(
        asset, {'status': JobStatus.DONE, 'start_frame': 1, 'end_frame': 1},
        {'status': JobStatus.ERROR, 'start_frame': 2, 'end_frame': 2}, name='Final')
    url = f'/api/projects/{asset.project_id}/renders/animation/{row.pk}/pieces/'
    answer = admin_client.get(f'{url}?limit=25&offset=0').json()
    assert answer['count'] == 2
    assert SHAPES.object_errors(answer, 'RenderPieces') == []
    assert set(answer['results'][0]) == set(SHAPES.fields('RenderPiece'))
    failed = admin_client.get(f'{url}?limit=25&offset=0&state=failed').json()
    assert [piece['name'] for piece in failed['results']] == ['Frame 2']


def test_the_page_knows_every_action():
    assert SHAPES.literals('RenderAction') == set(RenderAction.values)
