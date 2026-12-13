# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later

"""The worker's web UI environment for E2E harnesses: loopback only, free ports, a page password, CPU compute."""

from tests.e2e.process_manager import find_free_port


def enable_worker_ui(env, upstream_port, password):
    """Turn the worker page on in ``env`` on free loopback ports; the Waitress upstream is ``upstream_port``."""
    ui_port = find_free_port()
    env.update({
        "SETHLANS_WORKER_UI_ENABLED": "true",
        "SETHLANS_WORKER_UI_BIND_ADDRESS": "127.0.0.1",
        "SETHLANS_WORKER_UI_PORT": str(ui_port),
        "SETHLANS_WORKER_CADDY_PUBLIC_TLS_PORT": str(ui_port),
        "SETHLANS_WORKER_CADDY_LOOPBACK_PORT": str(find_free_port()),
        "SETHLANS_WORKER_WAITRESS_UPSTREAM_PORT": str(upstream_port),
        "SETHLANS_WORKER_UI_PASSWORD": password,
        "SETHLANS_COMPUTE_METHOD": "cpu",
    })
    return env
