# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
The figures part of an ``InsufficientDiskError`` message (issue #441).

Both caches on a volume (the Unreal project cache and the Blender scene
cache) report a failed reservation with the same figures: what the work
needs, what the disk has free, how much of that other jobs have already set
aside, and how much the worker keeps free; or, when the disk had room and
the cache's own size limit did not, that limit. Each cache names its own
settings section (``[unreal]`` or ``[scenes]``).

The text holds byte counts and setting names only, never a local path: it
goes to the manager as the job's error.
"""
KIB = 1024
MIB = KIB ** 2
GIB = KIB ** 3

_UNITS = ((GIB, 'GiB'), (MIB, 'MiB'), (KIB, 'KiB'))


def size_text(n: int) -> str:
    """``n`` bytes with one decimal in the largest unit whose rounded value reaches 1 (GiB, MiB, KiB),
    else whole bytes; so ``GIB - 1`` is "1.0 GiB", never "1024.0 MiB"."""
    n = max(int(n), 0)
    for unit, name in _UNITS:
        text = f"{n / unit:.1f}"
        if float(text) >= 1:
            return f"{text} {name}"
    return f"{n} bytes"


def setting_text(n: int) -> str:
    """A configured size: whole GiB without a decimal ("20 GiB"), anything else as ``size_text``."""
    if n >= GIB and n % GIB == 0:
        return f"{n // GIB} GiB"
    return size_text(n)


def shortage_text(exc, section: str) -> str:
    """``"it needs …; the disk has … free … and this worker keeps … free ([section] MIN_FREE_GB)."``

    ``exc`` is an ``InsufficientDiskError``; with ``cache_full`` the cache's
    ``CACHE_MAX_GB`` is named instead of the disk figures.
    """
    head = f"it needs {size_text(exc.need)}; "
    if exc.cache_full:
        used = f" and what is already cached takes {size_text(exc.cache_used)}" if exc.cache_used > 0 else ''
        return head + f"the cache may hold {setting_text(exc.budget)} ([{section}] CACHE_MAX_GB){used}."
    held = f" ({size_text(exc.reserved)} of it set aside for other jobs)" if exc.reserved > 0 else ''
    return head + (f"the disk has {size_text(exc.free)} free{held} and this worker keeps "
                   f"{setting_text(exc.min_free)} free ([{section}] MIN_FREE_GB).")
