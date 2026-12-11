# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""``core/rules.py`` agrees with the farm's own rules, case by case (UP-PF-1, UP-ZIP-2, UP-UI-7, test 13)."""
from shared.unreal import builds, share_paths, unc, validation

OBJECT_PATHS = [
    "/Game/Maps/Main.Main", "/Game/Maps/Main", "/Game/A", "/Game/Sub-Dir/Map_1.Map_1", "/Game/Maps/Main.Main\n",
    "Game/Maps/Main", "/Game/Ma ps/Main", "/Game/" + "a" * 600, 12, None, "/Game/ü/x", "/G ame/x", "/Game/Maps/Main.Main.X",
    "/Game//x", "/", "/Game/Maps/Main.", "/Game_1/A-b/c",
]
UPROJECTS = [
    "Proj/Proj.uproject", "Proj.uproject", "a/b/c/D.uproject", "a/b/c/d/E.uproject", "/Proj/P.uproject",
    "Pro\\j/P.uproject", "Proj /P.uproject", "Proj./P.uproject", "..", "My Proj/My_Proj.uproject",
    "Proj/1Proj.uproject", "Proj/P.UPROJECT", "", None, "x" * 300 + ".uproject", "./P.uproject", "_a/b.uproject",
    "Proj/P.uproject\n",
]
BUILDS = [
    "5.8.4-58902052", "5.8.4-0", "05.8.4-1", "5.8.4-58902052\n", "5.8.4", "x", 5, "5.8.4-58902052+++UE5",
    "999.999.9999-999999999999", "1000.1.1-1", "5.08.4-1", "5.8.4-01", None,
]
RELPATHS = [
    ("sethlans-uploads", "dir", None), ("a/b.zip", "file", ".zip"), ("a/b.ZIP", "file", ".zip"),
    (".zip", "file", ".zip"), ("a\\b", "dir", None), ("/a", "dir", None), ("//a/b", "dir", None),
    ("C:/a", "dir", None), ("a/../b", "dir", None), ("a//b", "dir", None), ("con.txt/x", "dir", None),
    ("a/b ", "dir", None), ("a/b~1", "dir", None), ("a" * 256, "dir", None), ("/".join("a" * 21), "dir", None),
    ("", "dir", None), ("a\x01b", "dir", None), ("x", "bogus", None), (5, "dir", None), ("a/b.txt", "file", ".zip"),
    ("COM1", "dir", None), ("a/Ünï", "dir", None), ("a/e\u0301", "dir", None), ("a/b.", "dir", None),
    ("a" * 600, "dir", None), ("a/b.zip", "file", None),
]
UNCS = [
    r"\\nas\sethlans", "\\\\nas\\sethlans\\", r"\\nas\sethlans\a\b", "//nas/x", r"C:\x", r"\\\nas\x", r"\\nas",
    r"\\nas\C$", r"\\NAS\Share\Ünï", "\\\\nas\\e\u0301", "\\\\nas\\sethlans\\a ", r"\\192.0.2.5\share",
    "\\\\nas\\sethlans\\\u00df", "", None, r"\\-nas\x", r"\\nas\ipc$", r"\\nas\sethlans\..", "\\\\nas\\sethlans\\\\\\",
    "\\\\nas\\a\x01", r"\\nas\a<b", r"\\nas\a~1", r"\\nas\ a", r"\\nas\a.", "\\\\" + "h" * 300 + "\\s",
]
SHARE_PAIRS = [
    (r"\\NAS\Sethlans", r"\\nas\sethlans"), ("\\\\nas\\\u00df", "\\\\nas\\ss"), ("", r"\\nas\s"), (r"\\nas\s", "bad"),
    (r"\\fileserver\s", r"\\fileserver.example\s"), (r"\\nas\s\a", r"\\nas\s"), (None, None), ("\\\\nas\\s\\", r"\\nas\s"),
]
FOLDS = ["\u00df", "abc", "\u00c0\u00c9", "\ufb01", "I\u0131i", "", "Stra\u00dfe"]


def _outcome(fn, *args, **kwargs):
    try:
        return "ok", fn(*args, **kwargs)
    except ValueError:
        return "refused", None


def _unc_view(value):
    return None if value is None else (value.host, value.share, value.rest, value.canonical, value.components())


def _build_view(value):
    return None if value is None else (value.major, value.minor, value.patch, value.changelist, value.series, str(value))


def _check(mirror, original, cases, convert=lambda value: value):
    """Run each case through both; the same refusal or the same value (the case is in the message)."""
    for args, kwargs in cases:
        ours, theirs = _outcome(mirror, *args, **kwargs), _outcome(original, *args, **kwargs)
        assert ours[0] == theirs[0], (args, kwargs, ours, theirs)
        assert convert(ours[1]) == convert(theirs[1]), (args, kwargs)


def _plain(values):
    return [((value,), {}) for value in values]


def test_object_path_agrees_with_the_farm(plugin):
    """UP-PF-1 (E5): the same paths pass and fail, with the same value."""
    _check(plugin.core("rules").validate_object_path, validation.validate_object_path, _plain(OBJECT_PATHS))


def test_uproject_relpath_agrees_with_the_farm(plugin):
    """UP-PF-2 (E7): the same paths pass and fail, with the same value."""
    _check(plugin.core("rules").validate_uproject_relpath, validation.validate_uproject_relpath, _plain(UPROJECTS))


def test_build_agrees_with_the_farm(plugin):
    """UP-PF-1 (E2): the same builds parse, to the same numbers and canonical text."""
    _check(plugin.core("rules").parse_build, builds.parse_build, _plain(BUILDS), _build_view)


def test_editor_build_is_the_text_before_the_first_plus(plugin):
    """UP-PF-1: ``get_engine_version()`` cut at the first ``+``."""
    editor_build = plugin.core("rules").editor_build
    assert editor_build("5.8.4-58902052+++UE5+Release-5.8") == "5.8.4-58902052"
    assert editor_build("5.8.4-58902052") == "5.8.4-58902052" and editor_build("+x") == ""


def test_share_relpath_agrees_with_the_farm(plugin):
    """UP-UI-7, UP-PF-E11: the same share-relative paths pass and fail, with the same normalized value."""
    cases = [((value,), {"kind": kind, "suffix": suffix}) for value, kind, suffix in RELPATHS]
    _check(plugin.core("rules").validate_share_relpath, share_paths.validate_share_relpath, cases)


def test_unc_dir_agrees_with_the_farm(plugin):
    """UP-UI-7, UP-PF-E9: the same roots pass and fail, with the same parts, canonical text and fold."""
    _check(plugin.core("rules").validate_unc_dir, unc.validate_unc_dir, _plain(UNCS), _unc_view)


def test_shares_match_and_fold_component_agree_with_the_farm(plugin):
    """UP-PF-W3, UP-ZIP-2: the same pairs of roots match; the per-character fold is the farm's."""
    rules = plugin.core("rules")
    for a, b in SHARE_PAIRS:
        assert rules.shares_match(a, b) == unc.shares_match(a, b), (a, b)
    for value in FOLDS:
        assert rules.fold_component(value) == unc.fold_component(value), value


def test_the_patterns_and_limits_are_the_farms(plugin):
    """UP-PF-1: the mirror's regular expressions and numbers are the originals', so the cases above are not a sample."""
    rules = plugin.core("rules")
    assert (rules.OBJECT_PATH_RE, rules.OBJECT_PATH_MAX, rules.UPROJECT_MAX) == (
        validation.OBJECT_PATH_RE, validation.OBJECT_PATH_MAX, validation.UPROJECT_MAX)
    assert rules._UPROJECT_FILE.pattern == validation._UPROJECT_FILE.pattern
    assert rules._UPROJECT_DIR.pattern == validation._UPROJECT_DIR.pattern
    assert rules._BUILD.pattern == builds.BUILD_RE
    assert (rules.UNC_MIN_LENGTH, rules.UNC_MAX_LENGTH) == (unc.MIN_LENGTH, unc.MAX_LENGTH)
    assert (rules.REL_MAX_LENGTH, rules.REL_MAX_COMPONENTS, rules.MAX_COMPONENT_LENGTH) == (
        share_paths.MAX_LENGTH, share_paths.MAX_COMPONENTS, share_paths.MAX_COMPONENT_LENGTH)
    for name in ("_HOST", "_DRIVE", "_SHORT_NAME", "_ADMIN_SHARE"):
        assert getattr(rules, name).pattern == getattr(unc, name).pattern, name
    assert rules._DEVICE_NAME.pattern == share_paths._DEVICE_NAME.pattern
    assert (rules._FORBIDDEN_CHARS, rules._BAD_CATEGORIES) == (unc._FORBIDDEN_CHARS, unc._BAD_CATEGORIES)
