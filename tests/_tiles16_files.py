# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
16-bit PNG and TIFF files for the tile join tests (#663, #678), written and
read with ``struct`` and ``zlib`` only, so the expected samples never come
from Pillow's own view of a file.

Samples are big-endian bytes, ``channels * 2`` per pixel, top row first.
"""
import random
import struct
import zlib
from types import SimpleNamespace

from workers.image_assembler import _stitch_tiles

PNG_SIGNATURE = b'\x89PNG\r\n\x1a\n'
COLOUR_TYPES = {1: 0, 2: 4, 3: 2, 4: 6}
CHANNELS = {value: key for key, value in COLOUR_TYPES.items()}


def samples(width, height, channels, seed=1):
    """Random samples: every byte, low ones included, can be told apart."""
    return random.Random(seed).randbytes(width * height * channels * 2)


def crop(data, width, channels, left, right, top, bottom):
    pixel = channels * 2
    return b''.join(data[(y * width + left) * pixel:(y * width + right) * pixel] for y in range(top, bottom))


def chunk(name, data):
    return struct.pack('>I', len(data)) + name + data + struct.pack('>I', zlib.crc32(name + data))


def _paeth(left, up, corner):
    guess = left + up - corner
    return min((left, up, corner), key=lambda value: abs(guess - value))


def _predict(kind, left, up, corner):
    return (0, left, up, (left + up) // 2, _paeth(left, up, corner))[kind]


def write_png(path, width, height, channels, data, chunks=(), depth=16):
    """A PNG whose rows use the five filters in turn; ``chunks`` are ``(name, data)``."""
    bpp = max(1, channels * depth // 8)
    row = width * bpp
    lines, above = bytearray(), bytes(row)
    for y in range(height):
        line, kind = data[y * row:(y + 1) * row], y % 5
        lines.append(kind)
        for i in range(row):
            left = line[i - bpp] if i >= bpp else 0
            corner = above[i - bpp] if i >= bpp else 0
            lines.append((line[i] - _predict(kind, left, above[i], corner)) % 256)
        above = line
    header = struct.pack('>IIBBBBB', width, height, depth, COLOUR_TYPES[channels], 0, 0, 0)
    extra = b''.join(chunk(name, value) for name, value in chunks)
    path.write_bytes(PNG_SIGNATURE + chunk(b'IHDR', header) + extra
                     + chunk(b'IDAT', zlib.compress(bytes(lines))) + chunk(b'IEND', b''))
    return path


def png_chunks(data):
    """``[(name, data)]`` of a PNG file's bytes, checking every CRC."""
    found, at = [], 8
    while at < len(data):
        length, name = struct.unpack('>I4s', data[at:at + 8])
        body = data[at + 8:at + 8 + length]
        assert data[at:at + 12 + length] == chunk(name, body)
        found.append((name, body))
        at += 12 + length
    return found


def read_png(data):
    """``(width, height, channels, depth, interlace, filter kinds, sample bytes)``."""
    chunks = png_chunks(data)
    width, height, depth, colour, _, _, interlace = struct.unpack('>IIBBBBB', chunks[0][1])
    bpp = CHANNELS[colour] * depth // 8
    row = width * bpp
    raw = zlib.decompress(b''.join(body for name, body in chunks if name == b'IDAT'))
    out, above, kinds = bytearray(), bytes(row), set()
    for y in range(height):
        kind = raw[y * (row + 1)]
        line = bytearray(raw[y * (row + 1) + 1:(y + 1) * (row + 1)])
        for i in range(row):
            left = line[i - bpp] if i >= bpp else 0
            corner = above[i - bpp] if i >= bpp else 0
            line[i] = (line[i] + _predict(kind, left, above[i], corner)) % 256
        kinds.add(kind)
        out += line
        above = line
    return width, height, CHANNELS[colour], depth, interlace, kinds, bytes(out)


def _swap(data):
    out = bytearray(len(data))
    out[0::2], out[1::2] = data[1::2], data[0::2]
    return bytes(out)


def write_tiff(path, width, height, channels, data, order='<', compression=1, alpha=2, icc=None, tags=None):
    """A one-strip TIFF of either byte order, not compressed (1) or Deflate (8)."""
    strip = data if order == '>' else _swap(data)
    strip = zlib.compress(strip) if compression == 8 else strip
    entries = {256: (4, [width]), 257: (4, [height]), 258: (3, [16] * channels), 259: (3, [compression]),
               262: (3, [1 if channels == 1 else 2]), 273: (4, [8]), 277: (3, [channels]), 278: (4, [height]),
               279: (4, [len(strip)]), 284: (3, [1])}
    if channels == 4:
        entries[338] = (3, [alpha])
    if icc:
        entries[34675] = (7, icc)
    entries.update(tags or {})
    body = bytearray(strip) + b'\0' * (len(strip) % 2)
    directory = struct.pack(order + 'H', len(entries))
    for tag, (kind, values) in sorted(entries.items()):
        packed = bytes(values) if kind == 7 else struct.pack(f"{order}{len(values)}{'H' if kind == 3 else 'I'}", *values)
        count = len(values)
        if len(packed) > 4:
            at = 8 + len(body)
            body += packed + b'\0' * (len(packed) % 2)
            packed = struct.pack(order + 'I', at)
        directory += struct.pack(order + 'HHI', tag, kind, count) + packed.ljust(4, b'\0')
    mark = b'II' if order == '<' else b'MM'
    path.write_bytes(mark + struct.pack(order + 'HI', 42, 8 + len(body)) + body + directory + bytes(4))
    return path


def tiff_tags(data):
    """``{tag: value}`` of a TIFF's first directory."""
    order = {b'II': '<', b'MM': '>'}[data[:2]]
    at = struct.unpack(order + 'I', data[4:8])[0]
    tags = {}
    for i in range(struct.unpack(order + 'H', data[at:at + 2])[0]):
        entry = data[at + 2 + 12 * i:at + 14 + 12 * i]
        tag, kind, count = struct.unpack(order + 'HHI', entry[:8])
        size = count * {1: 1, 2: 1, 3: 2, 4: 4, 5: 8, 7: 1}[kind]
        value = entry[8:8 + size] if size <= 4 else data[struct.unpack(order + 'I', entry[8:])[0]:][:size]
        if kind in (3, 4):
            value = struct.unpack(f"{order}{count}{'H' if kind == 3 else 'I'}", value)
        tags[tag] = value
    return tags


def read_tiff(data):
    """``(width, height, channels, sample bytes, tags)`` of an uncompressed or Deflate TIFF, no predictor."""
    order, tags = {b'II': '<', b'MM': '>'}[data[:2]], tiff_tags(data)
    assert tags.get(317, (1,)) == (1,)
    strips = [data[start:start + length] for start, length in zip(tags[273], tags[279])]
    if tags[259] == (8,):
        strips = [zlib.decompress(strip) for strip in strips]
    pixels = b''.join(strips)
    return tags[256][0], tags[257][0], tags[277][0], pixels if order == '>' else _swap(pixels), tags


def tile_job(position, path):
    """A stand-in for a DONE tile job at ``(x, y)``; row 0 is the bottom one."""
    return SimpleNamespace(name=f"j_Tile_{position[1]}_{position[0]}", output_file=SimpleNamespace(path=str(path)))


def join_tiles(jobs, size, tile_counts, render_settings):
    """``(bytes, extension)`` of the picture the manager joins from the tile jobs."""
    picture, extension = _stitch_tiles(jobs, size, tile_counts, render_settings)
    with picture:
        return picture.read(), extension


def settings(output_format):
    return {"render.image_settings.file_format": output_format}
