# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
The processes below a root, for code that is about to kill them (#610).

psutil's ``children(recursive=True)`` compares each process it finds with
the root only. Where a dead parent's PID is given to another process (as
Windows does), a stranger's program then looks like a descendant. Here the
walk goes down one level at a time, and a process counts only when it was
not created before its **direct** parent in the walk. In doubt a process is
not listed, and neither is anything below it.
"""
from __future__ import annotations


def processes_below(root) -> list:
    """The ``psutil.Process`` objects below ``root`` (also a ``psutil.Process``), ``root`` not included."""
    found, seen, parents = [], {root.pid}, [root]
    while parents:
        parent = parents.pop()
        try:
            born = parent.create_time()
            children = parent.children()
        except Exception:  # noqa: BLE001 - gone, reused or not readable: nothing below it is listed
            continue
        for child in children:
            try:
                taken = child.pid not in seen and child.create_time() >= born
            except Exception:  # noqa: BLE001 - a doubt
                continue
            if taken:
                seen.add(child.pid)
                found.append(child)
                parents.append(child)
    return found
