# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later

"""Check that a running, installed manager can set up a phone code.

Begins a set-up as the admin and looks at the picture: the library that
draws it and the one that encrypts the secret came along in the bundle.
The set-up is never confirmed, so the account stays as it is.
"""

from __future__ import annotations

from typing import Protocol

ROUTE = "/api/auth/second-step/"
MIN_ROWS = 21  # the smallest QR picture


class SecondStepCheckFailed(Exception):
    """The manager did not answer a set-up with a picture."""


class Session(Protocol):
    """What this needs of ``_install_smoke_ffmpeg.AdminSession``."""

    def call(self, path: str, body: dict | None = None) -> object: ...


def picture_problems(answer: object) -> list[str]:
    """The rows of the picture; the text never holds anything of the answer, which is a secret."""
    rows = answer.get("qr") if isinstance(answer, dict) else None
    if not isinstance(rows, list) or not all(isinstance(row, str) for row in rows):
        return ["the answer holds no picture"]
    problems = []
    if len(rows) < MIN_ROWS:
        problems.append(f"the picture has {len(rows)} rows, fewer than {MIN_ROWS}")
    if any(len(row) != len(rows) for row in rows):
        problems.append("the picture is not square")
    if set("".join(rows)) != {"0", "1"}:
        problems.append("the picture holds something else than 0 and 1")
    return problems


def check_second_step(session: Session, password: str) -> None:
    """Begin a set-up, check the picture, and check that nothing was turned on."""
    problems = picture_problems(session.call(ROUTE + "start/", {"password": password}))
    state = session.call(ROUTE)
    if not isinstance(state, dict) or state.get("on") is not False:
        problems.append("the phone code is not off after a set-up that was never confirmed")
    if problems:
        raise SecondStepCheckFailed("; ".join(problems))
    print("OK       setting up a phone code answers its picture, and nothing was turned on")
