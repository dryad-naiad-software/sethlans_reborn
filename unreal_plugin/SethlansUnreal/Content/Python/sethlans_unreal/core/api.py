# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
The manager's endpoints for the Unreal plugin (UP-NET-1, UP-SND-4).

The request rules (pinned connection per request, timeouts, no redirect, 1 MiB answers, error text, 401 as a
revoked token, abort, creates that are not abortable) are the shared ``client.PinnedClient``'s; this class adds
the Unreal endpoints, each with a fixed path (ids only as validated integers or UUIDs), and checks the shape of
every answer: a list answer that is not a list, or a row without the fields used, is an ``ApiError``.
"""

import re

from .client import PinnedClient
from .errors import AddonError, ApiError, clean_text

CLIENT_KIND = "unreal"
NOT_UNDERSTOOD = "The manager's answer was not understood."
BAD_ID_TEXT = "The project's id is not valid; refresh the project list."
UUID_RE = re.compile(r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}")
NAME_CHARS = 255
SHORT_CHARS = 64


def is_uuid(value):
    """``True`` for a UUID-shaped string (a project's id goes into a URL and a form field)."""
    return isinstance(value, str) and UUID_RE.fullmatch(value) is not None


def _is_int(value):
    return isinstance(value, int) and not isinstance(value, bool)


def _dict(data):
    if not isinstance(data, dict):
        raise ApiError(NOT_UNDERSTOOD)
    return data


def _rows(data):
    if not isinstance(data, list):
        raise ApiError(NOT_UNDERSTOOD)
    return data


def _text(row, key, limit=NAME_CHARS):
    value = row.get(key)
    if not isinstance(value, str):
        raise ApiError(NOT_UNDERSTOOD)
    return clean_text(value, limit)


def project_row(row):
    """``{"id", "name", "engine_build", "unreal_sound"}`` of a project answer."""
    row = _dict(row)
    if not is_uuid(row.get('id')) or not isinstance(row.get('unreal_sound'), bool):
        raise ApiError(NOT_UNDERSTOOD)
    return {'id': row['id'], 'name': _text(row, 'name'), 'engine_build': _text(row, 'engine_build', SHORT_CHARS),
            'unreal_sound': row['unreal_sound']}


def asset_row(row):
    """``{"id", "archive_path", "archive_sha256", "uproject_path"}`` of an asset answer."""
    row = _dict(row)
    if not _is_int(row.get('id')):
        raise ApiError(NOT_UNDERSTOOD)
    return {'id': row['id'], 'archive_path': _text(row, 'archive_path', 512),
            'archive_sha256': _text(row, 'archive_sha256', SHORT_CHARS),
            'uproject_path': _text(row, 'uproject_path', 512)}


def submission_row(row):
    """``{"id", "version", "status"}`` of a submission answer."""
    row = _dict(row)
    if not _is_int(row.get('id')) or not _is_int(row.get('version')):
        raise ApiError(NOT_UNDERSTOOD)
    return {'id': row['id'], 'version': row['version'], 'status': _text(row, 'status', SHORT_CHARS)}


class UnrealClient(PinnedClient):
    """The plugin's pinned client; ``token`` is ``None`` for the anonymous redeem."""

    user_agent = "sethlans-unreal-plugin"

    def redeem(self, code, computer_name, client_version, unreal_version):
        """``POST /api/client-pairing/redeem/`` (anonymous, not abortable: the code is used once)."""
        body = {'code': code, 'computer_name': computer_name, 'client_kind': CLIENT_KIND,
                'client_version': client_version, 'unreal_version': unreal_version}
        return self.call('POST', '/api/client-pairing/redeem/', body, auth=False, abortable=False)

    def me(self):
        """``GET /api/client-tokens/me/``: ``{"token_id", "name", "username", "addon_version"}``."""
        data = _dict(self.call('GET', '/api/client-tokens/me/'))
        if not _is_int(data.get('token_id')):
            raise ApiError(NOT_UNDERSTOOD)
        return {'token_id': data['token_id'], 'name': _text(data, 'name', SHORT_CHARS),
                'username': _text(data, 'username', 150), 'addon_version': _text(data, 'addon_version', 32)}

    def forget_me(self):
        """``DELETE /api/client-tokens/me/`` (Disconnect)."""
        return self.call('DELETE', '/api/client-tokens/me/', expect_json=False)

    def share_root(self):
        """``GET /api/sethlans-share/``: the manager's share root (``""`` when none is set)."""
        data = _dict(self.call('GET', '/api/sethlans-share/'))
        return _text(data, 'sethlans_share', 1024)

    def projects(self):
        """``GET /api/projects/``: the Unreal projects (the manager shows an Unreal token only those)."""
        return [project_row(row) for row in _rows(self.call('GET', '/api/projects/'))]

    def create_project(self, body):
        """``POST /api/projects/`` (not abortable)."""
        return project_row(self.call('POST', '/api/projects/', body, abortable=False))

    def assets(self, project_id):
        """``GET /api/assets/?project=<id>``."""
        if not is_uuid(project_id):
            raise AddonError(BAD_ID_TEXT)
        return [asset_row(row) for row in _rows(self.call('GET', f'/api/assets/?project={project_id}'))]

    def create_asset(self, fields):
        """``POST /api/assets/`` (multipart text parts only; not abortable)."""
        return asset_row(self.form('/api/assets/', fields))

    def create_submission(self, body):
        """``POST /api/sequence-submissions/`` (not abortable)."""
        return submission_row(self.call('POST', '/api/sequence-submissions/', body, abortable=False))
