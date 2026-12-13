# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""The cleaned-name check in ``shared.worker_names`` (WM-NM-3); the cleaning itself is tested with the manager."""
import pytest

from shared.worker_names import is_clean_name


@pytest.mark.parametrize("value, ok", [("Render 01", True), ("Render  01", False), (" Render", False),
                                       ("..", False), (None, False)])
def test_is_clean_name_accepts_only_the_cleaned_form(value, ok):
    """WM-ENR-2: what the manager signs and stores is already cleaned; the worker accepts only that form."""
    assert is_clean_name(value) is ok
