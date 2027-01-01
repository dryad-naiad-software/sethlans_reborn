# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""Texts from a worker are masked before they are stored where persons read them."""
import pytest

from workers.services import worker_texts


@pytest.fixture
def machines(mocker):
    """The (hostname, name) rows of the farm's machines."""
    rows = mocker.patch.object(worker_texts, 'Worker').objects.filter.return_value.order_by.return_value.values_list
    rows.return_value = [('DESKTOP-4F7K2', 'Studio PC 1'), ('node-07.farm.lan', 'alpha'), ('gpu1', 'render'),
                         ('5.2.2', '4090')]
    return rows


@pytest.mark.parametrize('sent, stored', [
    ('desktop-4f7k2: disk full', '[redacted]: disk full'),
    ('no answer from node-07.farm.lan or node-07', 'no answer from [redacted] or [redacted]'),
    ('Studio PC 1 stopped', '[redacted] stopped'),
    ('render failed: alpha channel of node-071.png', 'render failed: alpha channel of node-071.png'),
    ('Blender 5.2.2 on an RTX 4090 failed', 'Blender 5.2.2 on an RTX 4090 failed'),
    ('cannot open /home/ann/a.blend', 'cannot open /home/[redacted]/a.blend'),
    ('pass\x1b[31mword=hunter2', 'password=[redacted]'),
])
def test_names_and_secrets_go_and_ordinary_words_stay(machines, sent, stored):
    """Names that cannot be a word, home folders and secrets go; a machine named like a word costs no message its sense."""
    assert worker_texts.for_persons(sent) == [stored]


def test_no_text_asks_for_no_names(machines):
    """Without a text there is no query."""
    assert worker_texts.for_persons('', '') == ['', '']
    machines.assert_not_called()
