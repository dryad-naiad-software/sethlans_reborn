# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""The bodies and answers of the Logs page and of a machine that sends its log (#895)."""

from rest_framework import serializers

from shared.log_lines import LEVELS, MAX_LINES, MAX_TEXT, check_lines

from ..services.worker_logs import STATES
from .strict_fields import StrictBooleanField


class LogLineSerializer(serializers.Serializer):
    """One line of a log; a traceback is one line."""

    at = serializers.DateTimeField(allow_null=True, help_text="UTC, ends in Z; null when the log does not say.")
    level = serializers.ChoiceField(choices=LEVELS, allow_null=True)
    text = serializers.CharField(
        allow_blank=True, max_length=MAX_TEXT, trim_whitespace=False,
        help_text="Plain text, masked. May hold line breaks.")


class _LogLinesField(serializers.ListField):
    """A list of lines, passed on as it is: ``check_lines`` is the one judge of its shape and size."""

    child = LogLineSerializer()

    def to_internal_value(self, data):
        try:
            check_lines(data)
        except ValueError as error:
            raise serializers.ValidationError(str(error)) from None
        return data

    def to_representation(self, data):
        return data


class LogAnswerSerializer(serializers.Serializer):
    """``POST heartbeat/log/``: the newest lines of the machine's own log."""

    id = serializers.UUIDField(help_text="The id of the log_request this answers.")
    lines = _LogLinesField(help_text=f"Oldest first, at most {MAX_LINES} lines and 96 KiB of JSON.")
    cut = StrictBooleanField(help_text="Whether older lines were left out.")

    def to_internal_value(self, data):
        if isinstance(data, dict) and not isinstance(data.get('id', ''), str):
            raise serializers.ValidationError({'id': ["Must be a string."]})  # a UUIDField takes a number too
        return super().to_internal_value(data)


class LogAskedSerializer(serializers.Serializer):
    """``POST heartbeat/{uuid}/log/``."""

    state = serializers.ChoiceField(choices=('waiting',))
    requested_at = serializers.DateTimeField(help_text="When the open request was made, by whoever asked first.")


class MachineLogSerializer(serializers.Serializer):
    """``GET heartbeat/{uuid}/log/``."""

    state = serializers.ChoiceField(
        choices=STATES, help_text="waiting: the machine was asked and has not answered. too_old: its Sethlans cannot "
                                  "send a log. none: there is no copy.")
    requested_at = serializers.DateTimeField(allow_null=True)
    received_at = serializers.DateTimeField(allow_null=True, help_text="The age of the copy; null when there is none.")
    cut = serializers.BooleanField(help_text="Whether older lines were left out.")
    lines = _LogLinesField(help_text="The last copy, whatever the state; oldest first.")


class ManagerLogSerializer(serializers.Serializer):
    """``GET manager-log/``."""

    read_at = serializers.DateTimeField()
    cut = serializers.BooleanField(help_text="Whether older lines were left out.")
    lines = _LogLinesField(help_text="Oldest first.")
