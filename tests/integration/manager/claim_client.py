# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""A test worker client that sends its claim with every later write, as the worker agent does (#224)."""

import pytest

from shared.claim_header import CLAIM_GENERATION_HEADER

CLAIM_META = 'HTTP_' + CLAIM_GENERATION_HEADER.upper().replace('-', '_')


def note_claim(client, response):
    """Keep the ``claim_generation`` of a 200 claim answer on ``client``; returns ``response``."""
    if response.status_code == 200:
        client.defaults[CLAIM_META] = str(response.data['claim_generation'])
    return response


@pytest.fixture
def holds_first_claim(worker_with_token):
    """The worker client names claim 1 (#224), for rows a test makes RENDERING itself with ``claim_generation=1``."""
    _worker, client = worker_with_token
    client.defaults[CLAIM_META] = '1'
