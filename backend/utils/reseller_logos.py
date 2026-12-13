"""Reseller logos: checked, cleaned, stored beside the database, never executed.

A reseller uploads this, and every one of their sub-admins' browsers then loads
it, so it is treated as hostile:

* only PNG, JPEG and WebP are accepted, recognised by their magic bytes (the
  file name and the declared content type are never consulted); SVG, HTML and
  everything else is refused;
* at most 512 KB and 4096 x 4096 pixels;
* the file is parsed structurally and written back out containing only the
  parts needed to draw it. Pillow is not a dependency of this project, so this
  is the equivalent of a re-encode that does not need one: metadata chunks
  (PNG text/EXIF, JPEG APPn/COM, WebP EXIF/XMP) and anything after the image's
  end marker — the places a polyglot or a script payload hides — are dropped;
* it is stored under a server-made name (admin id + timestamp + extension) and
  served with its own content type, `nosniff` and a locked-down CSP
  (backend/api/public/routers.py).
"""

from __future__ import annotations

import os
import re
import struct
import time
import zlib

DATA_DIR = os.environ.get("MITPANEL_DATA_DIR", "/app/data")
LOGO_DIR = os.path.join(DATA_DIR, "reseller_logos")

MAX_BYTES = 512 * 1024
MAX_DIMENSION = 4096

MEDIA_TYPES = {"png": "image/png", "jpg": "image/jpeg", "webp": "image/webp"}
_NAME_RE = re.compile(r"\d{1,12}-\d{9,12}\.(png|jpg|webp)", re.ASCII)

_PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"
_PNG_KEEP = {b"IHDR", b"PLTE", b"tRNS", b"IDAT", b"IEND"}
_PNG_DEPTHS = {0: (1, 2, 4, 8, 16), 2: (8, 16), 3: (1, 2, 4, 8), 4: (8, 16), 6: (8, 16)}
_JPEG_SOF = {0xC0, 0xC1, 0xC2, 0xC3, 0xC5, 0xC6, 0xC7, 0xC9, 0xCA, 0xCB, 0xCD, 0xCE, 0xCF}
# JFIF header and Adobe colour transform are needed to draw the picture; the
# other application segments (EXIF, XMP, ICC, comments) are not.
_JPEG_KEEP_APP = {0xE0, 0xEE}


class LogoRejected(ValueError):
    """The upload is not an acceptable logo; the message says why."""


def _check_dimensions(width: int, height: int) -> None:
    if not (1 <= width <= MAX_DIMENSION and 1 <= height <= MAX_DIMENSION):
        raise LogoRejected(f"The image must be at most {MAX_DIMENSION}x{MAX_DIMENSION} pixels")


# ------------------------------------------------------------------ PNG


def _clean_png(data: bytes) -> bytes:
    out = [_PNG_SIGNATURE]
    pos, size = len(_PNG_SIGNATURE), len(data)
    seen = {"IHDR": False, "IDAT": False, "PLTE": False, "IEND": False}
    color_type = -1
    while pos + 12 <= size:
        (length,) = struct.unpack(">I", data[pos : pos + 4])
        ctype = data[pos + 4 : pos + 8]
        end = pos + 12 + length
        if end > size:
            raise LogoRejected("The PNG file is truncated")
        body = data[pos + 8 : pos + 8 + length]
        (crc,) = struct.unpack(">I", data[end - 4 : end])
        if zlib.crc32(ctype + body) & 0xFFFFFFFF != crc:
            raise LogoRejected("The PNG file is corrupt")
        if not seen["IHDR"]:
            if ctype != b"IHDR" or length != 13:
                raise LogoRejected("The PNG file is malformed")
            width, height, depth, color_type, compression, filt, interlace = struct.unpack(
                ">IIBBBBB", body
            )
            _check_dimensions(width, height)
            if (
                depth not in _PNG_DEPTHS.get(color_type, ())
                or compression != 0
                or filt != 0
                or interlace not in (0, 1)
            ):
                raise LogoRejected("The PNG file is malformed")
            seen["IHDR"] = True
        elif ctype == b"IHDR":
            raise LogoRejected("The PNG file is malformed")
        if not ctype.isalpha():
            raise LogoRejected("The PNG file is malformed")
        if ctype in _PNG_KEEP:
            if seen["IEND"]:
                raise LogoRejected("The PNG file is malformed")
            out.append(data[pos:end])
            if ctype.decode() in seen:
                seen[ctype.decode()] = True
        elif ctype[0:1].isupper():
            # An unknown critical chunk: no viewer could draw this reliably.
            raise LogoRejected("The PNG file uses an unsupported feature")
        pos = end
        if seen["IEND"]:
            break
    if not (seen["IHDR"] and seen["IDAT"] and seen["IEND"]):
        raise LogoRejected("The PNG file is incomplete")
    if color_type == 3 and not seen["PLTE"]:
        raise LogoRejected("The PNG file is malformed")
    return b"".join(out)


# ------------------------------------------------------------------ JPEG


def _clean_jpeg(data: bytes) -> bytes:
    out = [b"\xff\xd8"]
    pos, size = 2, len(data)
    dimensions = False
    scanned = False
    while pos < size:
        if data[pos] != 0xFF:
            raise LogoRejected("The JPEG file is malformed")
        while pos < size and data[pos] == 0xFF:  # fill bytes
            pos += 1
        if pos >= size:
            break
        marker = data[pos]
        pos += 1
        if marker == 0xD9:  # end of image
            if not (dimensions and scanned):
                raise LogoRejected("The JPEG file is incomplete")
            out.append(b"\xff\xd9")
            return b"".join(out)
        if marker in (0x00, 0x01, 0xD8) or 0xD0 <= marker <= 0xD7:
            raise LogoRejected("The JPEG file is malformed")
        if pos + 2 > size:
            raise LogoRejected("The JPEG file is truncated")
        (length,) = struct.unpack(">H", data[pos : pos + 2])
        if length < 2 or pos + length > size:
            raise LogoRejected("The JPEG file is truncated")
        segment = data[pos : pos + length]
        pos += length
        if marker in _JPEG_SOF:
            if length < 8:
                raise LogoRejected("The JPEG file is malformed")
            height, width = struct.unpack(">HH", segment[3:7])
            _check_dimensions(width, height)
            dimensions = True
        if 0xE0 <= marker <= 0xEF and marker not in _JPEG_KEEP_APP:
            continue
        if marker == 0xFE:  # comment
            continue
        out.append(b"\xff" + bytes([marker]) + segment)
        if marker == 0xDA:  # start of scan: copy the entropy-coded data
            if not dimensions:
                raise LogoRejected("The JPEG file is malformed")
            start = pos
            while True:
                found = data.find(b"\xff", pos)
                if found == -1 or found + 1 >= size:
                    raise LogoRejected("The JPEG file is truncated")
                following = data[found + 1]
                if following == 0x00 or 0xD0 <= following <= 0xD7 or following == 0xFF:
                    pos = found + 2 if following != 0xFF else found + 1
                    continue
                pos = found
                break
            out.append(data[start:pos])
            scanned = True
    raise LogoRejected("The JPEG file is truncated")


# ------------------------------------------------------------------ WebP


def _le24(raw: bytes) -> int:
    return raw[0] | (raw[1] << 8) | (raw[2] << 16)


def _webp_dimensions(fourcc: bytes, chunk: bytes) -> tuple[int, int]:
    if fourcc == b"VP8X":
        if len(chunk) < 10:
            raise LogoRejected("The WebP file is malformed")
        return 1 + _le24(chunk[4:7]), 1 + _le24(chunk[7:10])
    if fourcc == b"VP8L":
        if len(chunk) < 5 or chunk[0] != 0x2F:
            raise LogoRejected("The WebP file is malformed")
        (bits,) = struct.unpack("<I", chunk[1:5])
        return (bits & 0x3FFF) + 1, ((bits >> 14) & 0x3FFF) + 1
    if len(chunk) < 10 or chunk[3:6] != b"\x9d\x01\x2a":
        raise LogoRejected("The WebP file is malformed")
    return struct.unpack("<H", chunk[6:8])[0] & 0x3FFF, struct.unpack("<H", chunk[8:10])[0] & 0x3FFF


def _clean_webp(data: bytes) -> bytes:
    (riff_size,) = struct.unpack("<I", data[4:8])
    if riff_size < 12 or riff_size + 8 > len(data):
        raise LogoRejected("The WebP file is truncated")
    body = data[12 : riff_size + 8]
    pos = 0
    chunks: list[tuple[bytes, bytes]] = []
    while pos + 8 <= len(body):
        fourcc = body[pos : pos + 4]
        (length,) = struct.unpack("<I", body[pos + 4 : pos + 8])
        if pos + 8 + length > len(body):
            raise LogoRejected("The WebP file is truncated")
        chunks.append((fourcc, body[pos + 8 : pos + 8 + length]))
        pos += 8 + length + (length & 1)
    kinds = [fourcc for fourcc, _ in chunks]
    if b"ANIM" in kinds or b"ANMF" in kinds:
        raise LogoRejected("Animated images are not supported")
    pictures = [c for c in chunks if c[0] in (b"VP8 ", b"VP8L")]
    if len(pictures) != 1:
        raise LogoRejected("The WebP file is malformed")
    header = next((c for c in chunks if c[0] == b"VP8X"), pictures[0])
    _check_dimensions(*_webp_dimensions(header[0], header[1]))

    kept = bytearray()
    for fourcc, chunk in chunks:
        if fourcc == b"VP8X":
            # Say "no EXIF, no XMP, not animated" about what is left.
            chunk = bytes([chunk[0] & ~(0x08 | 0x04 | 0x02)]) + chunk[1:]
        elif fourcc not in (b"VP8 ", b"VP8L", b"ALPH", b"ICCP"):
            continue
        kept += fourcc + struct.pack("<I", len(chunk)) + chunk + (b"\x00" if len(chunk) & 1 else b"")
    return b"RIFF" + struct.pack("<I", 4 + len(kept)) + b"WEBP" + bytes(kept)


# ------------------------------------------------------------------ public API


def sanitize(content: bytes) -> tuple[bytes, str]:
    """The cleaned image and its extension ("png", "jpg" or "webp").

    Raises LogoRejected for anything that is not a plain PNG/JPEG/WebP."""
    if not content:
        raise LogoRejected("The file is empty")
    if len(content) > MAX_BYTES:
        raise LogoRejected("The file is larger than 512 KB")
    if content.startswith(_PNG_SIGNATURE):
        return _clean_png(content), "png"
    if content.startswith(b"\xff\xd8\xff"):
        return _clean_jpeg(content), "jpg"
    if content[:4] == b"RIFF" and content[8:12] == b"WEBP":
        return _clean_webp(content), "webp"
    raise LogoRejected("Only PNG, JPEG and WebP images are accepted")


def save(admin_id: int, content: bytes, extension: str) -> str:
    """Write an already-sanitized logo and return its file name."""
    if extension not in MEDIA_TYPES:
        raise ValueError("unsupported logo type")
    name = f"{int(admin_id)}-{int(time.time())}.{extension}"
    os.makedirs(LOGO_DIR, exist_ok=True)
    tmp = os.path.join(LOGO_DIR, f".{name}.tmp")
    with open(tmp, "wb") as handle:
        handle.write(content)
    os.replace(tmp, os.path.join(LOGO_DIR, name))
    return name


def path_for(name: str | None) -> str | None:
    """The file behind a stored name, or None. The name must be exactly what
    `save` makes, so nothing a caller supplies can leave the logo directory."""
    if not name or not _NAME_RE.fullmatch(name):
        return None
    path = os.path.join(LOGO_DIR, name)
    return path if os.path.isfile(path) else None


def media_type(name: str | None) -> str:
    if name and _NAME_RE.fullmatch(name):
        return MEDIA_TYPES[name.rsplit(".", 1)[1]]
    return "application/octet-stream"


def delete(name: str | None) -> None:
    path = path_for(name)
    if path:
        try:
            os.remove(path)
        except OSError:
            pass
