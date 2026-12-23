# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""Setup mode reads its bodies with the limits of the manager's JSON parser (#650)."""
import pytest
from django.test import RequestFactory

from sethlans_manager.setup_mode import views


@pytest.mark.parametrize('body', [
    '{"port": 1e999}',
    '{"port": NaN}',
    '[' * 100_000,  # deeper than any thread's stack lets ``json`` read
], ids=['overflow', 'nan', 'too-deep'])
def test_setup_body_it_cannot_take_is_refused(body):
    """#650: 400, not a server error."""
    request = RequestFactory().post('/api/setup/submit/', body, content_type='application/json')

    data, refused = views._json_body(request)

    assert data is None
    assert refused.status_code == 400
