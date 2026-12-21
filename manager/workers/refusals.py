# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Coded refusals (UR-SI-6): ``{"code": ..., "detail": ...}``.

``code`` is for programs, ``detail`` is a plain sentence the web app and
both plug-ins can show.
"""
from django.http import JsonResponse
from rest_framework.exceptions import APIException


class Refusal(APIException):
    """An API refusal with a status, a code and a sentence."""

    def __init__(self, status_code: int, code: str, detail: str):
        super().__init__(detail={'code': code, 'detail': detail}, code=code)
        self.status_code = status_code


def refusal_response(status_code: int, code: str, detail: str) -> JsonResponse:
    """The same body for plain Django code (middleware, plain views)."""
    return JsonResponse({'code': code, 'detail': detail}, status=status_code)
