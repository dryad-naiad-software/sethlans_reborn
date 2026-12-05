# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Register and unregister (BA-AD-4).

``register()`` registers the classes and the ``WindowManager.sethlans``
property group and nothing else (no handler, no timer); then the core
cleans the add-on's user folder: outbox folders older than an hour
(``pack_child.clean_outbox``) and temporary store files left by an
interrupted write (``store.remove_stale_tmp``).

``unregister()`` stops the running task (cancel, join its thread up to 5 s,
kill a packing child), removes the timer, the property and the classes, and
forgets the module memory, so nothing of the add-on is left running.
"""

import bpy

from ..core import pack_child, store
from ..core.errors import StoreRefused
from . import operators, operators_connect, plan, timer
from .panel import SETHLANS_PT_output
from .prefs import SethlansPreferences
from .props import SethlansProps
from .state import STATE

CLASSES = (SethlansProps, SethlansPreferences, SETHLANS_PT_output) + operators.CLASSES + operators_connect.CLASSES


def clean_user_folder():
    """The core's clean-up of the add-on's user folder; a refused or missing folder is left alone."""
    try:
        folder = plan.user_folder()
        if folder is not None:
            pack_child.clean_outbox(folder)
            store.remove_stale_tmp(folder)
    except (StoreRefused, OSError):  # the panel explains a refused folder; enabling never fails on it
        pass


def register():
    for cls in CLASSES:
        bpy.utils.register_class(cls)
    bpy.types.WindowManager.sethlans = bpy.props.PointerProperty(type=SethlansProps)
    clean_user_folder()


def unregister():
    STATE.slot.stop()
    timer.stop()
    del bpy.types.WindowManager.sethlans
    for cls in reversed(CLASSES):
        bpy.utils.unregister_class(cls)
    STATE.reset()
