# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""Moving a deleted account's projects to the acting admin (UR-MG-5)."""
from django.db import IntegrityError, transaction

from ..models import Asset, Project
from ..refusals import Refusal

NAME_LENGTH = 40
MAX_NUMBER = 99
NUMBER_ROOM = len(' 99')
TAG_LENGTH = NAME_LENGTH - 1 - NUMBER_ROOM  # the tag, a number, and at least one character of the name
CLASH_TEXT = "A project of this account could not be given a free name."


def fit(name: str, suffix: str) -> str:
    """``name`` cut so that name and suffix together stay inside 40 characters."""
    return name[:NAME_LENGTH - len(suffix)] + suffix


def candidate_names(name: str, username: str):
    """The name as it is, then ``<name> (<username>)``, then the same with `` 2``, `` 3``, ..."""
    yield name
    tag = f' ({username[:TAG_LENGTH - len(" ()")]})'
    yield fit(name, tag)
    for number in range(2, MAX_NUMBER + 1):
        yield fit(name, f'{tag} {number}')


def _move_one(project_id, name, username, acting_pk, target_pk) -> int:
    for candidate in candidate_names(name, username):
        try:
            with transaction.atomic():
                return Project.objects.filter(pk=project_id, owner_id=target_pk).update(
                    owner_id=acting_pk, name=candidate)
        except IntegrityError:
            continue
    raise Refusal(409, 'name_clash', CLASH_TEXT)


def move_projects(target, acting) -> int:
    """Give every project of ``target`` to ``acting``, in pk order; returns how many moved.

    Every scene in them stops counting as an admin's upload (UR-SC-4): the waiting jobs carry the former
    owner's settings, so the worker's guard stays on, whoever uploaded the scene. Call it inside the caller's
    transaction, which holds the user rows; the scene rows come after the Project rows (an upload waits for
    the user rows, a project delete for its Project row).
    """
    rows = list(Project.objects.filter(owner_id=target.pk).order_by('pk').values_list('pk', 'name'))
    moved = 0
    for project_id, name in rows:
        moved += _move_one(project_id, name, target.username, acting.pk, target.pk)
    Asset.objects.filter(project_id__in=[pk for pk, _ in rows], uploaded_by_admin=True).update(uploaded_by_admin=False)
    return moved
