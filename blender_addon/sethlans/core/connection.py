# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
The connection tasks (BA-NET-3, -5, -7; BA-UP-4's check and project list).

Each function is a task target, run by ``TaskSlot.start(name, target, ...)``
in the task thread; its return value is the ``done`` result.

- ``fetch_fingerprint``: first contact; posts ``("fingerprint", hex)``.  A
  cancel cuts the connect and the handshake (only the address lookup
  cannot be cut).
- ``redeem``: the code for a token, over a connection pinned to the
  fingerprint the user confirmed; writes the store.  The store folder is
  checked first, so no token is issued that could not be kept.  The redeem
  request is not abortable: once sent it runs to its answer, so a cancel
  never loses a token the manager already issued.
- ``check``: ``GET /api/client-tokens/me/``.
- ``refresh_projects``: the manager's Blender projects; posts
  ``("projects", [...])``.
- ``disconnect``: ``DELETE /api/client-tokens/me/``, then the store file is
  deleted whatever the answer.

The pairing code is never logged or put in a message; ``ctx.secrets`` keeps
it and the token out of an unexpected error's text.
"""

from . import pairing, store, tls_client
from .api import Client
from .errors import AddonError, ApiError, TokenRevoked, clean_text
from .send import is_project_id, project_summary

CONNECT_PAGE = "Connect Blender"
COMPUTER_NAME_DEFAULT = "Blender"
DISCONNECT_FAILED_TEXT = (
    "The manager could not be reached; this computer's token is still valid. "
    "Revoke '{name}' on the Connect Blender page."
)
CONNECTED_TEXT = "Connected to {url} as {username}."
_REDEEM_TEXT_FIELDS = ('name', 'username', 'addon_version')
USERNAME_CHARS = 150
VERSION_CHARS = 32


def fetch_fingerprint(ctx, manager_url):
    """The certificate fingerprint of ``manager_url``; nothing is sent (BA-NET-3)."""
    manager_url = pairing.normalize_address(manager_url)
    host, port = pairing.host_port(manager_url)
    holder = tls_client.SocketHolder()
    ctx.add_abort(holder.abort)
    try:
        fingerprint = tls_client.fetch_fingerprint(host, port, holder=holder, is_cancelled=ctx.cancel_event.is_set)
    finally:
        ctx.remove_abort(holder.abort)
    ctx.post('fingerprint', fingerprint)
    return {'manager_url': manager_url, 'fingerprint': fingerprint}


def _check_redeem_answer(data):
    token = data.get('token') if isinstance(data, dict) else None
    if not isinstance(token, str) or not store.TOKEN_RE.fullmatch(token):
        raise ApiError("The manager's pairing answer has no valid token.")
    token_id = data.get('token_id')
    if not isinstance(token_id, int) or isinstance(token_id, bool):
        raise ApiError("The manager's pairing answer has no valid token id.")
    if not all(isinstance(data.get(key), str) for key in _REDEEM_TEXT_FIELDS):
        raise ApiError("The manager's pairing answer is incomplete.")
    return token, token_id


def redeem(ctx, manager_url, fingerprint, code, store_folder, client_version, blender_version):
    """Redeem ``code`` and store the token (BA-NET-5 steps 4 and 5).

    ``client_version`` is the add-on's ``_version.VERSION``;
    ``blender_version`` is ``bpy.app.version`` as ``"major.minor.patch"``,
    both read on the main thread.
    """
    ctx.secrets.append(code)
    manager_url = pairing.normalize_address(manager_url)
    code = pairing.normalize_code(code, page=CONNECT_PAGE)
    ctx.secrets.append(code)
    store.check_folder(store_folder)
    name = pairing.computer_name(default=COMPUTER_NAME_DEFAULT)
    data = Client(manager_url, fingerprint, None, ctx.cancel_event).redeem(code, name, client_version, blender_version)
    token, token_id = _check_redeem_answer(data)
    ctx.secrets.append(token)
    computer = pairing.computer_name(data['name'], default=COMPUTER_NAME_DEFAULT)
    username = clean_text(data['username'], USERNAME_CHARS)
    store.save(store_folder, store.Connection(manager_url, fingerprint, token, token_id, username, computer))
    return {
        'manager_url': manager_url, 'username': username, 'computer_name': computer,
        'addon_version': clean_text(data['addon_version'], VERSION_CHARS),
        'text': CONNECTED_TEXT.format(url=manager_url, username=username),
    }


def _client(ctx, connection, store_folder):
    if connection is None or not connection.has_token:
        raise AddonError("Connect to a manager first.")
    ctx.secrets.append(connection.token)
    ctx.store_folder = store_folder
    client = Client(connection.manager_url, connection.fingerprint, connection.token, ctx.cancel_event)
    ctx.add_abort(client.abort)
    return client


def check(ctx, connection, store_folder):
    """``GET /api/client-tokens/me/``: ``{"token_id", "name", "username", "addon_version"}``."""
    data = _client(ctx, connection, store_folder).me()
    if not isinstance(data, dict) or not isinstance(data.get('addon_version'), str):
        raise ApiError("The manager's answer about this computer is incomplete.")
    return {key: data.get(key) for key in ('token_id', 'name', 'username', 'addon_version')}


def refresh_projects(ctx, connection, store_folder):
    """The manager's Blender projects as ``[{"id", "name", "series"}]``, sorted by name."""
    data = _client(ctx, connection, store_folder).projects()
    if not isinstance(data, list):
        raise ApiError("The manager's project list is not a list.")
    projects = [
        project_summary(item) for item in data
        if isinstance(item, dict) and item.get('renderer') == 'BLENDER'
        and is_project_id(item.get('id')) and isinstance(item.get('name'), str)
    ]
    projects.sort(key=lambda p: p['name'].lower())
    ctx.post('projects', projects)
    return {'count': len(projects)}


def disconnect(ctx, connection, store_folder):
    """Revoke this computer's token, then delete the store (BA-NET-7)."""
    if connection is None or not connection.has_token:
        store.delete(store_folder)
        return {'revoked': False}
    client = _client(ctx, connection, store_folder)
    ctx.store_folder = None  # a 401 here means already revoked; the file goes below anyway
    try:
        client.forget_me()
        revoked = True
    except TokenRevoked:
        revoked = True
    except AddonError:
        revoked = False
    finally:
        store.delete(store_folder)
    if not revoked:
        raise AddonError(DISCONNECT_FAILED_TEXT.format(name=connection.computer_name or "this computer"))
    return {'revoked': True}
