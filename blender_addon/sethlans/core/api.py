# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
The manager's endpoints for the add-on (BA-UP-4).

The request rules (BA-NET-8: pinned connection per request, timeouts, no
redirect, 1 MiB JSON answers, error text, abort and not-abortable creates)
are in ``client.py``; this class only adds the Blender endpoints and its
``User-Agent``.
"""

from .client import PinnedClient
from .errors import ApiError


class Client(PinnedClient):
    """The add-on's pinned client; ``token`` is ``None`` for the anonymous redeem."""

    user_agent = "sethlans-blender-addon"

    # --- endpoints (BA-UP-4, BA-NET-5, BA-NET-7) ----------------------------

    def redeem(self, code, computer_name, client_version, blender_version):
        """``POST /api/client-pairing/redeem/`` (anonymous, not abortable: the code is used once)."""
        body = {
            'code': code, 'computer_name': computer_name, 'client_kind': 'blender',
            'client_version': client_version, 'blender_version': blender_version,
        }
        return self.call('POST', '/api/client-pairing/redeem/', body, auth=False, abortable=False)

    def me(self):
        """``GET /api/client-tokens/me/``."""
        return self.call('GET', '/api/client-tokens/me/')

    def forget_me(self):
        """``DELETE /api/client-tokens/me/`` (Disconnect)."""
        return self.call('DELETE', '/api/client-tokens/me/', expect_json=False)

    def projects(self):
        """``GET /api/projects/``."""
        return self.call('GET', '/api/projects/')

    def create_project(self, body):
        """``POST /api/projects/`` (not abortable)."""
        return self.call('POST', '/api/projects/', body, abortable=False)

    def check_upload(self, size):
        """``GET /api/assets/upload-check/``: ``ApiError`` with the manager's reason when it would refuse ``size`` bytes.

        A manager that does not know the address answers 403 or 404; the upload then decides alone.
        """
        try:
            self.call('GET', f'/api/assets/upload-check/?size={int(size)}', expect_json=False)
        except ApiError as exc:
            if exc.status not in (403, 404):
                raise

    def upload_scene(self, project_id, name, file_path, file_name, progress=None, blend_path=None):
        """``POST /api/assets/`` (multipart: ``project``, ``name``, ``blend_path`` for a zip, ``blend_file``)."""
        fields = [('project', project_id), ('name', name)]
        if blend_path is not None:
            fields.append(('blend_path', blend_path))
        return self.upload('/api/assets/', fields, 'blend_file', file_path, file_name, progress)

    def create_job(self, body):
        """``POST /api/jobs/`` (not abortable)."""
        return self.call('POST', '/api/jobs/', body, abortable=False)

    def create_animation(self, body):
        """``POST /api/animations/`` (not abortable)."""
        return self.call('POST', '/api/animations/', body, abortable=False)
