# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
The child's short actions (UP-SND-1, UP-NET-1, UP-NET-6): ``fingerprint``, ``redeem``, ``refresh``, ``disconnect``
and ``scan``.  ``send`` is in ``send.py``.

Each is ``action(ctx, values)`` and returns its ``result`` (a JSON object), run by ``child_main``; ``ctx`` is the
child's context (cancel event, secrets, stage and findings, the store folder and the open project's folder).

- ``fingerprint``: first contact; nothing is sent.  The result holds the fingerprint, which the editor shows
  for the artist to compare (it is not secret) and passes to ``redeem``.
- ``redeem``: the code for a token over a connection pinned to the confirmed fingerprint; writes the store (the
  folder is checked first, so no token is issued that could not be kept).  Not abortable once sent, so a cancel
  never loses a token the manager already issued.
- ``refresh``: the connection, the share root and the Unreal projects.
- ``disconnect``: ``DELETE /api/client-tokens/me/``, then the store file is deleted whatever the answer.
- ``scan``: UP-PF-E10 (the share folder is a folder reachable within 5 s), the walk or the existing zip's
  checks (UP-ZIP-2, UP-ZIP-5) and UP-PF-N3.

The pairing code and the token are kept in ``ctx.secrets``, so an unexpected error never shows them.
"""

import contextlib
import errno
import os
import stat
import threading

from . import child_cleanup, pairing, paths, preflight, project_walk, settings, store, tls_client, zip_check
from .api import UnrealClient
from .errors import AddonError, ApiError, Cancelled, TokenRevoked, clean_text
from .facts import ERROR, NOTE, finding
from .payloads import jobs_from_values

CONNECT_PAGE = "Connect Unreal"
COMPUTER_NAME_DEFAULT = "Unreal"
DISCONNECT_FAILED_TEXT = (
    "The manager could not be reached; this computer's token is still valid. "
    "Revoke '{name}' on the Connect Unreal page."
)
CONNECTED_TEXT = "Connected to {url} as {username}."
BAD_REQUEST_TEXT = "The request to the background process was not understood."
REACHABLE_SECONDS = 5.0
REACHABLE_SLICE = 0.1
IO_TEXTS = {
    errno.EACCES: "The farm's share refused the zip: there is no permission to write there.",
    errno.EPERM: "The farm's share refused the zip: there is no permission to write there.",
    errno.ENOSPC: "The farm's share is full.",
}
IO_TEXT = "The project could not be read or the zip could not be written to the share."
_REDEEM_TEXT_FIELDS = ('name', 'username', 'addon_version')
N3_TEXTS = {
    'skipped': "These are left out of the zip:",
    'dot_top': "These hidden items at the project's top are zipped; check that nothing in them is private:",
    'vcs_deep': "These version-control folders are zipped; their settings can hold a remote address with a token:",
}


@contextlib.contextmanager
def fixed_io_texts():
    """``OSError`` as a fixed text with no path in it (the share's and the project's names stay out of the status)."""
    try:
        yield
    except OSError as exc:
        raise AddonError(IO_TEXTS.get(exc.errno, IO_TEXT)) from None


def text_value(values, key, empty=True):
    """``values[key]`` as text; ``AddonError`` when it is missing, not text, or empty while ``empty`` is off."""
    value = values.get(key)
    if not isinstance(value, str) or (not empty and not value):
        raise AddonError(BAD_REQUEST_TEXT)
    return value


def text_list(values, key):
    """``values[key]`` as a list of texts."""
    value = values.get(key)
    if not isinstance(value, list) or not all(isinstance(item, str) for item in value):
        raise AddonError(BAD_REQUEST_TEXT)
    return value


def fingerprint(ctx, values):
    """The certificate fingerprint of ``values['manager_url']``; nothing is sent (BA-NET-3)."""
    manager_url = pairing.normalize_address(text_value(values, 'manager_url'))
    host, port = pairing.host_port(manager_url)
    holder = tls_client.SocketHolder()
    ctx.add_abort(holder.abort)
    try:
        found = tls_client.fetch_fingerprint(host, port, holder=holder, is_cancelled=ctx.cancel_event.is_set)
    finally:
        ctx.remove_abort(holder.abort)
    return {'manager_url': manager_url, 'fingerprint': found}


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


def redeem(ctx, values):
    """Redeem the code and store the token (UP-NET-6 step 4); the result has no secret."""
    manager_url = pairing.normalize_address(text_value(values, 'manager_url'))
    pinned = text_value(values, 'fingerprint')
    if not tls_client.is_fingerprint(pinned):
        raise AddonError(BAD_REQUEST_TEXT)
    ctx.secrets.append(pinned)
    raw = text_value(values, 'code')
    code = pairing.normalize_code(raw, page=CONNECT_PAGE)
    ctx.secrets.extend((raw, code))
    paths.check_folder(ctx.store_folder, ctx.project_dir)
    name = pairing.computer_name(default=COMPUTER_NAME_DEFAULT)
    ctx.stage('redeem', "redeeming the code…")
    pairing_call = ctx.committed(UnrealClient(manager_url, pinned, None, ctx.cancel_event).redeem)
    data = pairing_call(
        code, name, text_value(values, 'client_version', empty=False), text_value(values, 'unreal_version', empty=False))
    token, token_id = _check_redeem_answer(data)
    ctx.secrets.append(token)
    computer = pairing.computer_name(data['name'], default=COMPUTER_NAME_DEFAULT)
    username = clean_text(data['username'], 150)
    settings.save_connection(ctx.store_folder, ctx.project_dir,
                             store.Connection(manager_url, pinned, token, token_id, username, computer))
    return {'manager_url': manager_url, 'username': username, 'computer_name': computer,
            'addon_version': clean_text(data['addon_version'], 32),
            'text': CONNECTED_TEXT.format(url=manager_url, username=username)}


def connect(ctx):
    """``(client, connection)`` of the stored connection; ``AddonError`` (UP-PF-E1's text) when there is none."""
    connection = settings.load_connection(ctx.store_folder, ctx.project_dir)
    if connection is None or not connection.has_token:
        raise AddonError(preflight.TEXTS['UP-PF-E1'])
    ctx.secrets.extend((connection.token, connection.fingerprint))
    client = UnrealClient(connection.manager_url, connection.fingerprint, connection.token, ctx.cancel_event)
    ctx.add_abort(client.abort)
    return client, connection


def refresh(ctx, values):
    """The connection (``me``), the manager's share root and its Unreal projects, sorted by name."""
    client, connection = connect(ctx)
    ctx.stage('refresh', "asking the manager…")
    me = client.me()
    share_root = client.share_root()
    projects = sorted(client.projects(), key=lambda project: project['name'].lower())
    return {'manager_url': connection.manager_url, 'username': me['username'], 'computer_name': me['name'],
            'addon_version': me['addon_version'], 'share_root': share_root, 'projects': projects}


def disconnect(ctx, values):
    """Revoke this computer's token, then delete the store (BA-NET-7, UP-NET-1)."""
    connection = settings.load_connection(ctx.store_folder, ctx.project_dir)
    if connection is None or not connection.has_token:
        settings.delete_connection(ctx.store_folder, ctx.project_dir)
        return {'revoked': False}
    ctx.forget_token_on_401 = False  # a 401 here means already revoked; the file goes below anyway
    client, _connection = connect(ctx)
    try:
        client.forget_me()
        revoked = True
    except TokenRevoked:
        revoked = True
    except AddonError:
        revoked = False
    finally:
        settings.delete_connection(ctx.store_folder, ctx.project_dir)
    if not revoked:
        raise AddonError(DISCONNECT_FAILED_TEXT.format(name=connection.computer_name or "this computer"))
    return {'revoked': True}


def folder_reachable(path, timeout=REACHABLE_SECONDS, stat_call=os.stat, cancel=None):
    """``True`` when ``path`` is a folder and answers within ``timeout`` seconds (a dead share can hang ``stat``).

    Waits in 0.1 s slices; ``Cancelled`` once ``cancel`` (an event) is set."""
    answer, done = [], threading.Event()

    def probe():
        try:
            answer.append(stat.S_ISDIR(stat_call(path).st_mode))
        except (OSError, ValueError):  # a path with a NUL character is not a folder either
            answer.append(False)
        finally:
            done.set()

    threading.Thread(target=probe, name="sethlans-share-probe", daemon=True).start()
    remaining = timeout
    while not done.is_set():
        if cancel is not None and cancel.is_set():
            raise Cancelled()
        if remaining <= 0:
            return False
        done.wait(min(REACHABLE_SLICE, remaining))
        remaining -= REACHABLE_SLICE
    return bool(answer and answer[0])


def share_finding(share_folder, **kwargs):
    """UP-PF-E10 (the child's part) as a list of at most one finding."""
    if share_folder and folder_reachable(share_folder, **kwargs):
        return []
    return [finding(ERROR, 'UP-PF-E10', preflight.TEXTS['UP-PF-E10'])]


def n3_notes(walk):
    """UP-PF-N3: what the walk left out, the hidden items at the top and the version-control folders below it."""
    lists = {'skipped': walk.skipped, 'dot_top': walk.dot_top, 'vcs_deep': walk.vcs_deep}
    return [finding(NOTE, 'UP-PF-N3', N3_TEXTS[key], items) for key, items in lists.items() if items]


def clear_stale(ctx, share_folder):
    """Delete the ``.part`` files a forced stop left on ``share_folder``, once the share has answered."""
    if share_folder and not share_finding(share_folder, cancel=ctx.cancel_event):
        child_cleanup.delete_stale(ctx.store_folder, ctx.project_dir, share_folder)


def scan(ctx, values):
    """The checks that need files: E10, then the walk (zip mode) or the existing zip (UP-ZIP-2, UP-ZIP-5)."""
    mode = text_value(values, 'archive_mode')
    share_folder = text_value(values, 'share_folder')
    found = share_finding(share_folder, cancel=ctx.cancel_event)
    if share_folder and not found:
        child_cleanup.delete_stale(ctx.store_folder, ctx.project_dir, share_folder)
    ctx.stage('scan', "reading the project folder…" if mode == 'zip' else "reading the zip…")
    if mode == 'zip':
        with fixed_io_texts():
            walk = project_walk.walk(ctx.project_dir, plugin_roots=text_list(values, 'plugin_roots'),
                                     cancel=ctx.cancel_event)
        found = [*found, *walk.findings, *n3_notes(walk)]
        result = {'file_count': len(walk.entries), 'total_bytes': sum(entry.size for entry in walk.entries)}
    elif mode == 'existing' and not found:  # a share that does not answer is not asked again
        with fixed_io_texts():
            checked = zip_check.check(text_value(values, 'existing_zip', empty=False), share_folder,
                                      text_value(values, 'open_stem', empty=False),
                                      jobs_from_values(values.get('jobs')), cancel=ctx.cancel_event)
        found = [*found, *checked.findings]
        result = {'uproject_path': checked.uproject_path}
    elif mode == 'existing':
        result = {'uproject_path': ''}
    else:
        raise AddonError(BAD_REQUEST_TEXT)
    ctx.set_findings(found)
    return result
