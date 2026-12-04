# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
The streamed multipart upload body (BA-UP-3).
"""
import re
import threading

import pytest

from blender_addon.sethlans.core.errors import Cancelled
from blender_addon.sethlans.core.multipart import MultipartBody

MIB = 1024 * 1024
FILE_BYTES = bytes(range(256)) * (2 * MIB // 256) + b"tail!"  # 2 MiB + 5: three 1 MiB-or-less chunks


class RecordingConn:
    """Records each ``send``; ``on_send(index)`` runs after each one."""

    def __init__(self, on_send=None):
        self.sent = []
        self.on_send = on_send

    def send(self, data):
        self.sent.append(bytes(data))
        if self.on_send is not None:
            self.on_send(len(self.sent))


@pytest.fixture
def body(tmp_path):
    scene = tmp_path / "packed.blend"
    scene.write_bytes(FILE_BYTES)
    return MultipartBody([("project", "p-1"), ("name", "shot-20261204-090507-3fa9")], "blend_file",
                         scene, "shot.blend")


def _parts(data, boundary):
    """``{name: (headers, content)}`` of a multipart body."""
    pieces = data.split(b"--" + boundary.encode("ascii"))
    assert pieces[0] == b"" and pieces[-1] == b"--\r\n"
    parts = {}
    for piece in pieces[1:-1]:
        head, _, content = piece[2:].partition(b"\r\n\r\n")
        assert content.endswith(b"\r\n")
        name = re.search(rb'name="([^"]+)"', head).group(1).decode()
        parts[name] = (head.decode(), content[:-2])
    return parts


class TestMultipartBody:
    def test_bytes_sent_equal_content_length_in_1_mib_chunks(self, body):
        """BA-UP-3: Content-Length is exact; the file goes out in chunks of at most 1 MiB; parts project, name,
        blend_file (file name, application/octet-stream); boundary sethlans-<32 hex>."""
        conn, progress = RecordingConn(), []
        sent = body.send(conn, threading.Event(), lambda done, total: progress.append((done, total)))
        data = b"".join(conn.sent)
        assert sent == len(data) == body.length
        assert re.fullmatch(r"sethlans-[0-9a-f]{32}", body.boundary)
        assert body.content_type == f"multipart/form-data; boundary={body.boundary}"
        assert [len(chunk) for chunk in conn.sent[1:-1]] == [MIB, MIB, 5]
        parts = _parts(data, body.boundary)
        assert list(parts) == ["project", "name", "blend_file"]
        assert parts["project"][1] == b"p-1"
        head, content = parts["blend_file"]
        assert 'filename="shot.blend"' in head and "Content-Type: application/octet-stream" in head
        assert content == FILE_BYTES
        assert progress[-1] == (body.length, body.length)

    def test_cancel_stops_mid_body(self, body):
        """BA-UP-3 / BA-UP-1: the cancel event is checked between chunks; nothing more is sent after it."""
        cancel = threading.Event()
        conn = RecordingConn(on_send=lambda count: cancel.set() if count == 2 else None)
        with pytest.raises(Cancelled):
            body.send(conn, cancel)
        assert len(conn.sent) == 2  # the field parts and the first file chunk
        assert sum(len(chunk) for chunk in conn.sent) < body.length
        assert not conn.sent[-1].endswith(b"--\r\n")
