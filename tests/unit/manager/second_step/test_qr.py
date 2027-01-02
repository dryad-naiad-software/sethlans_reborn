# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""The QR picture of the second step at sign-in."""

from workers.services.second_step.qr import qr_rows

ADDRESS = "otpauth://totp/Sethlans%3Aanna?secret=GEZDGNBVGY3TQOJQGEZDGNBVGY3TQOJQ&issuer=Sethlans"


def test_rows_are_a_square_of_0_and_1_that_starts_with_the_corner_mark():
    """Requirement: the page gets rows of equal length with only 0 and 1 and no border, dark being 1."""
    rows = qr_rows(ADDRESS)
    assert len(rows) >= 21
    assert {len(row) for row in rows} == {len(rows)}
    assert set("".join(rows)) == {"0", "1"}
    corner = ["1111111", "1000001", "1011101", "1011101", "1011101", "1000001", "1111111"]
    assert [row[:7] for row in rows[:7]] == corner
