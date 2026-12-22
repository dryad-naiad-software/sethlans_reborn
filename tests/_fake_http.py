# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""A transport adapter of canned answers whose bodies record every read (#590). No network."""
import io

import requests


class Body(io.BytesIO):
    """A response body; ``reads`` counts how often it was asked for bytes."""

    def __init__(self, data: bytes = b""):
        super().__init__(data)
        self.reads = 0

    def read(self, *args):
        self.reads += 1
        return super().read(*args)


def response(url, status=200, headers=None, body=b""):
    made = requests.Response()
    made.status_code, made.url, made.raw = status, url, Body(body)
    made.headers.update(headers or {})
    return made


def redirect(url, location, status=302):
    """A 3xx with a compressed body nobody may read."""
    return response(url, status, {"Location": location, "Content-Encoding": "gzip"}, b"\x1f\x8b" * 1000)


class FakeAdapter(requests.adapters.BaseAdapter):
    """``routes``: URL to a function of the URL giving a response; keeps what was sent and answered."""

    def __init__(self, routes):
        super().__init__()
        self.routes, self.sent, self.answers = routes, [], []

    def send(self, request, **kwargs):
        self.sent.append(request)
        self.answers.append(self.routes[request.url](request.url))
        return self.answers[-1]

    def close(self):
        pass

    def session(self):
        made = requests.Session()
        made.trust_env = False
        made.mount("https://", self)
        made.mount("http://", self)
        return made
