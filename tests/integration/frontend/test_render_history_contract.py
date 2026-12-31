# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""The render history (#885) as ``render-history.service.ts`` declares it, against the real answer."""
import pytest

from workers.constants_project_cards import RenderKind
from workers.models import RecordResult

from tests.integration.manager.accounts.scope_helpers import make_project
from tests.integration.manager.accounts.test_render_history import record

from ._ts_shape_checker import TsShapes
from .test_project_renderer_contract import SERVICES

SHAPES = TsShapes.from_file(SERVICES / 'render-history.service.ts')


@pytest.mark.django_db
def test_a_page_and_its_tries_have_the_declared_shape(admin_client):
    project = make_project(None)
    record(project)
    record(project, 2, result='failed', device=None, seconds=30, piece_kind='image', frame=None)
    answer = admin_client.get('/api/render-history/?limit=1').json()
    assert answer['next']
    rows = answer['results'] + admin_client.get(f"/api/render-history/?cursor={answer['next']}").json()['results']
    assert len(rows) == 2
    for value, shape in ((answer, 'HistoryPage'), *((row, 'HistoryEntry') for row in rows)):
        assert SHAPES.object_errors(value, shape) == []
        assert set(value) == set(SHAPES.fields(shape))


def test_the_page_knows_every_result_and_kind():
    assert SHAPES.literals('HistoryResult') == set(RecordResult.values)
    assert SHAPES.literals(SHAPES.fields('HistoryEntry')['render_kind'][0]) == set(RenderKind.values)
