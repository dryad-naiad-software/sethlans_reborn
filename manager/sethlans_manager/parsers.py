# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""The manager's JSON request parser: the limits of ``shared.finite_json`` (#650) and of the path's body (#659)."""
from rest_framework import status
from rest_framework.exceptions import APIException, ParseError, ValidationError
from rest_framework.parsers import BaseParser

from shared import finite_json

from .body_limits import json_limit_for_path


class RequestBodyTooLarge(APIException):
    """413: the body is longer than its path allows."""

    status_code = status.HTTP_413_REQUEST_ENTITY_TOO_LARGE
    default_detail = "Request body too large."
    default_code = 'too_large'


class FiniteJSONParser(BaseParser):
    """
    Reads JSON, refusing numbers no finite float can hold and bodies nested
    deeper than ``finite_json.MAX_DEPTH`` with the ordinary 400 parse error;
    the body is always read as UTF-8.  It is the default and only JSON parser;
    a view that takes an upload names its multipart parser itself (a guard test walks the URLs).

    A body is an object: a list, a text, a number or a boolean gets the 400 a
    serializer gives for it (#666).  ``null`` passes as ``None``; the views answer it.

    Not a ``JSONParser`` on purpose: DRF holds that class and every subclass to
    ``DATA_UPLOAD_MAX_MEMORY_SIZE``, one number for all paths, and the result
    paths take more.  This parser reads no more than its path's own limit.
    """

    media_type = 'application/json'

    def parse(self, stream, media_type=None, parser_context=None):
        limit = json_limit_for_path(parser_context['request'].path)
        body = stream.read(limit + 1)
        if len(body) > limit:
            raise RequestBodyTooLarge()
        try:
            data = finite_json.loads(body.decode('utf-8'))  # JSON is UTF-8 (RFC 8259), whatever the request says
        except ValueError as exc:
            raise ParseError(f'JSON parse error - {exc}')
        if data is not None and not isinstance(data, dict):
            kind = type(data).__name__
            raise ValidationError({'non_field_errors': [f'Invalid data. Expected a dictionary, but got {kind}.']})
        return data
