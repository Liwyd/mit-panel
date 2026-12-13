"""Hand-built minimal images for the logo tests (no Pillow in this project)."""

import struct
import zlib


def _chunk(kind: bytes, body: bytes) -> bytes:
    return struct.pack(">I", len(body)) + kind + body + struct.pack(">I", zlib.crc32(kind + body) & 0xFFFFFFFF)


def png(width=2, height=2, extra: list[tuple[bytes, bytes]] | None = None, trailing: bytes = b"") -> bytes:
    header = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    row = b"\x00" + b"\xff\x00\x00" * width
    chunks = [_chunk(b"IHDR", header)]
    for kind, body in extra or []:
        chunks.append(_chunk(kind, body))
    chunks.append(_chunk(b"IDAT", zlib.compress(row * height)))
    chunks.append(_chunk(b"IEND", b""))
    return b"\x89PNG\r\n\x1a\n" + b"".join(chunks) + trailing


def jpeg(width=2, height=2, comment: bytes | None = b"<script>alert(1)</script>", trailing: bytes = b"") -> bytes:
    def seg(marker: int, body: bytes) -> bytes:
        return b"\xff" + bytes([marker]) + struct.pack(">H", len(body) + 2) + body

    out = b"\xff\xd8"
    out += seg(0xE0, b"JFIF\x00\x01\x01\x00\x00\x01\x00\x01\x00\x00")
    out += seg(0xE1, b"Exif\x00\x00GPS-SECRET")
    if comment is not None:
        out += seg(0xFE, comment)
    out += seg(0xC0, struct.pack(">BHHB", 8, height, width, 1) + b"\x01\x11\x00")
    out += seg(0xDA, b"\x01\x01\x00\x00\x3f\x00") + b"\x12\x34\x56"
    return out + b"\xff\xd9" + trailing


def webp(width=2, height=2, extra: list[tuple[bytes, bytes]] | None = None) -> bytes:
    bits = (width - 1) | ((height - 1) << 14)
    lossless = b"\x2f" + struct.pack("<I", bits) + b"\x00\x00\x00"
    chunks = [(b"VP8L", lossless)] + list(extra or [])
    body = b""
    for kind, data in chunks:
        body += kind + struct.pack("<I", len(data)) + data + (b"\x00" if len(data) & 1 else b"")
    return b"RIFF" + struct.pack("<I", 4 + len(body)) + b"WEBP" + body
