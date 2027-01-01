# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
What the worker's own page says about Unreal on this computer (UL-ENG-2, UL-ENG-4, UL-SH-4).

``notes()`` gives ``[{"level": "warn" | "info" | "ok", "text"}]`` for a system
whose ``system_table`` record says ``page_notes``, else ``[]``:

* why Unreal is off, the reason first and then what to do;
* whether the shared folder with the projects was found;
* that this worker leaves some projects to other computers, and why;
* cards whose driver has no ray tracing in Unreal.

The page is also read from other computers. So no text here names a local
folder or a project: the reason in the worker's log and in its report to the
manager may, and it is never passed on, only recognised (``_OFF``, ``_CAUSES``).
One that is not recognised gives ``_UNKNOWN``. A card that is left out, a share
that cannot be read and a refused setting have their own places on the page
(``cards.warnings``, ``unreal_share.page_note``, ``system_gate.refused_setting``).

Nothing here starts a check: the texts come from what the last heartbeat found.
"""
from typing import Dict, List, Tuple

from sethlans_worker_agent import config_unreal, unreal_bridge, unreal_share
from sethlans_worker_agent.cards import env_brands, unreal_cards, unreal_memory, vulkan_map, vulkan_state
from sethlans_worker_agent.project_archive import owner_lock
from sethlans_worker_agent.unreal_executor import (
    adapter_log, detection, refused_projects, runtime, runner_types, system_gate, system_table, tested_makes, zen_start,
    zen_table)
from sethlans_worker_agent.unreal_executor.windows_values import ray_tracing
from shared.unreal.worker_report import MAX_REFUSED_ASSETS

WARN, INFO, OK = 'warn', 'info', 'ok'
Texts = Tuple[Tuple[str, str], ...]    # (what the reason contains, what the page says); the first match counts

OFF = "Unreal is off: "
_UNKNOWN = "something on this computer keeps it from starting. The worker log says what."
_DRIVER_HELP = "Install or update the graphics driver completely, then restart the worker."
_NO_CARD_HELP = (_DRIVER_HELP + " If the driver is complete, the worker's account may not be allowed to use the card: on "
                 "many systems it must be in the groups render and video.")
_VULKAN_HELP = ("Install or update it, then restart the worker. Its package is called libvulkan1, vulkan-loader or "
                "vulkan-icd-loader.")
_LEFT_OVER = ("something left over from an earlier start of Unreal is in the way. Restart the computer when nobody is "
              "working on it.")
_NO_FIGURES = ("the worker cannot read how much graphics memory each program uses, and without that it cannot tell which "
               "card a render runs on. Install or update the graphics driver completely (for an NVIDIA card with the "
               "program nvidia-smi), then restart the worker.")

# What is wrong with a folder: the engine's or the one for Unreal's work files.
_CAUSES: Texts = (
    ('every account may write to', "other accounts on this computer may change it, its files or a folder above it"),
    ('a group may write to', "other accounts on this computer may change it, its files or a folder above it"),
    ('another account owns', "it, one of its files or a folder above it belongs to another account"),
    ('a file system of type', "it is not on a disk of this computer"),
    ('is not executable', "its programs are not allowed to run, which often happens when an engine is copied"),
    ('set-user-id', "its programs carry special rights, with which Unreal would not keep to the farm's folders"),
    ('has file capabilities', "its programs carry special rights, with which Unreal would not keep to the farm's folders"),
    ('may not run', "the worker's account is not allowed to run its programs"),
    ('no Unreal Engine in this folder', "there is no complete Unreal Engine in it"),
    ('is missing in the engine folder', "there is no complete Unreal Engine in it"),
    ('full path using only', "its path must begin with / and hold only plain letters, digits, '_', '.' and '-'"),
    ('must be a full path', "it must be given as a full path that begins with /"),
    ('not supported', "Sethlans does not work with this version of Unreal Engine"),
)
_ENGINE = ("the Unreal Engine folder set for this worker cannot be used{cause}. The worker log names the folder and what to "
           "change. Sethlans looks at it again every few minutes.")
_WORK_FOLDER = ("the folder for Unreal's work files cannot be used{cause}. The worker log names the folder and what to "
                "change. Then restart the worker.")

_OFF: Texts = (
    (system_gate.ROOT_REASON, "Sethlans runs as root, the account that may change everything on this computer, and Unreal "
                              "Engine does not start that way. Run Sethlans under an ordinary user account."),
    ('invalid SETHLANS_UNREAL_SHARE', "the address of the shared folder with the Unreal projects is not valid. It must look "
                                      "like \\\\server\\folder. Correct it, then restart the worker."),
    (owner_lock.OWNER_LOCK_REASON, "another Sethlans worker on this computer already uses the folder for Unreal's work "
                                   "files. Stop that one, then restart this worker."),
    (detection.NO_ENGINE_PATH_REASON, "the worker does not know where Unreal Engine is on this computer. Enter its folder "
                                      "in the worker's settings (engine_paths; the Sethlans README shows how, under "
                                      "\"Unreal on Linux\"), then restart the worker."),
    ('no usable Unreal Engine', _ENGINE),
    ('SETHLANS_UNREAL_CACHE_DIR', _WORK_FOLDER),
    ('Unreal cache folder cannot be used', _WORK_FOLDER),
    ('cache dir', _WORK_FOLDER),
    (unreal_cards.NO_TICK_REASON, "no graphics card is ticked. Tick one above and save."),
    (env_brands.MIXED_ENV_REASON, "the chosen graphics cards are of more than one brand, which Sethlans does not support. "
                                  "Choose cards of one brand."),
    (unreal_cards.NONE_USABLE_REASON, "none of the ticked graphics cards can be used. The alerts above say why."),
    (unreal_cards.PROBE_FAILED_REASON, "the worker could not find out which graphics cards this computer has. The worker "
                                       "log says why."),
    (unreal_memory.REASON, _NO_FIGURES),
    (runtime.NO_READING_REASON, _NO_FIGURES),
    (vulkan_state.STUCK, "a graphics driver does not answer. Restart the worker, and this computer if that does not help."),
    (vulkan_map.NO_LIBRARY, "Vulkan, a part of the system that Unreal needs, is not installed. " + _VULKAN_HELP),
    (vulkan_map.OLD_LIBRARY, "Vulkan, a part of the system that Unreal needs, is too old. " + _VULKAN_HELP),
    (vulkan_map.NO_DRIVER, "Unreal finds no graphics card it can use. " + _NO_CARD_HELP),
    (unreal_cards.VULKAN_REASON.partition('{')[0], "it cannot use any of the ticked graphics cards. The notes at the cards "
                                                   "above say why."),
    (tested_makes.NOT_TESTED.partition('}')[2].partition('{')[0], "it has not been tested yet on the make of the ticked "
     "graphics cards with this operating system. The notes at the cards above name them. Blender can still use them."),
    (unreal_bridge.MAKE_NOT_CHECKED, "the worker could not check whether Unreal works on the ticked graphics cards. The "
                                     "worker log says why. The worker tries again by itself; if this note stays, restart it."),
    ('Unreal would leave its own folders', "it would write into the folders of this computer's user instead of the farm's "
                                           "own. The worker log says which folder."),
    (zen_table.FOREIGN, "another account on this computer started an Unreal program first, and only one account at a time "
                        "can use Unreal's cache; closing Unreal does not free it. Restart the computer when nobody is "
                        "working on it, or run Sethlans under that account."),
    (zen_start.LOCK_HELD, _LEFT_OVER),
    (zen_start.LOCK_UNREADABLE, _LEFT_OVER),
    (zen_table.OLD_ENTRY, _LEFT_OVER),
    (zen_table.UNREADABLE, _LEFT_OVER),
    (adapter_log.DISABLED_REASON, "it used another graphics card than the ticked one, for two different projects. Restart "
                                  "the worker to try again."),
    (runner_types.SURVIVORS_DISABLED_REASON, "Unreal programs of an earlier render could not be ended. Restart the "
                                             "worker, and this computer if that does not help."),
)
# Before the first checks are through; nobody has to do anything.
_WAITING = "Unreal is not ready yet: the worker is still checking this computer."
_NOT_YET = (vulkan_state.NO_MAP, 'has not run')

SHARE_NOT_SET = ("No shared folder is set for the Unreal projects, so this worker gets no Unreal work. Enter its address in "
                 "the worker's settings (share; the Sethlans README shows how, under \"Unreal on Linux\"), then restart the "
                 "worker.")
SHARE_FOUND = "The shared folder with the Unreal projects was found."
SHARE_HELP = ("The Sethlans README shows two ways to connect the shared folder with the Unreal projects to this computer, "
              "under \"Unreal on Linux\".")

TOO_MANY = OFF + "this worker refuses too many projects. Restart it to try them again."
_REFUSED = (
    ((refused_projects.SYSTEM,), "This computer leaves {projects} to other computers, because the pictures or the sound "
                                 "would not be as on Windows. The worker log names the cause."),
    ((refused_projects.ARCHIVE, refused_projects.OVERLAY), "In the shared folder, the files of {projects} are not the ones "
     "the farm expects. Either the wrong folder is connected, or the files were changed after the project was added. "
     "Correct that, then restart the worker."),
    ((refused_projects.ADAPTER,), "Unreal used another graphics card than the ticked one for {projects}. This computer "
                                  "leaves that work to others until the worker restarts."),
    ((refused_projects.CARD_FAULT, refused_projects.CARD_HANG), "The graphics card stopped answering while it rendered "
     "{projects}. This computer leaves that work to others until the worker restarts."),
)


def _cause(reason: str) -> str:
    return next((f": {text}" for found, text in _CAUSES if found in reason), '')


def off_text(reason: str) -> str:
    """Why Unreal is off, for the page; ``reason`` is the one in the log and the report. '' when there is none."""
    if not reason or reason == system_gate.refused_setting():   # the page shows that setting by itself
        return ''
    if any(found in reason for found in _NOT_YET):
        return _WAITING
    text = next((text for found, text in _OFF if found in reason), _UNKNOWN)
    return OFF + text.replace('{cause}', _cause(reason))


def _share() -> List[Tuple[str, str]]:
    if not config_unreal.SHARE:
        return [(WARN, SHARE_NOT_SET)]
    if unreal_share.page_note():
        return [(INFO, SHARE_HELP)]
    return [(OK, SHARE_FOUND)] if unreal_share.state().reachable else []


def _projects() -> List[Tuple[str, str]]:
    found = [(sum(refused_projects.count(reason) for reason in reasons), text) for reasons, text in _REFUSED]
    return [(WARN, text.format(projects='1 Unreal project' if count == 1 else f'{count} Unreal projects'))
            for count, text in found if count]


def _drivers() -> List[Tuple[str, str]]:
    """From the cached card probe: the page must not wait for another one."""
    found = unreal_cards.current_usable(cached_only=True)
    refused = tested_makes.refused_cards()
    said = ((card.name or 'Graphics card', ray_tracing.driver_note(vulkan_state.entry(card.key)))
            for card in (found[0] if found is not None else ()) if card.key not in refused)
    return [(INFO, text) for text in dict.fromkeys(f"{name}: {note}" for name, note in said if note)]


def notes() -> List[Dict[str, str]]:
    """The notes for the page; ``[]`` while Unreal is switched off, and on a system without them."""
    record = system_table.find()
    if not config_unreal.ENABLED or record is None or not record.page_notes:
        return []
    off = off_text(runtime.last_reason())
    if not off and len(refused_projects.asset_ids()) > MAX_REFUSED_ASSETS:
        off = TOO_MANY
    found = ([(WARN, off)] if off else []) + _share() + _projects() + _drivers()
    return [{'level': level, 'text': text} for level, text in found]
