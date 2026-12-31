# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""Rules the web app's source must keep for light and dark mode and for a farm without internet (#856)."""
import json
import re
from pathlib import Path

FRONTEND = Path(__file__).resolve().parents[2] / "manager" / "frontend"
APP = FRONTEND / "src" / "app"

_COMMENTS = re.compile(r"/\*.*?\*/|<!--.*?-->|(?<![:'\"/])//[^\n]*", re.DOTALL)
_NAMED = "white|black|red|green|blue|orange|yellow|gr[ae]y|purple|pink|brown"
_COLOUR = re.compile(
    r"#(?:[0-9a-f]{8}|[0-9a-f]{6}|[0-9a-f]{3,4})(?=[\s;,)'\"}])(?!\s*=)"
    r"|\b(?:rgb|hsl)a?\("
    rf"|(?:color|background|border[a-z-]*|fill|stroke|outline)\s*:[^;'\"{{}}]*\b(?:{_NAMED})\b",
    re.IGNORECASE,
)


def _fixed_colours(text):
    return [match.group(0) for match in _COLOUR.finditer(_COMMENTS.sub("", text))]


def _app_files():
    return [path for path in APP.rglob("*") if path.suffix in (".ts", ".html", ".scss", ".css")
            and not path.name.endswith(".spec.ts") and path.name != "api-types.ts"]


def test_the_components_use_colour_tokens_only():
    """#856: a fixed colour is unreadable in one of the two modes; colours live in src/styles/_tokens.scss."""
    files = _app_files()
    assert len(files) > 50, "the components were not found"
    found = {str(path.relative_to(APP)): colours for path in files
             if (colours := _fixed_colours(path.read_text(encoding="utf-8")))}
    assert found == {}


def test_the_colour_search_finds_what_it_should():
    """#856: the rule above is worth nothing when its search misses a way to write a colour."""
    for bad in ("p { color: #fff; }", "border: 1px solid #A1b2c3;", "background: rgba(0, 0, 0, .1)", "x = '#d32f2f'",
                "border-left: 4px solid red;", "<b style='color: white'>"):
        assert _fixed_colours(bad), bad
    for good in ("color: var(--bad);", "<main #content>", "// see #856", "/* was #fff */", "href='/workers#add-worker'"):
        assert not _fixed_colours(good), good


def test_no_page_asks_a_font_service():
    """#856: fonts and icons come from our own bundle, so the pages work without internet."""
    files = [FRONTEND / "src" / "index.html", *(FRONTEND / "src").rglob("*.scss"), *_app_files()]
    for path in files:
        text = path.read_text(encoding="utf-8")
        assert "googleapis" not in text and "gstatic" not in text, path


def test_the_build_carries_the_licences_of_the_fonts():
    """#856: every bundled font package has its licence text among the built files."""
    packages = [name for name in json.loads((FRONTEND / "package.json").read_text(encoding="utf-8"))["dependencies"]
                if name.startswith("@fontsource/")]
    options = json.loads((FRONTEND / "angular.json").read_text(encoding="utf-8"))
    build = next(iter(options["projects"].values()))["architect"]["build"]["options"]
    licences = {asset["input"].removeprefix("node_modules/") for asset in build["assets"]
                if isinstance(asset, dict) and "LICENSE" in asset["glob"]}
    assert packages and licences == set(packages)


def test_the_kept_choice_applies_before_the_first_paint():
    """#856: a plain script in the head reads the key the menu writes; deferred, the wrong colours would flash."""
    index = (FRONTEND / "src" / "index.html").read_text(encoding="utf-8")
    head = index[index.index("<head>"):index.index("</head>")]
    assert '<script src="theme-init.js"></script>' in head
    service = (APP / "core" / "services" / "theme.service.ts").read_text(encoding="utf-8")
    key = re.search(r"THEME_KEY = '([^']+)'", service).group(1)
    assert f"getItem('{key}')" in (FRONTEND / "public" / "theme-init.js").read_text(encoding="utf-8")
