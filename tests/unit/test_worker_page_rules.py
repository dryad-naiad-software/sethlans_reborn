# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""Rules the files of the worker's own page must keep (#884): the web app's colours, nothing from outside."""
import re
from pathlib import Path

from sethlans_worker_agent.web_ui import static_files

ROOT = Path(__file__).resolve().parents[2]
STATIC = Path(static_files.STATIC_DIR)
TOKENS = ROOT / "manager" / "frontend" / "src" / "styles" / "_tokens.scss"
# The picture a phone scans when its owner turns on the phone code: the worker page shows no such picture.
ONLY_IN_THE_WEB_APP = {"--qr-ink", "--qr-paper"}


def _read(name):
    return (STATIC / name).read_text(encoding="utf-8")


def _tokens(text):
    return dict(re.findall(r"^\s*(--[a-z-]+):\s*([^;]+);", text, re.MULTILINE))


def test_the_page_uses_the_colours_of_the_web_app():
    """#884: the two lists of colour tokens are equal but for the named ones, so the two pages cannot drift apart."""
    web_app = _tokens(TOKENS.read_text(encoding="utf-8"))

    assert ONLY_IN_THE_WEB_APP <= set(web_app)
    assert _tokens(_read("app.css")) == {name: web_app[name] for name in web_app if name not in ONLY_IN_THE_WEB_APP}


def test_colours_are_written_only_in_the_tokens():
    """#884: a fixed colour is unreadable in one of light and dark; only shadows are written out."""
    rules = re.sub(r"(?m)^\s*--[a-z-]+:.*$|box-shadow:[^;]+;|dialog::backdrop[^}]+}", "", _read("app.css"))

    assert re.findall(r"#[0-9a-fA-F]{3,8}\b|\b(?:rgb|hsl)a?\(", rules) == []


def test_every_file_the_page_names_is_served():
    """#884: a file that is not in the fixed list, or not on disk, would be missing from the page."""
    named = re.findall(r'(?:src|href)="([^"#]+)"', _read("index.html")) + re.findall(r"url\(([^)]+)\)", _read("app.css"))

    assert named and {f"/{name}" for name in named} <= set(static_files.FILES)
    assert all((STATIC / name).is_file() for name, _type in static_files.FILES.values())
    on_disk = {path.relative_to(STATIC).as_posix() for path in STATIC.rglob("*") if path.is_file()}
    assert on_disk == {name for name, _type in static_files.FILES.values()}


def test_the_page_has_no_inline_code_and_names_no_other_host():
    """#884: the content security policy refuses inline code, and the page asks nothing from outside."""
    markup = _read("index.html")
    assert re.findall(r"\son[a-z]+=|\sstyle=|<style|<script(?! src=)", markup) == []
    for name, _type in static_files.FILES.values():
        if name.endswith((".html", ".css", ".js")):
            text = _read(name)
            assert re.findall(r"https?://|innerHTML|insertAdjacentHTML|\beval\(|document\.write", text) == [], name


def test_the_fonts_come_with_their_licence():
    """#884: the fonts are shipped with the worker, so their licence text is too."""
    text = _read("fonts/LICENSE.txt")

    assert "Fjalla One" in text and "Source Sans 3" in text and "SIL OPEN FONT LICENSE Version 1.1" in text
