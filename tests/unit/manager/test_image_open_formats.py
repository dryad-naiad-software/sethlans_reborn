# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
The manager opens pictures only with the readers of the formats a render can
have (#660): a real GIF named ``.png`` is treated like an unreadable file at
every place that opens one, and its reader never runs.
"""
import io
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from django.core.files.uploadedfile import SimpleUploadedFile
from PIL import Image

from workers.constants_sequence import FrameFormat
from workers.image_assembler import _paste_tile
from workers.image_utils import generate_thumbnail
from workers.parent_status_rules import AssemblyError
from workers.services.sequence_frames import FrameRefused, check_frame_file
from workers.views.job_output_upload import store_worker_thumbnail
from workers.views.upload_helpers import validate_upload

SIZE = (16, 16)


def _upload(data, _tmp_path):
    assert validate_upload(SimpleUploadedFile("out.png", data)) == "Uploaded file is not a valid image."


def _worker_thumbnail(data, _tmp_path):
    job = MagicMock()
    assert store_worker_thumbnail(job, SimpleUploadedFile("thumb.png", data)) is None
    job.thumbnail.save.assert_not_called()


def _server_thumbnail(data, _tmp_path):
    field = MagicMock()
    field.name = "out.png"
    field.open.return_value = io.BytesIO(data)
    assert generate_thumbnail(field) is None


def _tile(data, tmp_path):
    path = tmp_path / "tile.png"
    path.write_bytes(data)
    job = SimpleNamespace(output_file=SimpleNamespace(path=str(path)))
    edges = ([0, SIZE[0]], [0, SIZE[1]])
    with pytest.raises(AssemblyError, match="could not be read"):
        _paste_tile(Image.new("RGBA", SIZE), job, (0, 0), edges, "RGBA")


def _sequence_frame(data, _tmp_path):
    with pytest.raises(FrameRefused, match="not a valid PNG") as refused:
        check_frame_file(SimpleUploadedFile("frame.png", data), FrameFormat.PNG, list(SIZE))
    assert refused.value.status == 400


@pytest.mark.parametrize("entry_point, image_format", [
    (_upload, "GIF"), (_worker_thumbnail, "GIF"), (_server_thumbnail, "GIF"), (_tile, "GIF"),
    (_sequence_frame, "GIF"), (_sequence_frame, "JPEG"),  # a sequence frame is a PNG, never another render format
])
def test_other_format_is_refused_without_its_reader(entry_point, image_format, tmp_path, monkeypatch):
    """#660: refused like an unreadable file, and the format's reader is never called."""
    buffer = io.BytesIO()
    Image.new("RGB", SIZE, "red").save(buffer, image_format)
    Image.init()
    factory, accept = Image.OPEN[image_format]
    reader = MagicMock(side_effect=factory)
    monkeypatch.setitem(Image.OPEN, image_format, (reader, accept))

    entry_point(buffer.getvalue(), tmp_path)

    reader.assert_not_called()


@pytest.mark.parametrize("pillow_format", ["PNG", "JPEG", "TIFF", "BMP", "TGA"])
def test_every_render_format_is_still_accepted(pillow_format):
    """#660: naming the readers must not turn away a format a render can have."""
    buffer = io.BytesIO()
    Image.new("RGB", SIZE, "red").save(buffer, pillow_format)

    assert validate_upload(SimpleUploadedFile("out.img", buffer.getvalue())) is None
