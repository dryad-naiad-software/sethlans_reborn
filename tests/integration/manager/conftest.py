# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Shared fixtures for manager integration tests.

All fixtures produce real Django model instances using the test database.
"""

import base64
import secrets

import pytest
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from django.contrib.auth import get_user_model
from django.core.files.base import ContentFile
from rest_framework.authtoken.models import Token
from rest_framework.test import APIClient

from tests._ffmpeg_processes import fresh_ffmpeg_processes  # noqa: F401 - autouse, VO-ENC-9
from tests._benchmark_gate_open import _open_benchmark_gate  # noqa: F401 - autouse, BM-18
from tests._blender_cache_platforms import _forget_reported_platforms  # noqa: F401 - autouse, #326
from .scene_helpers import csrf_client, scene_roots  # noqa: F401 - Blender scenes fixtures
from .client_token_helpers import fresh_client_limiters, pairing_clock  # noqa: F401 - Blender add-on BA-MGR fixtures
from .estimate_helpers import fixed_clock  # noqa: F401 - estimates and project cards, #857, #859
from .split_shot_sweep import _split_shot_sweep_every_time  # noqa: F401 - autouse, #751
from workers import enrollment_key
from workers.models import SupportedBlenderVersion, Project, Asset, Worker
from .claim_client import holds_first_claim  # noqa: F401  (fixture)

User = get_user_model()

# Canonical test enrollment key (16-char Crockford base32 form).  Mirrors the value pinned in
# ``tests/unit/manager/test_enroll_view.py``: unit and integration tests stay in lock-step.
TEST_ENROLLMENT_KEY_CANONICAL = "4F9XK2PBQ7M3N8RT"


def fresh_nonce() -> str:
    """Return a fresh enroll nonce: 32 lowercase hex (16 random bytes, FR-WK-8)."""
    return secrets.token_hex(16)


def reply_token(envelope, key=TEST_ENROLLMENT_KEY_CANONICAL) -> str:
    """The API token of an enroll answer, decrypted with *key* (FR-WK-8).

    AES-GCM under ``derive_token_subkey``; associated data is the payload's
    ``nonce + "\\n" + manager_id``.  Raises ``InvalidTag`` on any mismatch.
    """
    payload = envelope['payload']
    aad = (payload['nonce'] + '\n' + payload['manager_id']).encode('utf-8')
    subkey = enrollment_key.derive_token_subkey(enrollment_key.normalize(key))
    plain = AESGCM(subkey).decrypt(
        bytes.fromhex(payload['api_token_nonce']),
        base64.b64decode(payload['api_token_ct'], validate=True),
        aad,
    )
    return plain.decode('ascii')


@pytest.fixture
def admin_user(db):
    """Create and return a staff/superuser for admin-level API tests."""
    return User.objects.create_superuser(
        username='admin',
        password='testpass123',
        email='admin@test.com',
    )


@pytest.fixture
def admin_client(admin_user):
    """Return an APIClient logged in through a real session (the admin actions take a session only, WM-ADM-1)."""
    client = APIClient()
    assert client.login(username=admin_user.username, password='testpass123')
    return client


@pytest.fixture
def default_version(db):
    """
    Create or retrieve a default SupportedBlenderVersion.

    Uses get_or_create to avoid migration conflicts when multiple
    tests need a version with the same series.
    """
    version, _ = SupportedBlenderVersion.objects.get_or_create(
        series='4.2',
        defaults={
            'resolved_version': '4.2.19',
            'is_default': True,
        },
    )
    return version


@pytest.fixture
def project(admin_client, default_version):
    """Create a Project linked to the default Blender version."""
    return Project.objects.create(
        name='IntegrationProject',
        blender_version=default_version,
    )


@pytest.fixture
def asset(project):
    """Create an Asset with a minimal .blend file stub."""
    blend_bytes = b'BLENDER' + b'\x00' * 57
    asset = Asset(
        project=project,
        name='TestAsset001',
        blend_file=ContentFile(blend_bytes, name='test.blend'),
    )
    asset.save()
    return asset


@pytest.fixture
def worker_with_token(db):
    """
    Create a Worker, linked User, and auth Token.

    Returns a (worker, client) tuple where client is an APIClient
    with token credentials already configured.
    """
    user = User.objects.create_user(
        username='worker_inthost',
    )
    user.set_unusable_password()
    user.save()
    worker = Worker.objects.create(
        hostname='inthost',
        user=user,
        is_active=True,
        approval='accepted',
        available_tools={'blender': ['4.2.19']},
    )
    token = Token.objects.create(user=user)
    client = APIClient()
    client.credentials(HTTP_AUTHORIZATION=f'Token {token.key}')
    return worker, client


# The boot id of the process that registered ``worker_with_token`` in the
# ``booted`` fixture (``BOOT_A`` in the reconciliation tests).
BOOTED_BOOT_ID = 'a' * 32


@pytest.fixture
def booted(worker_with_token):
    """``worker_with_token`` registered with boot id ``BOOTED_BOOT_ID``."""
    worker, client = worker_with_token
    Worker.objects.filter(pk=worker.pk).update(boot_id=BOOTED_BOOT_ID)
    worker.refresh_from_db()
    return worker, client


@pytest.fixture(autouse=True)
def _fresh_identity_warning_state(monkeypatch):
    """Give every test an empty shared-identity warning record.

    ``worker_reconcile`` rate-limits that warning per worker in module
    state; without this a test could inherit another test's record.
    """
    from workers.services import worker_reconcile
    monkeypatch.setattr(worker_reconcile, '_identity_warned_at', {})


@pytest.fixture(autouse=True)
def _fresh_cap_warnings():
    """Forget when the open-pilot cap was last logged.

    ``machine_tests`` logs the cap at most once an hour per worker pk in
    module state; pks repeat across tests, so without this a test could
    miss its WARNING because an earlier test logged it.
    """
    from workers.services.machine_tests import reset_cap_warnings
    reset_cap_warnings()
    yield
    reset_cap_warnings()


@pytest.fixture
def make_worker_client(db):
    """Return a factory that builds a fresh token-authed Worker + APIClient.

    Each call creates a new ``User``, a linked ``Worker`` row for the given
    hostname, and a DRF ``Token`` whose value is pre-wired onto the returned
    ``APIClient`` via ``HTTP_AUTHORIZATION``.  Use this for tests that need
    to exercise the token-authenticated heartbeat path without going
    through ``POST /api/enroll/``.
    """
    def _make(hostname: str):
        user = User.objects.create_user(username=f'worker_{hostname}')
        user.set_unusable_password()
        user.save()
        worker = Worker.objects.create(
            hostname=hostname,
            user=user,
            is_active=True,
            approval='accepted',  # an enrolled worker of the pre-approval tests
        )
        token = Token.objects.create(user=user)
        client = APIClient()
        client.credentials(HTTP_AUTHORIZATION=f'Token {token.key}')
        return worker, client, token
    return _make


@pytest.fixture
def seeded_enrollment_key(db):
    """Pin the ``ManagerSettings`` enrollment key to a known canonical value.

    Tests that send valid requests to ``POST /api/enroll/`` depend on the
    DB-backed enrollment key matching ``TEST_ENROLLMENT_KEY_CANONICAL``.
    The migration seeds a random key, so each test that needs a known
    value uses this fixture to overwrite the row.
    """
    from workers.models import ManagerSettings
    row = ManagerSettings.objects.get(pk=1)
    row.enrollment_key = TEST_ENROLLMENT_KEY_CANONICAL
    row.save(
        update_fields=["enrollment_key", "enrollment_key_updated_at"],
    )
    return TEST_ENROLLMENT_KEY_CANONICAL


@pytest.fixture
def ready_runtime_state():
    """Populate ``runtime_state`` so the enroll endpoint's readiness check passes.

    ``runtime_state`` is a module-level singleton with ``manager_id`` and
    ``cert_fingerprint`` fields — both default to ``None`` in the test
    process, which would otherwise trigger the 503 branch.  Save/restore
    the previous values via a yield so stacked tests don't leak state.
    """
    from sethlans_manager import runtime_state
    prev_mid = runtime_state.manager_id
    prev_fp = runtime_state.cert_fingerprint
    runtime_state.manager_id = "00000000-0000-0000-0000-000000000042"
    runtime_state.cert_fingerprint = "ab" * 32
    yield runtime_state
    runtime_state.manager_id = prev_mid
    runtime_state.cert_fingerprint = prev_fp


@pytest.fixture
def reset_enroll_module_state():
    """Clear the enroll view's rate limiter and nonce store between tests.

    Both are process-local in-memory singletons — transactional rollback
    does not reset them.  Tests that enroll multiple workers or that
    exercise the rate-limit/nonce-replay paths need a clean slate.
    """
    from workers.views import enroll as enroll_module
    with enroll_module._rate_limiter._lock:
        enroll_module._rate_limiter._attempts.clear()
    with enroll_module._nonce_store._lock:
        enroll_module._nonce_store._seen.clear()
    yield enroll_module
    with enroll_module._rate_limiter._lock:
        enroll_module._rate_limiter._attempts.clear()
    with enroll_module._nonce_store._lock:
        enroll_module._nonce_store._seen.clear()


@pytest.fixture
def tls_manager(request, transactional_db, reset_enroll_module_state, monkeypatch, tmp_path):
    """A live manager over TLS (``_tls_manager.TlsManager``); ``request.param`` is keep-alive (default on).

    Its enrollment key is ``TEST_ENROLLMENT_KEY_CANONICAL``. The user folders
    of this process point at a scratch home.
    """
    from ._tls_manager import serve
    for name in ('LOCALAPPDATA', 'APPDATA', 'USERPROFILE', 'HOME'):
        monkeypatch.setenv(name, str(tmp_path / 'home'))
    monkeypatch.setenv('NO_PROXY', '127.0.0.1')
    with serve(tmp_path, monkeypatch, TEST_ENROLLMENT_KEY_CANONICAL, keep_alive=getattr(request, 'param', True)) as served:
        yield served


@pytest.fixture
def behind_caddy(monkeypatch):
    """Every test-client request carries Caddy's per-start secret (issue #420).

    Tests that send ``X-Forwarded-For`` are about what the manager does with the
    address; who may set it is tested in ``test_login_rate_limit_forwarded``.
    """
    from django.test.client import RequestFactory
    from shared import proxy_trust

    monkeypatch.setenv(proxy_trust.SECRET_ENV, 'secret-of-this-start')
    original = RequestFactory._base_environ

    def with_secret(self, **request):
        environ = original(self, **request)
        environ[proxy_trust.SECRET_META_KEY] = 'secret-of-this-start'
        return environ

    monkeypatch.setattr(RequestFactory, '_base_environ', with_secret)
