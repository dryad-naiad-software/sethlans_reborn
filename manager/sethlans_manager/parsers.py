# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""The manager's JSON request parser: the limits of ``shared.finite_json`` (#650)."""
from rest_framework.exceptions import ParseError
from rest_framework.parsers import JSONParser

from shared import finite_json


class FiniteJSONParser(JSONParser):
    """
    DRF's ``JSONParser``, refusing numbers no finite float can hold and bodies
    nested deeper than ``finite_json.MAX_DEPTH`` with the ordinary 400 parse
    error; the body is always read as UTF-8.  It is the default and only JSON
    parser; a view that takes an upload names its multipart parser itself (a guard test walks the URLs).
    """

    def parse(self, stream, media_type=None, parser_context=None):
        try:
            return finite_json.loads(stream.read().decode('utf-8'))  # JSON is UTF-8 (RFC 8259), whatever the request says
        except ValueError as exc:
            raise ParseError(f'JSON parse error - {exc}')
