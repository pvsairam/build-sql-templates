"""Validate user-supplied logo bytes and normalize to a compact print mark."""

from io import BytesIO
from pathlib import Path

from PIL import Image


def mark(path):
    p = Path(path)
    if p.stat().st_size > 4000000:
        raise ValueError("PNG exceeds 4 MB")
    with Image.open(p, formats=["PNG"]) as src:
        if src.width * src.height > 4000000 or getattr(src, "is_animated", False):
            raise ValueError("Use a static PNG under four megapixels")
        rgba = src.convert("RGBA")
        bg = Image.new("RGB", rgba.size, "white")
        bg.paste(rgba, mask=rgba.getchannel("A"))
        bg.thumbnail((156, 40), Image.Resampling.LANCZOS)
        return bg


def pict(path):
    img = mark(path)
    buf = BytesIO()
    img.save(buf, "PNG")
    return (
        rf"{{\pict\pngblip\picw{img.width}\pich{img.height}\picwgoal{img.width * 15}\pichgoal{img.height * 15} "
        + buf.getvalue().hex()
        + "}"
    )


def bitmap(path):
    img = mark(path)
    img.thumbnail((64, 26))
    buf = BytesIO()
    img.save(buf, "BMP")
    return buf.getvalue()
