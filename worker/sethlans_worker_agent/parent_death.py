# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Linux: a started program ends with the worker (#610, UL-PROC-2).

``PR_SET_PDEATHSIG`` has the kernel send a signal to the program when the
*thread* that started it ends, so the starting thread must wait for it. It
covers the program itself, not what that starts. ``PR_SET_NO_NEW_PRIVS``
keeps set-id programs (``sudo``) from giving it, or anything it starts, more
rights; it cannot be undone.

Both are set in a ``preexec_fn``, the only place between fork and exec. The
worker has other threads, so what runs there must need no lock: ``prctl`` is
looked up before, and nothing is logged. An exception is allowed: the child
ends and ``Popen`` raises ``SubprocessError``.
"""
import os
import signal
from typing import Callable

# linux/prctl.h
PR_SET_PDEATHSIG = 1
PR_SET_NO_NEW_PRIVS = 38


def load_prctl() -> Callable:
    """libc's ``prctl``. Raises ``OSError`` or ``AttributeError``."""
    import ctypes
    prctl = ctypes.CDLL(None, use_errno=True).prctl
    prctl.argtypes = [ctypes.c_int] + [ctypes.c_ulong] * 4
    return prctl


def _end_if_orphaned(parent_pid: int) -> None:
    if os.getppid() != parent_pid:  # the worker died before prctl took effect
        os.kill(os.getpid(), signal.SIGKILL)


def die_with_parent(prctl: Callable, parent_pid: int) -> Callable[[], None]:
    """A ``preexec_fn``; best effort."""

    def preexec() -> None:
        prctl(PR_SET_PDEATHSIG, signal.SIGKILL, 0, 0, 0)
        _end_if_orphaned(parent_pid)

    return preexec


def die_with_parent_unprivileged(prctl: Callable, parent_pid: int) -> Callable[[], None]:
    """A ``preexec_fn`` that also gives up new rights; the start fails when either cannot be set."""

    def preexec() -> None:
        if prctl(PR_SET_NO_NEW_PRIVS, 1, 0, 0, 0) or prctl(PR_SET_PDEATHSIG, signal.SIGKILL, 0, 0, 0):
            raise OSError('prctl')
        _end_if_orphaned(parent_pid)

    return preexec
