"""Reseller logos: only plain PNG/JPEG/WebP, cleaned of everything else."""

import pytest

from backend.utils import reseller_logos as logos
from tests.reseller_support import jpeg, png, webp


def test_accepts_png_jpeg_and_webp_and_names_them_by_content():
    assert logos.sanitize(png())[1] == "png"
    assert logos.sanitize(jpeg())[1] == "jpg"
    assert logos.sanitize(webp())[1] == "webp"


def test_rejects_svg_and_html_even_with_an_image_name():
    svg = b'<svg xmlns="http://www.w3.org/2000/svg"><script>alert(1)</script></svg>'
    html = b"<!doctype html><html><script>alert(1)</script></html>"
    for payload in (svg, html, b"GIF89a\x01\x00\x01\x00", b"", b"%PDF-1.4"):
        with pytest.raises(logos.LogoRejected):
            logos.sanitize(payload)


def test_rejects_an_oversize_file():
    with pytest.raises(logos.LogoRejected, match="512 KB"):
        logos.sanitize(png(extra=[(b"tEXt", b"x" * (logos.MAX_BYTES + 10))]))


def test_rejects_absurd_dimensions_and_corruption():
    with pytest.raises(logos.LogoRejected):
        logos.sanitize(png(width=50_000, height=1))
    broken = bytearray(png())
    broken[-20] ^= 0xFF  # a CRC no longer matches
    with pytest.raises(logos.LogoRejected):
        logos.sanitize(bytes(broken))
    with pytest.raises(logos.LogoRejected):
        logos.sanitize(png()[:30])
    with pytest.raises(logos.LogoRejected):
        logos.sanitize(webp(extra=[(b"ANIM", b"\x00" * 6)]))


def test_a_png_with_an_html_payload_after_the_end_is_stripped():
    cleaned, _ = logos.sanitize(png(trailing=b"<script>alert(1)</script>"))
    assert b"<script" not in cleaned
    assert cleaned == png()


def test_png_text_chunks_do_not_survive():
    cleaned, _ = logos.sanitize(png(extra=[(b"tEXt", b"Comment\x00<script>x</script>")]))
    assert b"<script" not in cleaned and b"tEXt" not in cleaned


def test_jpeg_metadata_comments_and_trailing_data_are_dropped():
    cleaned, _ = logos.sanitize(jpeg(trailing=b"<html>payload</html>"))
    for needle in (b"<script", b"GPS-SECRET", b"Exif", b"<html>"):
        assert needle not in cleaned
    assert cleaned.startswith(b"\xff\xd8") and cleaned.endswith(b"\xff\xd9")


def test_webp_exif_and_xmp_chunks_are_dropped():
    cleaned, _ = logos.sanitize(webp(extra=[(b"EXIF", b"<script>x</script>"), (b"XMP ", b"<x/>")]))
    assert b"EXIF" not in cleaned and b"<script" not in cleaned and b"XMP " not in cleaned


def test_stored_names_cannot_leave_the_logo_directory(rs):
    cleaned, ext = logos.sanitize(png())
    name = logos.save(7, cleaned, ext)
    assert logos.path_for(name) is not None
    assert logos.media_type(name) == "image/png"
    for bad in ("../../etc/passwd", "7-123.png/../../x", "logo.svg", "7-1234567890.svg", "", None):
        assert logos.path_for(bad) is None
    assert logos.media_type("x.svg") == "application/octet-stream"
    logos.delete(name)
    assert logos.path_for(name) is None
