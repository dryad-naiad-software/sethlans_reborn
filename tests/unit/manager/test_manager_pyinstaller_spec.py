# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later

"""Static-analysis regression tests for ``packaging/pyinstaller/manager.spec``.

These tests verify that key data resources are declared in the manager
spec's ``datas`` list and that setup mode, PyMySQL and the packages of the
second step at sign-in are in its ``hiddenimports``. They do NOT invoke PyInstaller itself; the live
build-time guard is the setup-mode smoke (``tools/setup_smoke.py``: its
manager-mode submit runs ``validate_password`` in the frozen manager,
which fails fast if the password resource is missing).
"""

from __future__ import annotations

import ast
import importlib
import runpy
from pathlib import Path

import pytest

PROJECT_ROOT = Path(__file__).resolve().parents[3]
SPEC_PATH = PROJECT_ROOT / "packaging" / "pyinstaller" / "manager.spec"


@pytest.fixture(scope="module")
def spec_text() -> str:
    """Return the manager.spec file contents once for all tests."""
    return SPEC_PATH.read_text(encoding="utf-8")


def test_manager_spec_file_exists():
    """The manager.spec file is present at the expected location."""
    assert SPEC_PATH.is_file(), f"Expected spec at {SPEC_PATH}"


def test_manager_spec_is_parseable_python(spec_text: str):
    """The spec file compiles as Python (no syntax errors).

    PyInstaller spec files ARE Python — they are exec'd by the
    ``pyinstaller`` CLI with ``SPECPATH`` injected into the namespace.
    A syntax error here would fail the build with a confusing
    traceback, so guard against it up front.
    """
    compile(spec_text, str(SPEC_PATH), "exec")


def test_manager_spec_has_spdx_header(spec_text: str):
    """All source files must carry an SPDX license header."""
    assert "SPDX-FileCopyrightText" in spec_text
    assert "SPDX-License-Identifier: GPL-2.0-or-later" in spec_text


def test_manager_spec_bundles_django_common_passwords_resource(
    spec_text: str,
):
    """Issue #196: ``django/contrib/auth/common-passwords.txt.gz`` MUST
    be declared in ``datas=``.

    PyInstaller's static walker copies ``.py`` files inside packages but
    not arbitrary data resources, so without an explicit ``datas`` entry
    the file is silently dropped from the bundle. At runtime
    ``CommonPasswordValidator`` resolves the resource via
    ``importlib.resources``; if it is missing, ``validate_password()``
    raises ``FileNotFoundError`` inside the apply pipeline's
    ``transaction.atomic()`` block and the launcher surfaces it as
    ``apply operational failure: atomic apply failed: FileNotFoundError``.
    """
    # The resource filename must appear somewhere in the spec text
    # (defensive check — gives a clearer assertion than the window walk
    # below if the entry is removed entirely).
    assert "'common-passwords.txt.gz'" in spec_text, (
        "manager.spec must reference 'common-passwords.txt.gz' in "
        "datas= (issue #196)"
    )

    # The filename should appear inside a ``collect_data_files(...)``
    # call targeting ``django.contrib.auth`` — not just in a stray
    # comment. Walk lines and confirm at least one window contains
    # both anchors together. ``datas += collect_data_files(...)`` is
    # the project's idiomatic form (see existing migration / locale
    # declarations), and using ``includes=['common-passwords.txt.gz']``
    # surgically scopes the collection to just that file.
    lines = spec_text.splitlines()
    found = False
    for idx, line in enumerate(lines):
        if "collect_data_files" not in line:
            continue
        # Consider this call and the next several lines (covers
        # multi-line argument lists).
        window = "\n".join(lines[idx:idx + 6])
        if (
            "'django.contrib.auth'" in window
            and "'common-passwords.txt.gz'" in window
        ):
            found = True
            break
    assert found, (
        "manager.spec references 'common-passwords.txt.gz' but not "
        "inside a collect_data_files('django.contrib.auth', ...) call "
        "— the file would not be bundled. Confirm the datas entry is "
        "present and correct (issue #196)."
    )


@pytest.mark.parametrize("package, subdir, template", [
    ("drf_spectacular", "templates", "drf_spectacular/swagger_ui.html"),
    ("django", "views/templates", "csrf_403.html"),
])
def test_manager_spec_bundles_the_templates_the_manager_answers_with(spec_text: str, package, subdir, template):
    """Issue #724: without them ``/api/docs/`` and a refused CSRF check are a 500 in the installed manager."""
    collected = {
        (call.args[0].value, keyword.value.value)
        for call in ast.walk(ast.parse(spec_text))
        if isinstance(call, ast.Call) and isinstance(call.func, ast.Name) and call.func.id == "collect_data_files"
        for keyword in call.keywords
        if keyword.arg == "subdir" and isinstance(call.args[0], ast.Constant)
    }
    assert (package, subdir) in collected
    folder = Path(importlib.import_module(package).__file__).parent / subdir
    assert (folder / template).is_file(), f"{package} no longer keeps {template} in {subdir}"


def _collect_like_pyinstaller(package, includes, excludes):
    """``collect_data_files`` for the patterns used here (PyInstaller is a build dependency)."""
    folder = Path(importlib.import_module(package).__file__).parent
    left_out = {path for pattern in excludes for path in folder.glob(pattern)}
    found = {path for pattern in includes for path in folder.glob(pattern)} - left_out
    return [(str(path), str(path.parent.relative_to(folder.parent))) for path in sorted(found)]


def test_manager_spec_bundles_swagger_ui_with_its_licence_and_notice(spec_text: str, monkeypatch, tmp_path):
    """``/api/docs/`` loads only the manager's own files; the licence asks to pass on the notice as well."""
    monkeypatch.syspath_prepend(str(SPEC_PATH.parent))
    swagger_ui_datas = importlib.import_module("manager_datas").swagger_ui_datas
    datas = swagger_ui_datas(PROJECT_ROOT, _collect_like_pyinstaller)

    folder = Path("drf_spectacular_sidecar/static/drf_spectacular_sidecar/swagger-ui-dist")
    names = {Path(source).name for source, destination in datas if Path(destination) == folder}
    assert {"swagger-ui.css", "swagger-ui-bundle.js", "swagger-ui-standalone-preset.js", "favicon-32x32.png",
            "LICENSE"} <= names
    assert not [name for name in names if name.endswith(".map")]
    [notice] = [Path(source) for source, destination in datas if destination == "licenses"]
    assert "swagger-ui\nCopyright 2020-2021 SmartBear Software Inc.\n" in notice.read_text(encoding="utf-8")

    assert "\ndatas += swagger_ui_datas(PROJECT_ROOT, collect_data_files)\n" in spec_text
    assert "\nhiddenimports += collect_submodules('drf_spectacular_sidecar')\n" in spec_text
    with pytest.raises(SystemExit, match="Licence notice missing"):
        swagger_ui_datas(tmp_path, _collect_like_pyinstaller)


# --- Hidden imports (setup mode, PyMySQL, second step) ---------------------------------
#
# The spec is parsed with ``ast`` rather than grepped, so a name that only
# appears in a comment does not count. The live check that these names land
# in PyInstaller's analysis needs PyInstaller itself (a build dependency),
# so it is not part of the unit suite.


def _hidden_import_sources(spec_text: str) -> tuple[set[str], list[ast.Call]]:
    """Return (hidden-import names, collect_submodules calls).

    Only statements that assign or extend ``hiddenimports`` count; the names
    of ``manager_hidden_names.py`` only when the spec adds them.
    """
    names: set[str] = set()
    calls: list[ast.Call] = []
    for node in ast.walk(ast.parse(spec_text)):
        if isinstance(node, ast.AugAssign):
            target, value = node.target, node.value
        elif isinstance(node, ast.Assign) and len(node.targets) == 1:
            target, value = node.targets[0], node.value
        else:
            continue
        if not (isinstance(target, ast.Name) and target.id == "hiddenimports"):
            continue
        if isinstance(value, ast.List):
            names.update(
                elt.value for elt in value.elts
                if isinstance(elt, ast.Constant) and isinstance(elt.value, str)
            )
        elif (
            isinstance(value, ast.Call)
            and isinstance(value.func, ast.Name)
            and value.func.id == "collect_submodules"
        ):
            calls.append(value)
        elif isinstance(value, ast.Name) and value.id == "HIDDEN_NAMES":
            names.update(runpy.run_path(str(SPEC_PATH.parent / "manager_hidden_names.py"))["HIDDEN_NAMES"])
    return names, calls


def _collected_packages(calls: list[ast.Call]) -> dict[str, ast.Call]:
    return {
        call.args[0].value: call for call in calls
        if call.args and isinstance(call.args[0], ast.Constant)
    }


@pytest.fixture(scope="module")
def hidden_sources(spec_text: str):
    return _hidden_import_sources(spec_text)


@pytest.mark.parametrize("package", ["pymysql", "sethlans_manager", "shared", "django"])
def test_manager_spec_collects_package_submodules(hidden_sources, package: str):
    """PyMySQL and every in-tree / Django submodule are collected."""
    _, calls = hidden_sources
    assert package in _collected_packages(calls), (
        f"manager.spec must add collect_submodules({package!r}) to hiddenimports"
    )


def test_manager_spec_django_collection_is_unfiltered(hidden_sources):
    """A filter on the Django collection could drop django.db.backends.mysql."""
    _, calls = hidden_sources
    call = _collected_packages(calls)["django"]
    assert len(call.args) == 1 and not call.keywords, (
        "collect_submodules('django') must take no filter: the MySQL backend "
        "is loaded by name from DATABASES['default']['ENGINE']"
    )


@pytest.mark.parametrize("module", [
    "pymysql",
    "django.db.backends.mysql",
    "django.db.backends.mysql.base",
    "cryptography.hazmat.primitives.asymmetric.padding",
    "sethlans_manager.settings_base",
    "sethlans_manager.settings_setup",
    "sethlans_manager.mysql_driver",
    "sethlans_manager.db_tls",
    "sethlans_manager.setup_mode",
    "sethlans_manager.setup_mode.entry",
    "sethlans_manager.setup_mode.urls",
    "sethlans_manager.setup_mode.middleware",
    "shared.data_folder",
    "segno",
    "cryptography.fernet",
    "cryptography.hazmat.primitives.kdf.hkdf",
])
def test_manager_spec_names_hidden_import(hidden_sources, module: str):
    """Modules loaded by name at run time are named explicitly."""
    names, _ = hidden_sources
    assert module in names, f"manager.spec hiddenimports must name {module!r}"


@pytest.mark.parametrize("module", [
    "sethlans_manager.settings_base",
    "sethlans_manager.settings_setup",
    "sethlans_manager.mysql_driver",
    "sethlans_manager.db_tls",
    "sethlans_manager.setup_mode.entry",
    "sethlans_manager.setup_mode.urls",
    "sethlans_manager.setup_mode.middleware",
    "shared.data_folder",
])
def test_manager_spec_hidden_import_exists_in_source(module: str):
    """Every in-tree name in the spec is a real module (no stale names)."""
    root = PROJECT_ROOT if module.startswith("shared.") else PROJECT_ROOT / "manager"
    path = root.joinpath(*module.split("."))
    assert path.with_suffix(".py").is_file() or (path / "__init__.py").is_file(), (
        f"{module!r} is named in manager.spec but has no source file"
    )


@pytest.mark.parametrize("package", ["pymysql", "segno"])
def test_manager_requirements_pin_package(package: str):
    """The build venv and the Docker image install manager/requirements.txt: MySQL and the QR picture need these."""
    reqs = (PROJECT_ROOT / "manager" / "requirements.txt").read_text(encoding="utf-8")
    pins = {line.split("==")[0].strip().lower() for line in reqs.splitlines() if "==" in line}
    assert package in pins
