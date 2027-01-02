# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Management command: ``second_step_off <username>``.

Turns the phone code of one account off, for the only admin who lost their phone and has
no paper codes. It works beside a running manager: the account's sessions end there too.
"""
import logging

from django.contrib.auth import get_user_model
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

from workers.models import Worker
from workers.services.row_locks import lock_own_rows
from workers.services.second_step import state

logger = logging.getLogger(__name__)


class Command(BaseCommand):
    help = "Turn the phone code of an account off. Its password stays, and it is signed out everywhere."

    def add_arguments(self, parser):
        parser.add_argument('username', help="The name the person signs in with.")

    def handle(self, *args, **options):
        username = options['username']
        with transaction.atomic():
            user = lock_own_rows(get_user_model().objects.filter(username=username)).first()
            if user is None:
                raise CommandError(f"There is no account named {username!r}.")
            if Worker.objects.filter(user_id=user.pk).exists():
                raise CommandError(f"{username!r} belongs to a render machine, not to a person.")
            was_on = state.clear(user.pk)
        # The name is left out: one that the terminal cannot show would end a finished command with an error.
        if was_on:
            logger.info("The command second_step_off turned the phone code of user id=%s off.", user.pk)
            self.stdout.write("The phone code is off now. The account signs in with its password alone.")
        else:
            self.stdout.write("The phone code was off already. Nothing was changed.")
