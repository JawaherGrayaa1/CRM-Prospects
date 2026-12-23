"""The signature logo. Each tenant uploads its own; it is decoded and written again as a
PNG, so only pixels are kept, at a size that stays sharp without weighing on the email."""

from __future__ import annotations

import io
import warnings
from dataclasses import dataclass

from PIL import Image

MAX_UPLOAD_BYTES = 2_000_000
MAX_PIXELS = 25_000_000
# Shown at most this big (CSS pixels); stored at twice that for high-density screens.
MAX_WIDTH, MAX_HEIGHT = 165, 90
FORMATS = ("PNG", "JPEG", "WEBP", "GIF")


class LogoError(ValueError):
    pass


@dataclass(frozen=True)
class Logo:
    png: bytes
    width: int  # display size
    height: int


def process(data: bytes) -> Logo:
    if len(data) > MAX_UPLOAD_BYTES:
        raise LogoError("too_large")
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            img = Image.open(io.BytesIO(data), formats=FORMATS)
            if img.width * img.height > MAX_PIXELS:
                raise LogoError("too_large")
            img = img.convert("RGBA")
    except LogoError:
        raise
    except Exception as e:  # Pillow raises many types on broken files
        raise LogoError("not_an_image") from e
    if box := img.getchannel("A").getbbox():  # drop empty margins
        img = img.crop(box)
    img.thumbnail((MAX_WIDTH * 2, MAX_HEIGHT * 2), Image.Resampling.LANCZOS)
    scale = min(MAX_WIDTH / img.width, MAX_HEIGHT / img.height, 1)
    out = io.BytesIO()
    img.save(out, "PNG", optimize=True)
    return Logo(out.getvalue(), max(1, round(img.width * scale)), max(1, round(img.height * scale)))
