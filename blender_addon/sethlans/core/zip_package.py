# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
The zip of the project folder: which files go in (BA-ZIP-1, BA-ZIP-2, BA-ZIP-3).

The project folder is the folder of the ``.blend``.  After packing, the
packing child's leftovers that lie inside it are sent in a zip together
with the packed copy (``select``, then ``build``); with none, the packed
``.blend`` is sent alone.  In the zip:

- the packed copy, under the ``.blend``'s own name (``<stem>.blend``);
- each leftover file at its path relative to the project folder, as the
  scene names it; a sequence the child marked brings the files of its
  folder that match it (an image sequence on its last digit run, a volume
  or cache sequence on a digit run right before the extension); a
  ``<UDIM>`` or ``<UVTILE>`` token matches four digits or ``u<n>_v<n>``;
  a cache folder brings its whole tree; anything else only itself;
- nothing else.

Each leftover's path is normalized once (``os.path.normpath``) and only
that form is checked and opened, so a ``link/..`` in it cannot lead out of
the folder.  Left out, and listed under PF-W2 with the reason: a link, a
file that is not a regular file, a name the manager refuses, a second name
equal to another apart from letter case, a missing file, the project
folder itself, the add-on's user folder or connection file.  Leftovers
outside the project folder, and files the scene stores by an absolute path
or by a ``//`` path that climbs above the ``.blend``'s folder (the farm
could not find them in the zip), stay out (``stays_out``, PF-W6).  A file
the main thread listed inside the folder that the zip does not carry (the
child's list was cut, say) is listed as "not zipped" (``not_zipped``).

More than 200,000 entries or 64 GiB of files stop the send.  Nothing here
touches ``bpy``.
"""

import dataclasses
import os

from . import store, zip_writer
from .facts import FileItem
from .paths import ABSOLUTE_TEXT, LEAVES_TEXT, is_under, path_key, route_problem
from .payloads import upload_file_name
from .zip_collect import Collector, identity

OUTSIDE_REASON = "outside the project folder"
NOT_ZIPPED_REASON = "not zipped"
BLEND_NAME_REASON = "the .blend's own name has {problem}"
ROUTE_MARKS = (ABSOLUTE_TEXT, LEAVES_TEXT)


@dataclasses.dataclass
class Selection:
    """What ``select`` decided: ``entries`` (``ZipEntry``, besides the packed copy), ``skipped`` and ``handled``.

    ``handled`` holds the ``path_key`` of every leftover the zip step dealt
    with (zipped or skipped), so PF-W6 does not list it again.  The zip is
    sent only when ``entries`` is not empty (BA-ZIP-1).
    """

    blend_arcname: str
    entries: list = dataclasses.field(default_factory=list)
    skipped: list = dataclasses.field(default_factory=list)
    handled: set = dataclasses.field(default_factory=set)

    @property
    def use_zip(self):
        return bool(self.entries)


def leftover_route(entry):
    """Why a leftover's stored path cannot be followed in the zip (``paths.route_problem``), or ``None``."""
    return route_problem(entry.get('raw', ''), entry.get('library', ''))


def _forbidden(user_folder):
    """The identity of the add-on's connection file, so no link to it is ever zipped."""
    if not user_folder:
        return frozenset()
    try:
        found = identity(os.stat(os.path.join(user_folder, store.STORE_NAME)))
    except (OSError, ValueError):
        return frozenset()
    return frozenset({found}) if found else frozenset()


def select(leftovers, blend_path, user_folder='', packed_size=0, cancel_event=None):
    """The zip's content for the child's ``leftovers`` (report entries); see the module text.

    ``packed_size`` counts toward the 64 GiB.  Raises ``AddonError`` over
    the limits and ``Cancelled`` when ``cancel_event`` is set.
    """
    folder = os.path.dirname(blend_path)
    collector = Collector(folder, user_folder, packed_size, cancel_event, _forbidden(user_folder))
    selection = Selection(upload_file_name(blend_path))
    problem = collector.claim(selection.blend_arcname)
    for entry in leftovers:
        path, kind = os.path.normpath(entry['path']), entry['kind']
        if not is_under(path, folder) or leftover_route(entry):
            continue
        selection.handled.add(path_key(path))
        if problem:
            collector.skip(path, kind, BLEND_NAME_REASON.format(problem=problem))
        else:
            collector.add_leftover(path, kind, entry.get('sequence', ''), entry.get('tree', False))
    selection.entries, selection.skipped = collector.entries, collector.skipped
    return selection


def stays_out(items, blend_path):
    """The items of ``items`` (PF-W2's list) the zip will not carry: outside the folder, absolute, or leaving it."""
    folder = os.path.dirname(blend_path) if blend_path else ''
    out = []
    for item in items:
        if not is_under(item.path, folder):
            reason = f"{item.reason}; {OUTSIDE_REASON}" if item.reason else OUTSIDE_REASON
            out.append(FileItem(item.path, item.kind, reason))
        elif any(mark in item.reason for mark in ROUTE_MARKS):
            out.append(item)
    return tuple(out)


def not_zipped(items, blend_path, selection):
    """The in-folder items of ``items`` (PF-W2's list) the zip does not carry, reason "not zipped" (PF-W2)."""
    covered = set(selection.handled)
    covered.update(path_key(entry.source) for entry in selection.entries)
    covered.update(path_key(item.path) for item in selection.skipped)
    kept = {path_key(item.path) for item in stays_out(items, blend_path)}
    return [FileItem(item.path, item.kind, NOT_ZIPPED_REASON) for item in items
            if path_key(item.path) not in covered and path_key(item.path) not in kept]


def least_size(selection, packed_size):
    """The bytes the zip holds at least: the packed copy and the files it stores as they are.

    Lets the send refuse a zip over the upload limit before writing it.
    """
    return packed_size + sum(e.size for e in selection.entries if zip_writer.is_stored(e.arcname))


def build(selection, packed_copy, packed_size, out_path, cancel_event=None, progress=None):
    """Write the zip: the packed copy first (stored: it is already compressed), then ``entries``; its size."""
    items = [(packed_copy, selection.blend_arcname, packed_size, True, ())]
    items += [(e.source, e.arcname, e.size, zip_writer.is_stored(e.arcname), e.identity) for e in selection.entries]
    return zip_writer.write(items, out_path, cancel_event, progress)
