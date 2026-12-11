# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
The background process: ``python -I child_main.py <work folder>`` (UP-SND-1 to -3).

The editor writes one JSON line on stdin (at most 1 MiB)::

    {"action", "project_dir", "store_folder", "values": {...}}

``action`` is ``refresh``, ``fingerprint``, ``redeem``, ``disconnect``, ``scan`` or ``send``.  The pairing code
travels only in ``values`` of ``redeem``.  Anything else is refused with a ``failed`` status.  The token is read
from the store by the child, never passed.

The status is ``<work folder>/status.json``, written through a temporary file and ``os.replace`` at most every
0.2 s (the final write always): ``{"seq", "state", "stage", "text", "done_bytes", "total_bytes", "findings",
"result", "error", "partial_path", "committing"}``.  ``state`` is ``running``, ``done``, ``failed`` or ``cancelled``;
``findings`` are lists of ``[level, code, text, items, more]``.  The token, the code and the connection's
secrets never appear in it: an unexpected error is shown with the secrets replaced.

The request line is read and checked (the action is one of a fixed set of names) before the actions are
imported.  ``scan`` and ``send`` delete the stale ``.part`` files a forced stop left (``child_cleanup``).
A create the manager may answer after a cancel is wrapped in ``ctx.committed`` (status ``"committing": true``).

After the request line a thread watches stdin: a line ``cancel`` cancels, and so does end-of-file (the editor
closed or crashed), so a stalled editor never cancels a send.  The child exits 0 after the final status, in any
state (code 1 when ``main`` itself raised: ``__main__`` always ends with ``os._exit``); a 401 ends ``failed``
after the stored token is removed (BA-NET-8).
"""

import json
import os
import re
import sys
import threading
import traceback

if __package__:
    from . import errors, settings
    from .child_status import Context, StatusWriter
else:  # started as a script: this copy's own Content/Python folder goes first on sys.path (this process only)
    sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
    from sethlans_unreal.core import errors, settings
    from sethlans_unreal.core.child_status import Context, StatusWriter

MAX_REQUEST_BYTES = 1024 * 1024
REQUEST_KEYS = frozenset({'action', 'project_dir', 'store_folder', 'values'})
ACTION_NAMES = ('refresh', 'fingerprint', 'redeem', 'disconnect', 'scan', 'send')
BAD_REQUEST_TEXT = "The background process got a request it does not know."
NO_REQUEST_TEXT = "The background process got no request."


def parse_request(line, names):
    """The request dictionary of the first stdin line, or ``AddonError``; ``names`` are the actions allowed."""
    if not line:
        raise errors.AddonError(NO_REQUEST_TEXT)
    if len(line) > MAX_REQUEST_BYTES or not line.endswith(b"\n"):
        raise errors.AddonError(BAD_REQUEST_TEXT)
    try:
        request = json.loads(line.decode('utf-8'))
    except (UnicodeDecodeError, ValueError, RecursionError):
        raise errors.AddonError(BAD_REQUEST_TEXT) from None
    if (not isinstance(request, dict) or set(request) != REQUEST_KEYS or not isinstance(request['action'], str)
            or request['action'] not in names or not _absolute(request['project_dir'])
            or not _absolute(request['store_folder']) or not isinstance(request['values'], dict)):
        raise errors.AddonError(BAD_REQUEST_TEXT)
    return request


def _absolute(path):
    return isinstance(path, str) and bool(path) and os.path.isabs(path)


def code_forms(code):
    """The pairing code as typed, plain and as ``XXXX-XXXX``: every form is kept out of an error text.  Nothing when
    the cleaned text is not 8 characters (no code: blanking a short text would garble the error texts)."""
    plain = re.sub(r"[-\s]", "", code).upper()
    return [code, plain, f"{plain[:4]}-{plain[4:]}"] if len(plain) == 8 else []


def watch_stdin(stream, ctx):
    """Start the stdin watcher: ``cancel`` or end-of-file cancels."""
    def run():
        try:
            while True:
                line = stream.readline(64)
                if not line or line.strip() == b"cancel":
                    break
        except (OSError, ValueError):  # the pipe broke or was closed: the editor is gone
            pass
        ctx.cancel()

    thread = threading.Thread(target=run, name="sethlans-stdin", daemon=True)
    thread.start()
    return thread


def unexpected_text(exc, secrets):
    """The shown text of an unexpected exception: its type, its message and where, secrets replaced."""
    frames = traceback.extract_tb(exc.__traceback__)
    where = f" ({frames[-1].name}, line {frames[-1].lineno})" if frames else ''
    return errors.clean_text(f"Unexpected error{where}: " + errors.redact(f"{exc.__class__.__name__}: {exc}", secrets))


def _forget_token(ctx):
    if ctx.forget_token_on_401:
        try:
            settings.forget_token(ctx.store_folder, ctx.project_dir)
        except (OSError, errors.StoreRefused):
            pass


def outcome(ctx, action, values):
    """``(state, result, error)`` of running ``action(ctx, values)``."""
    try:
        result = action(ctx, values)
    except errors.Cancelled as exc:
        return 'cancelled', ctx.result or None, exc.text
    except errors.TokenRevoked as exc:
        _forget_token(ctx)
        return 'failed', ctx.result or None, exc.text
    except errors.AddonError as exc:
        return 'failed', ctx.result or None, errors.redact(exc.text, ctx.secrets)
    except Exception as exc:  # the final status must always be written
        return 'failed', ctx.result or None, unexpected_text(exc, ctx.secrets)
    return 'done', result, ""


def default_actions():
    """The actions by name."""
    if __package__:
        from . import actions, send
    else:
        from sethlans_unreal.core import actions, send
    return {'refresh': actions.refresh, 'fingerprint': actions.fingerprint, 'redeem': actions.redeem,
            'disconnect': actions.disconnect, 'scan': actions.scan, 'send': send.run_send}


def main(argv, stdin, actions=None):
    """Run one request; always ends with a final status.  ``stdin`` is a binary stream; ``actions`` (a name to
    function map) is for tests, else the real actions are imported after the request line has been checked."""
    work = argv[1]
    writer = StatusWriter(work)
    try:
        request = parse_request(stdin.readline(MAX_REQUEST_BYTES + 1), ACTION_NAMES if actions is None else actions)
    except errors.AddonError as exc:
        writer.final('failed', error=exc.text)
        return 0
    ctx = Context(writer, request['project_dir'], request['store_folder'])
    for key, value in request['values'].items():
        if isinstance(value, str) and key in ('code', 'token', 'fingerprint'):
            ctx.secrets.extend(code_forms(value) if key == 'code' else [value])
    watch_stdin(stdin, ctx)
    actions = default_actions() if actions is None else actions
    state, result, error = outcome(ctx, actions[request['action']], request['values'])
    writer.final(state, result=result, error=error or "")
    return 0


if __name__ == "__main__":
    exit_code = 1  # stays 1 when ``main`` raised
    try:
        exit_code = main(sys.argv, sys.stdin.buffer)
    except BaseException:
        traceback.print_exc()
    finally:
        # The stdin watcher may still be blocked in a read: never wait for it, and always end.
        for stream in (sys.stdout, sys.stderr):
            try:
                stream.flush()
            except (OSError, ValueError):
                pass
        os._exit(exit_code)
