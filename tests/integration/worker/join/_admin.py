# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
The admin side of the worker-management join flows: a real Django session login with CSRF enforced.

Every admin action of the Workers page (Accept, Disable, Enable, Rename, Remove, Force re-enroll, Regenerate
the key) takes a session plus the CSRF header and nothing else (WM-ADM-1), so this client logs in once, reads
the CSRF cookie and sends the header on each write. Module name starts with an underscore so pytest does not
collect it.
"""
from rest_framework.test import APIClient

CSRF_URL = '/api/auth/csrf/'
WORKERS = '/api/heartbeat/'
ALERTS = '/api/notifications/'
REGENERATE = '/api/auth/regenerate_enrollment_key/'


class Admin:
    """A logged-in staff user; every write carries the CSRF header."""

    def __init__(self, username, password):
        self.client = APIClient(enforce_csrf_checks=True)
        assert self.client.login(username=username, password=password)
        self.client.get(CSRF_URL)
        self._csrf = self.client.cookies['csrftoken'].value

    def get(self, path):
        return self.client.get(path)

    def post(self, path, body=None):
        return self.client.post(path, body if body is not None else {}, format='json', HTTP_X_CSRFTOKEN=self._csrf)

    def delete(self, path):
        return self.client.delete(path, HTTP_X_CSRFTOKEN=self._csrf)

    def rows(self):
        """The Workers list as ``{uuid: row}``."""
        response = self.get(WORKERS)
        assert response.status_code == 200, response.content
        return {row['uuid']: row for row in response.json()}

    def row(self, node):
        """The list row of ``node``'s worker, found by the uuid the node saved from its enrollment answer."""
        return self.rows()[node.uuid]

    def act(self, node, action, body=None):
        return self.post(f'{WORKERS}{node.uuid}/{action}/', body)

    def accept(self, node):
        """Accept with the verify code the list shows for the worker, as the page's Accept does (WM-ID-5)."""
        response = self.act(node, 'accept', {'verify_code': self.row(node)['verify_code']})
        assert response.status_code == 200, response.content
        return response.json()

    def remove(self, node):
        response = self.delete(f'{WORKERS}{node.uuid}/')
        assert response.status_code == 204, response.content

    def rename(self, node, name):
        return self.act(node, 'rename', {'name': name})

    def regenerate_key(self):
        """Rotate the enrollment key; returns the new key in its display form."""
        response = self.post(REGENERATE, {})
        assert response.status_code == 200, response.content
        return response.json()['enrollment_key']

    def alerts(self, kind=None):
        """The alerts, newest first, as ``(kind, worker_name)`` pairs (only ``kind`` when given)."""
        response = self.get(ALERTS)
        assert response.status_code == 200, response.content
        return [(alert['kind'], alert['worker_name']) for alert in response.json()['results']
                if kind is None or alert['kind'] == kind]
