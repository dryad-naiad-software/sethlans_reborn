# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""``core/facts.py``: findings, ``.uproject`` facts and the project's plugin names (UP-PF-1, UP-PF-4)."""
import json

import pytest

from tests.unit.blender_addon._fakes import dir_link


def test_a_finding_is_cleaned_and_its_items_are_cut_at_200(plugin):
    """UP-PF-1: control and bidi characters go; 200 items stay and ``more`` counts the rest."""
    facts = plugin.core("facts")
    found = facts.finding(facts.ERROR, "UP-PF-E6", "Save\u202e these\x00 first", [f"/Game/A{n}\n" for n in range(250)])
    assert found.text == "Save these first"
    assert len(found.items) == 200 and found.more == 50
    assert found.items[0] == "/Game/A0"


def _uproject(tmp_path, data, raw=None):
    path = tmp_path / "Shot.uproject"
    path.write_bytes(raw if raw is not None else json.dumps(data).encode("utf-8"))
    return str(path)


@pytest.mark.parametrize(("data", "modules", "plugins", "sethlans"), [
    ({}, False, (), False),
    ({"Modules": []}, False, (), False),
    ({"Modules": [{"Name": "Shot"}]}, True, (), False),
    ({"Plugins": [{"Name": "Zed", "Enabled": True}, {"Name": "Abc", "Enabled": True}, {"Name": "Off", "Enabled": False}]},
     False, ("Abc", "Zed"), False),
    ({"Plugins": [{"Name": "SethlansUnreal", "Enabled": True}]}, False, ("SethlansUnreal",), True),
    ({"Plugins": [{"Name": "SethlansUnreal", "Enabled": False}]}, False, (), False),
    ({"Plugins": [{"Name": "A"}, "text", {"Enabled": True}, {"Name": 5, "Enabled": True}, {"Name": "B", "Enabled": 0}]},
     False, (), False),
    ({"Plugins": [{"Name": "N", "Enabled": 2}, {"Name": "S", "Enabled": "TRUE"}, {"Name": "F", "Enabled": "false"},
                  {"name": "K", "ENABLED": True}, {"Name": "First", "name": "Second", "Enabled": 1.5},
                  {"Name": "Y", "Enabled": "yes"}, {"Name": "O", "Enabled": "On"}, {"Name": "One", "Enabled": "1"},
                  {"Name": "Lead", "Enabled": " 7x"}, {"Name": "Zero", "Enabled": "0"}, {"Name": "No", "Enabled": "no"},
                  {"Name": "Off", "Enabled": "OFF"}, {"Name": "Word", "Enabled": "maybe"},
                  {"Name": "Big", "Enabled": "9" * 5000}, {"Name": "ZeroPad", "Enabled": "0" * 5000 + "1"},
                  {"Name": "Zeros", "Enabled": "0" * 5000}, {"Name": "Arabic", "Enabled": "٣"}]},
     False, ("Big", "First", "K", "Lead", "N", "O", "One", "S", "Y", "ZeroPad"), False),
    ({"Plugins": [{"Name": "MovieRenderPipeline", "Enabled": False}, {"Name": "movierenderpipeline", "Enabled": True},
                  {"Name": "Late", "Enabled": True}, {"Name": "LATE", "Enabled": False}]}, False, ("Late",), False),
    ({"Plugins": [{"Name": "SethlansUnreal", "Enabled": False}, {"Name": "sethlansunreal", "Enabled": True}]},
     False, (), False),
    ({"Modules": [{}], "Modules ": []}, True, (), False),
    ({"Plugins": [{"Name": "sethlansunreal", "Enabled": True}]}, False, ("sethlansunreal",), True),
    ({"modules": [{}], "plugins": [{"Name": "X", "Enabled": True}]}, False, (), False),
    ({"Plugins": "none", "Modules": "none"}, False, (), False),
])
def test_read_uproject(plugin, tmp_path, data, modules, plugins, sethlans):
    """UP-PF-1, E8, W2, N1: read as the engine does (exact ``Plugins``/``Modules``; ``Name``/``Enabled`` without case,
    first match; ``Enabled`` true, a non-zero number, a string that is true, yes or on, or whose leading ASCII digits
    are non-zero (any length; a non-ASCII digit is zero); Sethlans without case); plugins sorted."""
    read = plugin.core("facts").read_uproject(_uproject(tmp_path, data))
    assert (read.has_modules, read.enabled_plugins, read.lists_sethlans) == (modules, plugins, sethlans)


@pytest.mark.parametrize(("key", "value", "expected"), [
    ("AdditionalPluginDirectories", ["Extra", "../Shared", "D:/Abs"], ("Extra", "../Shared", "D:/Abs")),
    ("additionalplugindirectories", ["../Shared", 1], ("../Shared", "1")),
    ("ADDITIONALPLUGINDIRECTORIES", ["a", 1.5, True, False], ("a", "1.5", "true", "false")),
    ("AdditionalPluginDirectories", [], ()), ("AdditionalPluginDirectories", "Extra", ()),
    ("AdditionalPluginDirectories", None, ()), ("AdditionalPluginDirectories", ["Extra", None], ()),
    ("AdditionalPluginDirectories", [["Extra"]], ()), ("AdditionalPluginDirectories", ["a", {"b": "c"}], ())])
def test_additional_plugin_directories_are_read_as_the_engine_reads_them(plugin, tmp_path, key, value, expected):
    """UP-PF-E16: ``TryGetStringArrayField``: the key without case; string, number and true/false elements kept as
    text; the whole array ignored when an element is null, a list or an object (``ProjectDescriptor.cpp``)."""
    read = plugin.core("facts").read_uproject(_uproject(tmp_path, {key: value}))
    assert read.additional_plugin_dirs == expected


def test_read_uproject_keeps_the_first_of_a_repeated_key(plugin, tmp_path):
    """UP-PF-1: the engine's reader keeps the first value of a repeated key."""
    raw = b'{"Modules": [], "Modules": [{}], "Plugins": [{"Name": "A", "Enabled": true}], "Plugins": []}'
    read = plugin.core("facts").read_uproject(_uproject(tmp_path, None, raw))
    assert (read.has_modules, read.enabled_plugins) == (False, ("A",))


def test_read_uproject_accepts_a_byte_order_mark(plugin, tmp_path):
    """UP-PF-1: an editor-saved file with a BOM is read."""
    path = _uproject(tmp_path, None, b"\xef\xbb\xbf" + b'{"Modules": [{}]}')
    assert plugin.core("facts").read_uproject(path).has_modules


@pytest.mark.parametrize("raw", [b"not json", b"[1]", b"\xff\xfe", b"{" + b" " * (1024 * 1024) + b"}",
                                 b"[" + b"9" * 5000 + b"]"],
                         ids=["text", "array", "not-utf8", "over-1-MiB", "huge-number"])
def test_an_unreadable_uproject_is_a_value_error(plugin, tmp_path, raw):
    """UP-PF-1 (E7): malformed, not an object, not UTF-8 or over 1 MiB."""
    with pytest.raises(ValueError):
        plugin.core("facts").read_uproject(_uproject(tmp_path, None, raw))


def test_a_missing_uproject_is_a_value_error_with_the_pre_flight_reason(plugin, tmp_path):
    """UP-PF-1 (E7): the text the pre-flight shows."""
    with pytest.raises(ValueError, match="the .uproject cannot be read"):
        plugin.core("facts").read_uproject(str(tmp_path / "none.uproject"))


def test_job_facts_refuse_an_unknown_config_mode_or_graph_problem(plugin):
    """UP-PF-1: UE 5.8.4 has exactly graph, preset and basic; #745: a reason the pre-flight has no words for."""
    facts = plugin.core("facts")
    for mode in facts.CONFIG_MODES:
        facts.JobFacts(0, "J", True, "", "", mode, None, True, "")
    with pytest.raises(ValueError, match="config_mode"):
        facts.JobFacts(0, "J", True, "", "", "Graph", None, True, "")
    with pytest.raises(ValueError, match="graph_problem"):
        facts.JobFacts(0, "J", True, "", "", "graph", None, True, "Loop")


def _plugin_file(project, *parts, text="{}"):
    path = project.joinpath("Plugins", *parts)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)


def test_project_plugin_names_follow_the_engine_scan(plugin, tmp_path):
    """UP-PF-4 (N1), UP-PF-W2: no depth limit; a plugin folder is not entered; ``Content`` is skipped; ``.uplugin``
    is matched with case; Sethlans is left out; pairs are sorted and say whether Modules is not empty."""
    project = tmp_path / "Shot"
    _plugin_file(project, "Zed", "Zed.uplugin", text='{"Modules": [{"Name": "Zed"}]}')
    _plugin_file(project, "Group", "Alpha", "Alpha.uplugin")
    _plugin_file(project, "a", "b", "c", "d", "e", "Deep.uplugin", text='{"Modules": []}')
    _plugin_file(project, "Zed", "Nested", "Nested.uplugin")
    _plugin_file(project, "Cont", "Content", "Hidden", "Hidden.uplugin")
    _plugin_file(project, "Low", "content", "Hidden2", "Hidden2.uplugin")
    _plugin_file(project, "Two", "A.uplugin")
    _plugin_file(project, "Two", "B.uplugin")
    _plugin_file(project, "Upper", "Upper.UPLUGIN")
    _plugin_file(project, "Bad", "Bad.uplugin", text="not json")
    _plugin_file(project, "SethlansUnreal", "SethlansUnreal.uplugin")
    _plugin_file(project, "Lower", "sethlansunreal.uplugin")
    _plugin_file(project, "Other", "readme.txt")
    _plugin_file(project, "Other", ".uplugin")
    assert plugin.core("facts").project_plugin_names(str(project)) == (
        ("A", False), ("Alpha", False), ("Bad", False), ("Deep", False), ("Zed", True))


def test_project_plugin_names_without_a_plugins_folder(plugin, tmp_path):
    """UP-PF-4 (N1): no ``Plugins/`` gives an empty tuple."""
    assert plugin.core("facts").project_plugin_names(str(tmp_path)) == ()


def test_project_plugin_names_do_not_follow_links(plugin, tmp_path):
    """UP-PF-4 (N1): a link under ``Plugins/`` is not entered."""
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "Linked.uplugin").write_text("{}")
    project = tmp_path / "Shot"
    (project / "Plugins").mkdir(parents=True)
    dir_link(project / "Plugins" / "Link", outside)
    assert plugin.core("facts").project_plugin_names(str(project)) == ()


def test_project_plugin_names_do_not_enter_a_plugins_folder_that_is_a_link(plugin, tmp_path):
    """UP-PF-4 (N1): ``Plugins/`` itself as a link or junction is not entered."""
    outside = tmp_path / "outside"
    (outside / "P").mkdir(parents=True)
    (outside / "P" / "P.uplugin").write_text("{}")
    project = tmp_path / "Shot"
    project.mkdir()
    dir_link(project / "Plugins", outside)
    assert plugin.core("facts").project_plugin_names(str(project)) == ()


def test_project_plugin_names_stop_at_10000_entries(plugin, tmp_path, monkeypatch):
    """UP-PF-4 (N1): the scan visits a bounded number of entries, so the list may be short."""
    facts = plugin.core("facts")
    monkeypatch.setattr(facts, "MAX_PLUGIN_ENTRIES", 7)
    for name in "ABCDE":
        _plugin_file(tmp_path / "Shot", name, f"{name}.uplugin")
    assert facts.project_plugin_names(str(tmp_path / "Shot")) == (("A", False), ("B", False))
