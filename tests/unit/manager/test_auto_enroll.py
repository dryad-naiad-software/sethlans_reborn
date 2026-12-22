# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later

"""
Unit tests for ``manager/workers/services/auto_enroll.py``.

Covers:
  - ``_auto_enroll()`` — happy path, RuntimeError guards,
    hostname defaulting, ORM side effects (Worker/User/Token creation),
    manager_url construction from the settings file (``sethlans.ini``).
"""

import pytest
from rest_framework.authtoken.models import Token

from sethlans_manager import runtime_state
from shared.settings_file import settings_path
from workers.models import Worker
from workers.services.auto_enroll import auto_enroll_local_worker


FAKE_MANAGER_ID = "test-mgr-uuid-0001"
FAKE_FINGERPRINT = "bb" * 32
FAKE_HOSTNAME = "test-render-box"
MACHINE_ID = "8f14e45f-ceea-4672-9a2b-7c3d1e0f5a6b"


def _auto_enroll(*args, **kwargs):
    """``auto_enroll_local_worker`` for this computer's machine id (WM-ENR-3)."""
    kwargs.setdefault("machine_id", MACHINE_ID)
    return auto_enroll_local_worker(*args, **kwargs)


# ---- Fixtures -------------------------------------------------------------


@pytest.fixture(autouse=True)
def _set_runtime_state():
    """Populate runtime_state for the duration of each test."""
    prev_mid = runtime_state.manager_id
    prev_fp = runtime_state.cert_fingerprint
    runtime_state.manager_id = FAKE_MANAGER_ID
    runtime_state.cert_fingerprint = FAKE_FINGERPRINT
    yield
    runtime_state.manager_id = prev_mid
    runtime_state.cert_fingerprint = prev_fp


@pytest.fixture(autouse=True)
def _no_bind_env(monkeypatch):
    """No inherited manager host/port env; tests set them explicitly."""
    monkeypatch.delenv("SETHLANS_MANAGER_PORT", raising=False)
    monkeypatch.delenv("SETHLANS_MANAGER_HOST", raising=False)


@pytest.fixture
def manager_ini(tmp_path, settings):
    """Write ``[server] port`` to the settings file.

    The settings file is the unit conftest's per-test
    ``SETHLANS_SETTINGS_FILE``. ``BASE_DIR`` gets a decoy ``manager.ini``
    with another port: the port must come from the settings file only.
    """
    settings.BASE_DIR = tmp_path
    (tmp_path / "manager.ini").write_text("[server]\nport = 7070\n", encoding="utf-8")
    ini_path = settings_path()
    ini_path.parent.mkdir(parents=True, exist_ok=True)
    ini_path.write_text(
        "[server]\nport = 9090\n", encoding="utf-8",
    )
    return ini_path


@pytest.fixture
def no_manager_ini(tmp_path, settings):
    """Point settings.BASE_DIR at tmp_path; no settings file exists."""
    settings.BASE_DIR = tmp_path
    assert not settings_path().exists()
    return tmp_path


# ---- RuntimeError guards --------------------------------------------------


@pytest.mark.django_db
class TestRuntimeGuards:

    def test_raises_when_manager_id_is_none(self):
        runtime_state.manager_id = None
        with pytest.raises(RuntimeError, match="manager_id is None"):
            _auto_enroll(hostname=FAKE_HOSTNAME)

    def test_raises_when_cert_fingerprint_is_none(self):
        runtime_state.cert_fingerprint = None
        with pytest.raises(
            RuntimeError, match="cert_fingerprint.*None",
        ):
            _auto_enroll(hostname=FAKE_HOSTNAME)

    def test_manager_id_checked_before_fingerprint(self):
        runtime_state.manager_id = None
        runtime_state.cert_fingerprint = None
        with pytest.raises(RuntimeError, match="manager_id"):
            _auto_enroll(hostname=FAKE_HOSTNAME)


# ---- Logging --------------------------------------------------------------


@pytest.mark.django_db
def test_no_part_of_the_token_is_logged(mocker, no_manager_ini):
    """#222: auto-enroll logs no part of the token."""
    log = mocker.patch("workers.services.auto_enroll.logger")
    result = _auto_enroll(hostname=FAKE_HOSTNAME)
    assert log.method_calls
    logged = " ".join(str(call) for call in log.method_calls)
    assert result["api_token"][:4] not in logged


# ---- Happy path -----------------------------------------------------------


@pytest.mark.django_db
class TestHappyPath:

    def test_returns_dict_with_expected_keys(self, no_manager_ini):
        result = _auto_enroll(hostname=FAKE_HOSTNAME)
        assert set(result.keys()) == {
            "api_token", "cert_fingerprint", "manager_id",
            "manager_url", "hostname", "worker_uuid", "name",
        }

    def test_cert_fingerprint_matches_runtime(self, no_manager_ini):
        result = _auto_enroll(hostname=FAKE_HOSTNAME)
        assert result["cert_fingerprint"] == FAKE_FINGERPRINT

    def test_manager_id_matches_runtime(self, no_manager_ini):
        result = _auto_enroll(hostname=FAKE_HOSTNAME)
        assert result["manager_id"] == FAKE_MANAGER_ID

    def test_hostname_returned(self, no_manager_ini):
        result = _auto_enroll(hostname=FAKE_HOSTNAME)
        assert result["hostname"] == FAKE_HOSTNAME

    def test_api_token_is_nonempty_string(self, no_manager_ini):
        result = _auto_enroll(hostname=FAKE_HOSTNAME)
        assert isinstance(result["api_token"], str)
        assert len(result["api_token"]) > 0

    def test_api_token_is_40_chars(self, no_manager_ini):
        result = _auto_enroll(hostname=FAKE_HOSTNAME)
        assert len(result["api_token"]) == 40


# ---- Hostname defaulting --------------------------------------------------


@pytest.mark.django_db
class TestHostnameDefault:

    def test_defaults_to_socket_gethostname(
        self, no_manager_ini, mocker,
    ):
        mocker.patch(
            "workers.services.auto_enroll.socket.gethostname",
            return_value="auto-detected-host",
        )
        result = _auto_enroll(hostname=None)
        assert result["hostname"] == "auto-detected-host"

    def test_explicit_hostname_overrides_default(
        self, no_manager_ini,
    ):
        result = _auto_enroll(hostname="explicit-host")
        assert result["hostname"] == "explicit-host"


# ---- ORM side effects -----------------------------------------------------


@pytest.mark.django_db
class TestOrmSideEffects:

    def test_creates_worker_row(self, no_manager_ini):
        _auto_enroll(hostname=FAKE_HOSTNAME)
        assert Worker.objects.filter(
            hostname=FAKE_HOSTNAME,
        ).exists()

    def test_worker_is_accepted(self, no_manager_ini):
        """WM-ENR-3: the local worker is accepted at creation."""
        _auto_enroll(hostname=FAKE_HOSTNAME)
        worker = Worker.objects.get(hostname=FAKE_HOSTNAME)
        assert worker.approval == "accepted"  # WM-ENR-3: the local worker is accepted at creation

    def test_worker_has_user(self, no_manager_ini):
        _auto_enroll(hostname=FAKE_HOSTNAME)
        worker = Worker.objects.get(hostname=FAKE_HOSTNAME)
        assert worker.user is not None
        assert worker.user.username == f"worker_{worker.uuid.hex}"  # WM-NM-2

    def test_creates_drf_token(self, no_manager_ini):
        from rest_framework.authtoken.models import Token
        result = _auto_enroll(hostname=FAKE_HOSTNAME)
        assert Token.objects.filter(key=result["api_token"]).exists()

    def test_worker_user_has_unusable_password(self, no_manager_ini):
        _auto_enroll(hostname=FAKE_HOSTNAME)
        worker = Worker.objects.get(hostname=FAKE_HOSTNAME)
        assert worker.user.has_usable_password() is False

    def test_idempotent_reuses_existing_worker(self, no_manager_ini):
        result1 = _auto_enroll(hostname=FAKE_HOSTNAME)
        result2 = _auto_enroll(hostname=FAKE_HOSTNAME)
        assert Worker.objects.filter(
            hostname=FAKE_HOSTNAME,
        ).count() == 1
        # The user is reused but the token is rotated (issue #221).
        worker = Worker.objects.get(hostname=FAKE_HOSTNAME)
        assert result1["api_token"] != result2["api_token"]
        assert list(
            Token.objects.filter(user=worker.user).values_list(
                "key", flat=True,
            ),
        ) == [result2["api_token"]]


# ---- manager_url construction ---------------------------------------------


@pytest.mark.django_db
class TestManagerUrl:

    def test_uses_loopback_address(self, no_manager_ini):
        result = _auto_enroll(hostname=FAKE_HOSTNAME)
        assert "127.0.0.1" in result["manager_url"]

    def test_default_port_8080_without_ini(self, no_manager_ini):
        result = _auto_enroll(hostname=FAKE_HOSTNAME)
        assert result["manager_url"] == "https://127.0.0.1:8080"

    def test_reads_port_from_manager_ini(self, manager_ini):
        result = _auto_enroll(hostname=FAKE_HOSTNAME)
        assert result["manager_url"] == "https://127.0.0.1:9090"

    def test_url_uses_https_scheme(self, no_manager_ini):
        result = _auto_enroll(hostname=FAKE_HOSTNAME)
        assert result["manager_url"].startswith("https://")

    def test_env_port_beats_the_settings_file(self, manager_ini, monkeypatch):
        """#313: ``SETHLANS_MANAGER_PORT`` wins, as at the manager's start."""
        monkeypatch.setenv("SETHLANS_MANAGER_PORT", "8443")
        result = _auto_enroll(hostname=FAKE_HOSTNAME)
        assert result["manager_url"] == "https://127.0.0.1:8443"

    def test_env_port_without_a_settings_file(self, no_manager_ini, monkeypatch):
        monkeypatch.setenv("SETHLANS_MANAGER_PORT", "8443")
        result = _auto_enroll(hostname=FAKE_HOSTNAME)
        assert result["manager_url"] == "https://127.0.0.1:8443"
