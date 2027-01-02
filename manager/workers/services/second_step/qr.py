# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
The QR picture of the address an authenticator app scans.

It goes out as rows of 0 and 1 and the page draws it, so no markup comes
from the server.  The address holds the secret: it is never logged, and
error reports leave it and the picture out.
"""

import segno
from django.views.decorators.debug import sensitive_variables


@sensitive_variables()
def qr_rows(address: str) -> list[str]:
    """One text per row, "1" for a dark square and "0" for a light one, without a border."""
    picture = segno.make_qr(address, error='m')
    return [''.join('1' if square else '0' for square in row) for row in picture.matrix]
