# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""The fetch tool's one HTTP function (UP-PKG-2): a GET against the GitHub REST API.

The token goes in an *unredirected* header, so the artifact download's redirect to storage never carries it.
Standard library only.
"""
import http.client
import json
import time
import urllib.error
import urllib.request

API = "https://api.github.com"
TIMEOUT = 60
TRIES = 3
JSON_LIMIT = 8 * 1024 * 1024


class FetchError(Exception):
    """A request that failed for good, or an answer that was too large or not what was expected."""


def _request(url: str, token: str) -> urllib.request.Request:
    req = urllib.request.Request(url, method="GET")
    req.add_header("Accept", "application/vnd.github+json")
    req.add_header("X-GitHub-Api-Version", "2022-11-28")
    req.add_unredirected_header("Authorization", f"Bearer {token}")
    return req


def http_get(url: str, token: str, limit: int) -> bytes:
    """The body of ``url``, at most ``limit`` bytes. Up to 3 tries on a network error or a 5xx answer."""
    last = None
    for attempt in range(TRIES):
        if attempt:
            time.sleep(attempt)
        try:
            with urllib.request.urlopen(_request(url, token), timeout=TIMEOUT) as resp:
                data = resp.read(limit + 1)
        except urllib.error.HTTPError as exc:
            if exc.code < 500:
                raise FetchError(f"{url} answered {exc.code}") from exc
            last = f"{url} answered {exc.code}"
        except (urllib.error.URLError, OSError, http.client.HTTPException) as exc:
            last = f"{url} failed: {exc}"
        else:
            if len(data) > limit:
                raise FetchError(f"{url} is larger than {limit} bytes")
            return data
    raise FetchError(last)


def get_json(url: str, token: str):
    """``http_get`` decoded as JSON (``FetchError`` when it is not)."""
    try:
        return json.loads(http_get(url, token, JSON_LIMIT))
    except ValueError as exc:
        raise FetchError(f"{url} did not answer JSON") from exc
