# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later

"""
One person's web session against the manager, for the accounts E2E test.

The session trusts the manager's own certificate (``tests.e2e.tls_trust.manager_session``) and
sends the CSRF, Origin and Referer headers a browser sends, as ``helpers.admin_login`` does.
"""

from tests.e2e.tls_trust import manager_session


def results(response):
    """The rows of a list answer, paged or not."""
    assert response.status_code == 200, f"{response.url}: {response.status_code} {response.text}"
    body = response.json()
    return body["results"] if isinstance(body, dict) and "results" in body else body


class WebClient:
    """A session of one person (or of nobody yet), used the way the web app uses it."""

    def __init__(self, base_url, manager_env):
        self.base_url = base_url
        self.session = manager_session(manager_env)
        self.session.headers.update({"Origin": base_url, "Referer": f"{base_url}/"})
        self.session.get(f"{base_url}/api/auth/csrf/", timeout=30).raise_for_status()

    def request(self, method, path, **kwargs):
        """Any call; the CSRF header follows the cookie, which Django rotates at sign in."""
        token = self.session.cookies.get("csrftoken")
        assert token, "no CSRF cookie"
        self.session.headers["X-CSRFToken"] = token
        url = path if path.startswith("http") else f"{self.base_url}{path}"
        return self.session.request(method, url, timeout=60, **kwargs)

    def get(self, path, **kwargs):
        return self.request("GET", path, **kwargs)

    def post(self, path, body=None, **kwargs):
        return self.request("POST", path, json=body if body is not None else {}, **kwargs)

    def login(self, username, password):
        """The raw sign-in answer, so a refusal can be checked."""
        return self.post("/api/auth/login/", {"username": username, "password": password})

    def sign_in(self, username, password):
        """Sign in and expect it to work."""
        response = self.login(username, password)
        assert response.status_code == 200, f"sign in: {response.status_code} {response.text}"
        return response.json()

    def upload_scene(self, project, name, path):
        """Upload a ``.blend`` to the project; the raw answer."""
        with open(path, "rb") as handle:
            return self.request(
                "POST", "/api/assets/", data={"name": name, "project": project},
                files={"blend_file": (name, handle, "application/octet-stream")})
