# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Django's side of the free-space reserve (``sethlans_manager.disk_reserve``).

:class:`RoomUploadHandler` goes first in the upload handlers of a view that
takes files. It stores nothing: it refuses the request before the first
byte is written, or stops it later, with a coded 507. Then the file that was
being written goes at once: Django closes only the finished ones after an error.
"""
from django.conf import settings
from django.core.files.uploadhandler import FileUploadHandler

from sethlans_manager import disk_reserve

from .refusals import Refusal


class DiskFull(Refusal):
    """507 ``disk_full`` with ``Retry-After`` (DRF sends ``wait`` as that header)."""

    wait = disk_reserve.RETRY_AFTER_SECONDS

    def __init__(self):
        super().__init__(507, disk_reserve.DISK_FULL_CODE, disk_reserve.DISK_FULL_TEXT)


class RoomUploadHandler(FileUploadHandler):
    """Keeps ``reserve`` bytes free on the disk of each of ``folders``.

    The size is asked of each folder on its own: a file goes from the first
    to the next by a rename on one disk, and is copied only to another one.
    """

    def __init__(self, request, folders, reserve):
        super().__init__(request)
        self._folders, self._reserve = [folder for folder in folders if folder], reserve
        self._unchecked = 0

    def _check(self, size):
        if not all(disk_reserve.has_room(folder, size, self._reserve) for folder in self._folders):
            raise DiskFull()

    def handle_raw_input(self, input_data, META, content_length, boundary, encoding=None):
        self._check(max(content_length or 0, 0))

    def receive_data_chunk(self, raw_data, start):
        self._unchecked += len(raw_data)
        if self._unchecked >= disk_reserve.CHECK_STEP:
            self._unchecked = 0
            try:
                self._check(0)
            except DiskFull:
                self._drop_unfinished()
                raise
        return raw_data  # for the handlers that store it

    def _drop_unfinished(self):
        for handler in self.request.upload_handlers:
            unfinished = getattr(handler, 'file', None)
            if unfinished is not None:
                unfinished.close()  # a temporary file is removed with it

    def file_complete(self, file_size):
        return None


def for_scenes(request):
    """The handler for scenes, which are stored on the disk of the temporary upload folder."""
    return RoomUploadHandler(request, [settings.FILE_UPLOAD_TEMP_DIR], disk_reserve.RESERVE_FOR_UPLOADS)


def for_results(request):
    """The handler for a worker's files, which end up in the media folder."""
    return RoomUploadHandler(request, [settings.FILE_UPLOAD_TEMP_DIR, settings.MEDIA_ROOT],
                             disk_reserve.RESERVE_FOR_RESULTS)
