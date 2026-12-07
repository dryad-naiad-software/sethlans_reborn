# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
The ``request_body`` lines of the manager Caddyfile (issue #260).

Generated from :data:`sethlans_manager.body_limits.BODY_CLASSES`: one
named matcher and one ``request_body`` per class, then a small matcher
that excludes every class's paths. The static Docker Caddyfile carries
the same text (a unit test keeps them equal). It also renders setup mode's
own limit (issue #319): public vhost only, not in the Docker Caddyfile.
"""

from __future__ import annotations

from sethlans_manager import body_limits


def _block(head: str, line: str) -> list:
    return [f"    {head} {{", f"        {line}", "    }"]


def body_limit_directives(*, allow_uploads: bool) -> str:
    """Return the ``request_body`` lines for one site block.

    Caddy stops reading a body once it passes the limit and answers
    413, for ``Content-Length`` and chunked bodies alike. With
    ``allow_uploads`` each class of :mod:`body_limits` keeps its own
    limit and every other path gets the small one; without it every
    path gets the small one.
    """
    small = body_limits.SMALL_BODY_LIMIT
    if not allow_uploads:
        return '\n'.join(_block('request_body', f'max_size {small}')) + '\n'
    classes = body_limits.BODY_CLASSES
    every_path = ' '.join(path for body_class in classes for path in body_class.paths)
    lines = [
        "    # Request body limits (issue #260): each path class has its",
        "    # own limit, every other path gets the small one.",
    ]
    for body_class in classes:
        lines += _block(f'@{body_class.name}_body', 'path ' + ' '.join(body_class.paths))
    lines += _block('@small_body', f'not path {every_path}')
    for body_class in classes:
        lines += _block(f'request_body @{body_class.name}_body', f'max_size {body_class.limit}')
    lines += _block('request_body @small_body', f'max_size {small}')
    return '\n'.join(lines) + '\n'


def over_regex(limit: int) -> str:
    """Return a regular expression for decimal numbers above ``limit`` (leading zeros allowed).

    Written without ``{n}`` repeats: Caddy reads ``{...}`` in a Caddyfile as a
    placeholder.
    """
    digits = str(limit)
    branches = ['[1-9]' + '[0-9]' * len(digits) + '[0-9]*']  # more digits than the limit
    for i, digit in enumerate(digits):
        if digit != '9':
            branches.append(digits[:i] + f'[{int(digit) + 1}-9]' + '[0-9]' * (len(digits) - i - 1))
    return '^0*(?:' + '|'.join(branches) + ')$'


def setup_body_limit_directives() -> str:
    """Return the lines that give setup mode's paths their own body limit (issue #319).

    Setup mode (``run_manager --setup``) serves ``/api/setup/*`` behind the
    same Caddy site, and its Waitress takes no body above
    :data:`body_limits.SETUP_BODY_LIMIT`. Under the small limit alone, a body
    between the two reaches Waitress, which answers 413 from the headers and
    closes without reading the rest; the peer can see that reset before Caddy
    relays the 413 (502 or a dropped connection). Two rules keep such a body
    from being forwarded:

    * a ``Content-Length`` over the limit is answered 413 by Caddy from the
      headers (Caddy 2.8's ``request_body`` does not look at it; a CEL
      ``expression`` fails every request that has no length);
    * ``request_body`` cuts a body with no length (chunked) at the limit and
      answers 413 itself.

    The running manager answers these paths 404, so the limit costs it
    nothing. Caddy applies every matching ``request_body``, so this one and
    the small one together give the lower, this one.

    A body with a ``Content-Length`` of 256 KiB or more gets the 413 and the
    connection closed, and a client still sending may see a reset instead,
    because Go's server drains at most 256 KiB of an unread body; the setup
    page's own requests are a few KiB.
    """
    limit = body_limits.SETUP_CLASS.limit
    paths = ' '.join(body_limits.SETUP_CLASS.paths)
    lines = [
        "    # Setup mode's own request body limit (issue #319).",
        '    @setup_body {',
        f'        path {paths}',
        '    }',
        '    @setup_too_long {',
        f'        path {paths}',
        f'        header_regexp Content-Length `{over_regex(limit)}`',
        '    }',
        '    respond @setup_too_long 413',
    ]
    lines += _block('request_body @setup_body', f'max_size {limit}')
    return '\n'.join(lines) + '\n'
