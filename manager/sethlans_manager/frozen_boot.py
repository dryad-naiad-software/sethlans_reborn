# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""The frozen manager's start before it serves (``run_manager.py``)."""


def frozen_boot_sequence(dev_mode):
    """Frozen-mode boot: django.setup() before in-process migrations.

    In frozen mode, subprocess-based migrations fail because
    ``sys.executable`` is the frozen binary, not a Python interpreter.
    Boot order: django.setup() -> migrate -> collectstatic.

    Delegates the ``django.setup()`` + logging-configure prologue to
    :func:`sethlans_manager.manage_dispatch.setup_django_for_management`
    so the runtime path and the ``--manage`` dispatch path share a
    single Django-init implementation (#191).
    """
    from sethlans_manager.manage_dispatch import (
        setup_django_for_management,
    )
    from sethlans_manager.migration_runner import (
        run_collectstatic_inprocess,
        run_migrations_inprocess,
    )

    setup_django_for_management()

    run_migrations_inprocess()
    if not dev_mode:
        run_collectstatic_inprocess()
