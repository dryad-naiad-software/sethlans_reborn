# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""The clean pre-flight world the pre-flight tests change one field of (UP-PF-2..4, test 14). Not a test module."""
import dataclasses
import importlib
import os

VERSION = "5.8.4-58902052+++UE5+Release-5.8"
ROOT = r"\\nas\sethlans"
PROJECT_DIR = os.path.join(os.sep, "projects", "Shot")
PROJECT_FILE = os.path.join(PROJECT_DIR, "Shot.uproject")
PRESET_TEXT = ("{job}: the farm needs a map, a sequence and a saved, unchanged preset or graph. "
               "Save the job's settings as a preset asset.")


class World:
    """One clean editor, plan, connection and settings; ``run`` evaluates them with fields changed."""

    def __init__(self, plugin, tmp_path):
        self.plugin = plugin
        self.facts_mod, self.pre = plugin.core("facts"), plugin.core("preflight")
        self.share = str(tmp_path / "share")
        self.connection = plugin.core("store").Connection("https://192.0.2.10:8080", "ab" * 32, "sbt_" + "t" * 43)
        self.settings = plugin.core("settings").Settings(self.share)
        self.facts = self.facts_mod.EditorFacts(
            VERSION, PROJECT_FILE, PROJECT_DIR, build_stamp=importlib.import_module("sethlans_unreal._build").SOURCE_DIGEST,
            jobs=(self.job(0), self.job(1)))
        self.plan = self.facts_mod.SendPlan(1, "new", "My Project", "", "", "zip", "", (0, 1), "0.0.0", ROOT, "0.0.0")

    def job(self, index, **changes):
        base = self.facts_mod.JobFacts(index, f"Cine{index}", True, "/Game/Maps/Main.Main", f"/Game/Seq/S{index}.S{index}",
                                       "preset", "/Game/Presets/P.P", True, "")
        return dataclasses.replace(base, **changes)

    def uproject(self, farm_plugins=True, **changes):
        """A readable ``.uproject``; the farm's plugins are listed enabled unless ``farm_plugins`` is false."""
        extra = changes.pop("enabled_plugins", ())
        listed = (*self.plugin.core("rules").FARM_PLUGINS, *extra) if farm_plugins else extra
        return dataclasses.replace(self.facts_mod.UprojectFacts(False, listed, False), **changes)

    def run(self, facts=None, plan=None, settings=None, connection="clean", **kwargs):
        facts = dataclasses.replace(self.facts, **(facts or {}))
        plan = dataclasses.replace(self.plan, **(plan or {}))
        settings = dataclasses.replace(self.settings, **(settings or {}))
        connection = self.connection if connection == "clean" else connection
        return self.pre.evaluate(facts, plan, connection, settings, system=kwargs.pop("system", "linux"), **kwargs)
