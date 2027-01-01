# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""Every bundle and image carries the licence texts of what is in it, or is not built (issue #903).

``licence_texts.py`` is plain Python, so it runs here against small made-up
packages; the specs and Dockerfiles are read as text.
"""
from __future__ import annotations

import ast
import importlib.util
from importlib.metadata import distributions
from pathlib import Path

import pytest

from .conftest import ALL_SPECS, REPO_ROOT, SPEC_DIR

IMAGES = ["manager", "worker-cpu", "worker-nvidia", "worker-rocm"]


@pytest.fixture
def collector(tmp_path, monkeypatch):
    """The module, seeing only the packages that :func:`install` makes."""
    monkeypatch.syspath_prepend(str(SPEC_DIR))
    spec = importlib.util.spec_from_file_location("_licence_texts_under_test", SPEC_DIR / "licence_texts.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    (tmp_path / "site-packages").mkdir()
    monkeypatch.setattr(module, "distributions", lambda: distributions(path=[str(tmp_path / "site-packages")]))
    monkeypatch.setattr(module, "python_section", lambda: ("Python 3", "text of Python"))
    return module


def install(tmp_path: Path, name: str, **texts: str) -> tuple:
    """A package with these files in its .dist-info folder; returns its entry in an analysis."""
    site, info = tmp_path / "site-packages", f"{name}-1.0.dist-info"
    files = {f"{name}/__init__.py": "", f"{info}/METADATA": f"Metadata-Version: 2.1\nName: {name}\nVersion: 1.0\n",
             **{f"{info}/{file}": text for file, text in texts.items()}}
    for path, text in files.items():
        (site / path).parent.mkdir(parents=True, exist_ok=True)
        (site / path).write_text(text, encoding="utf-8")
    (site / info / "RECORD").write_text("".join(f"{path},,\n" for path in files), encoding="utf-8")
    return name, str(site / name / "__init__.py"), "PYMODULE"


def web_app(tmp_path: Path, text: str) -> Path:
    folder = tmp_path / "dist"
    (folder / "browser").mkdir(parents=True)
    rule = "-" * 80
    (folder / "browser" / "3rdpartylicenses.txt").write_text(
        f'\n{rule}\nPackage: @scope/shown\nLicense: "MIT"\n\n{text}\n\n{rule}\n', encoding="utf-8")
    return folder


def test_what_is_bundled_is_listed_with_its_texts(collector, tmp_path):
    """#903: Python, the bundled packages, the web app's packages and Caddy; not what is only installed."""
    inside = install(tmp_path, "inside", LICENSE="text of inside", NOTICE="notice of inside")
    install(tmp_path, "pyinstaller", COPYING="text of its start program")
    install(tmp_path, "only_installed", LICENSE="text of the other")
    caddy = ("caddy.exe", str(tmp_path / "caddy.exe"), "BINARY")
    link = ("QtCore", "Versions/A/QtCore", "SYMLINK")

    [(name, source, kind)] = collector.licence_entries(
        ([inside], [caddy, link]), str(tmp_path / "work"), web_app(tmp_path, "text of shown"))

    assert (Path(name), kind) == (Path("licenses/THIRD-PARTY-LICENSES.txt"), "DATA")
    text = Path(source).read_text(encoding="utf-8")
    titles = [line.strip() for line in text.split("=" * 80)[0].splitlines()[2:] if line]
    assert titles == ["Python 3", "inside 1.0", "pyinstaller 1.0", "@scope/shown (web app)", "Caddy"]
    for part in ("text of Python", "text of inside", "notice of inside", "text of its start program", "text of shown",
                 "The Caddy Authors"):
        assert part in text


@pytest.mark.parametrize("texts", [{}, {"NOTICE": "a notice"}, {"LicenseRef-Contract.txt": "see the contract"}],
                         ids=["nothing", "only a notice", "only a reference"])
def test_a_bundled_package_without_a_text_stops_the_build(collector, tmp_path, texts):
    """#903: the message names the package and the list to add it to."""
    entry = install(tmp_path, "silent", **texts)
    with pytest.raises(SystemExit, match=r"silent 1\.0.*BY_HAND"):
        collector.licence_entries([[entry]], str(tmp_path / "work"))


def test_a_bundled_file_of_no_known_package_stops_the_build(collector, tmp_path):
    """#903: nobody can say which licence such a file has."""
    install(tmp_path, "known", LICENSE="text")
    stray = tmp_path / "site-packages" / "stray.py"
    stray.write_text("")
    with pytest.raises(SystemExit, match="stray.py"):
        collector.licence_entries([[("stray", str(stray), "PYMODULE")]], str(tmp_path / "work"))


def test_a_web_app_package_without_a_text_stops_the_build(collector, tmp_path):
    """#903: Angular lists a package without a text all the same."""
    with pytest.raises(SystemExit, match="@scope/shown.*BY_HAND"):
        collector.web_app_sections(web_app(tmp_path, ""))


def test_a_package_listed_by_hand_gets_its_texts(collector, tmp_path):
    """#903: PySide6 brings only a reference to Qt's contract; the LGPL 3 comes from here."""
    install(tmp_path, "PySide6_Essentials", **{"LicenseRef-Qt-Commercial.txt": "see the contract"})
    [(_, text)] = collector.package_sections(collector.distributions())
    assert "GNU LESSER GENERAL PUBLIC LICENSE\nVersion 3" in text
    assert "see the contract" not in text


def test_a_remark_by_hand_does_not_replace_the_packages_own_text(collector, tmp_path):
    """#903: psycopg brings its LGPL 3 text; if it ever stops to, the added GPL 3 must not hide that."""
    install(tmp_path, "psycopg")
    with pytest.raises(SystemExit, match="psycopg 1.0"):
        collector.package_sections(collector.distributions())


def test_a_package_without_a_file_list_is_named_as_such(collector, tmp_path):
    """#903: its texts may well be there, so "no licence text" alone would send people the wrong way."""
    entry = install(tmp_path, "listless", LICENSE="text")
    (tmp_path / "site-packages" / "listless-1.0.dist-info" / "RECORD").unlink()
    with pytest.raises(SystemExit, match=r"listless 1\.0 \(it has no file list, RECORD\)"):
        collector.package_sections(collector.distributions())
    with pytest.raises(SystemExit, match=r"without a file list \(RECORD\): listless"):
        collector.licence_entries([[entry]], str(tmp_path / "work"))


def test_libraries_of_the_build_machine_are_listed_or_named_in_the_log(collector, tmp_path, monkeypatch, capsys):
    """#903, #909: with a text they are in the file, without one the build shows them; the recognised are left out."""
    asked = []
    monkeypatch.setattr(collector, "library_sections", lambda files, read: (
        asked.append(files) or [("zlib1g (system library)", "text of zlib")], {"libreadline.so.8"}))
    entry = install(tmp_path, "inside", LICENSE="text")
    libraries = [(name, str(tmp_path / name), "BINARY") for name in ("libreadline.so.8", "libz.so.1", "libssl.so.3", "caddy")]
    [(_, source, _)] = collector.licence_entries([[entry, *libraries]], str(tmp_path / "work"))
    assert asked == [{str(tmp_path / name): name for name in ("libreadline.so.8", "libz.so.1")}]
    assert "text of zlib" in Path(source).read_text(encoding="utf-8")
    assert "without a licence text here: libreadline.so.8\n" in capsys.readouterr().out


def test_every_text_named_by_hand_is_in_the_repository(collector):
    """#903: a wrong name would only show when that package is bundled."""
    entries = [*collector.BY_HAND.values(), *(texts for _, _, texts in collector.BY_FILE_NAME)]
    assert [name for entry in entries for name in entry.files if not (collector.TEXTS / name).is_file()] == []


@pytest.mark.parametrize("bundle", ALL_SPECS)
def test_every_bundle_gets_the_file(bundle):
    """#903: the spec adds the entry after the analysis, before the files are collected."""
    body = [ast.unparse(node) for node in ast.parse(ALL_SPECS[bundle].read_text(encoding="utf-8")).body]
    call = "a.datas += licence_entries((a.scripts, a.pure, a.binaries, a.datas), workpath"
    call += ", web_app=MANAGER_DIR / 'frontend' / 'dist')" if bundle == "manager" else ")"
    assert [line.split("(")[0] for line in body[body.index(call):] if "COLLECT(" in line] == ["coll = COLLECT"]


@pytest.mark.parametrize("image", IMAGES)
def test_every_published_image_gets_the_file(image):
    """#903: after the packages are installed, and in the manager's image with the web app's packages."""
    path = REPO_ROOT / "deploy" / "docker" / image / "Dockerfile"
    if not path.is_file():
        pytest.skip("deploy/ is not in the Docker test image")
    run = "python /packaging/pyinstaller/licence_texts.py /app/licenses"
    run += " --web-app /app/manager/frontend/dist\n" if image == "manager" else "\n"
    assert run in path.read_text(encoding="utf-8").split("pip install")[-1]
