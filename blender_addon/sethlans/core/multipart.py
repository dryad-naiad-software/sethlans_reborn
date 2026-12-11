# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
A streamed ``multipart/form-data`` body (BA-UP-3), with or without a file.

The body is a list of parts whose total length is known before anything is
sent, so ``Content-Length`` is exact and the file is never read whole into
memory: it goes out in 1 MiB chunks.  Between chunks the cancel event is
checked and ``progress(done, total)`` is called with the bytes sent so far.

The boundary is ``"sethlans-" + secrets.token_hex(16)``.  A part's name and
file name are UTF-8 in a quoted string with ``\\`` and ``"`` escaped and
control characters removed (the manager's parser reads them that way).
"""

import os
import secrets

from .errors import AddonError, Cancelled

CHUNK_SIZE = 1024 * 1024
FILE_CONTENT_TYPE = "application/octet-stream"
CHANGED_TEXT = "The packed file changed while it was sent."


def new_boundary():
    """A fresh boundary: ``sethlans-`` and 32 random hex characters."""
    return "sethlans-" + secrets.token_hex(16)


def _quoted(value):
    """``value`` as a quoted-string parameter, with no control characters."""
    kept = ''.join(ch for ch in value if ch >= ' ' and ch != '\x7f')
    return '"' + kept.replace('\\', '\\\\').replace('"', '\\"') + '"'


class MultipartBody:
    """Text fields and, when given, one file, streamed in order: the fields, then the file.

    The three file arguments are all given or all ``None`` (else ``ValueError``).
    Without a file the body is the field parts and the closing boundary.
    """

    def __init__(self, fields, file_field=None, file_path=None, file_name=None, boundary=None):
        given = [arg is not None for arg in (file_field, file_path, file_name)]
        if any(given) and not all(given):
            raise ValueError("file_field, file_path and file_name are all given or all None")
        self.boundary = boundary or new_boundary()
        self.file_path = os.fspath(file_path) if all(given) else None
        self.file_size = os.path.getsize(self.file_path) if self.file_path is not None else 0
        head = b''.join(self._field_part(name, value) for name, value in fields)
        if self.file_path is not None:
            head += self._file_head(file_field, file_name)
        self._head = head
        # Field parts end in CRLF; after a file the CRLF before the closing boundary is added.
        lead = b"\r\n" if self.file_path is not None else b""
        self._tail = lead + b"--" + self.boundary.encode('ascii') + b"--\r\n"

    @property
    def content_type(self):
        """The request's ``Content-Type`` header value."""
        return f"multipart/form-data; boundary={self.boundary}"

    @property
    def length(self):
        """The exact body length in bytes."""
        return len(self._head) + self.file_size + len(self._tail)

    def _field_part(self, name, value):
        data = str(value).encode('utf-8')
        if self.boundary.encode('ascii') in data:
            raise ValueError("A field value contains the multipart boundary.")
        return (
            f"--{self.boundary}\r\n"
            f"Content-Disposition: form-data; name={_quoted(name)}\r\n\r\n"
        ).encode('utf-8') + data + b"\r\n"

    def _file_head(self, name, file_name):
        return (
            f"--{self.boundary}\r\n"
            f"Content-Disposition: form-data; name={_quoted(name)}; filename={_quoted(file_name)}\r\n"
            f"Content-Type: {FILE_CONTENT_TYPE}\r\n\r\n"
        ).encode('utf-8')

    def send(self, conn, cancel_event=None, progress=None):
        """Send the body on ``conn`` (after its headers); ``Cancelled`` stops between chunks.

        ``progress(done, total)`` is called after each chunk with the body
        bytes sent so far.  A file that changed size while it was sent
        raises ``AddonError`` before more is sent, so the manager never gets
        a body longer than ``Content-Length``.
        """
        total = self.length
        done = 0

        def push(data):
            nonlocal done
            if cancel_event is not None and cancel_event.is_set():
                raise Cancelled()
            conn.send(data)
            done += len(data)
            if progress is not None:
                progress(done, total)

        push(self._head)
        if self.file_path is not None:
            self._send_file(push)
        push(self._tail)
        return done

    def _send_file(self, push):
        sent_file = 0
        with open(self.file_path, 'rb') as handle:
            while True:
                chunk = handle.read(CHUNK_SIZE)
                if not chunk:
                    break
                sent_file += len(chunk)
                if sent_file > self.file_size:
                    raise AddonError(CHANGED_TEXT)
                push(chunk)
        if sent_file != self.file_size:
            raise AddonError(CHANGED_TEXT)
