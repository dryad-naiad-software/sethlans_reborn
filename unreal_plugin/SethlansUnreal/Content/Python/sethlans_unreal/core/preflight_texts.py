# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""The words of the pre-flight findings, by code (UP-PF-2..4)."""

TEXTS = {
    'UP-PF-E1': "Connect to a manager first (Tools > Sethlans > Connection…).",
    'UP-PF-E2': "The farm renders Unreal {series} only; this editor is {version}.",
    'UP-PF-E3': "Tick at least one job.",
    'UP-PF-E4': "{job}: the farm needs a map, a sequence and a saved, unchanged preset or graph. "
                "Save the job's settings as a preset asset.",
    'UP-PF-E5': "{job}: '{path}' has characters the farm does not accept (letters, digits, '_' and '-' only).",
    'UP-PF-E6': "Save these first; the farm gets the saved files:",
    'UP-PF-E7': "The project folder or file name cannot be used by the farm: {reason}.",
    'UP-PF-E8': "The project lists the Sethlans plugin. Remove it from the project's plugin list: the plugin is on "
                "for every project by default, and the project should not depend on it.",
    'UP-PF-E9': "The manager has no usable Sethlans share set. An admin sets it on the manager.",
    'UP-PF-E10': "Set and confirm the share folder in Tools > Sethlans > Settings…",
    'UP-PF-E11': "Pick a zip inside the share folder {folder}.",
    'UP-PF-E12': "Pick one project; a new name needs 4 to 40 characters.",
    'UP-PF-E13': "A send is already running.",
    'UP-PF-E15': "{job} uses Basic settings, which the farm cannot render. Switch the job to a Graph or a saved Preset.",
    'UP-PF-E16': "This project loads plugins from folders outside it, which the farm does not get: {folders}. "
                 "Move those plugins into the project's Plugins folder.",
    'UP-PF-E17': "The farm turns the Sethlans plugin off, so the project itself must turn on Movie Render Queue ({names}). "
                 "Enable it in Edit > Plugins (that writes it into the project file) and save.",
    'UP-PF-E18': "{job}: the preset has a Branch or Select node ({found}), which the farm cannot use yet. "
                 "Save a copy of the preset without any such node and use that copy in the job. "
                 "A disabled one counts too. Give the copy one render layer with one renderer and only the settings "
                 "this render needs.",
    'UP-PF-W1': "The farm renders {project} with {farm}; this editor is {editor}.",
    'UP-PF-W2': "This project has C++ code. The zip carries this computer's compiled files; "
                "workers on another OS cannot load them.",
    'UP-PF-W3': "Your share folder {mine} differs from the manager's {theirs}; make sure it is the same folder.",
    'UP-PF-W5': "This plugin is {mine}; the manager offers {theirs}. Download it from the manager's Plugins page.",
    'UP-PF-W6': "The plugin's editor module did not load or is from another build. "
                "Reinstall the plugin from the manager's Plugins page.",
    'UP-PF-N1': "This project uses these plugins; every worker needs them: {names}. Plugins installed in the engine "
                "and on by default (for example from Fab) are not listed; workers need those too.",
    'UP-PF-N4': "Job-level graph variable overrides are not sent.",
    'UP-PF-N5': "{job}: sent without sound (the preset has no audio output).",
}

# UP-PF-E18 for the other graph the farm refuses
SUBGRAPHS_TEXT = ("{job}: the preset uses subgraphs, which the farm cannot use yet. "
                  "Save a copy of the preset without any subgraph node and use that copy in the job. "
                  "A disabled or unconnected one counts too. Give the copy one render layer with one renderer and only "
                  "the settings this render needs.")
