"""Poster download, square cropping, JPEG compression (<256 KB), and Base64 encoding."""

from __future__ import annotations

import base64
from io import BytesIO
import requests
from PIL import Image, ImageOps

MAX_BASE64_BYTES = 256 * 1024  # Spotify's maximum payload size for cover uploads (256 KB)


def download_image(url: str, timeout: int = 15) -> Image.Image:
    """Download an image from `url` and open it with Pillow."""
    resp = requests.get(url, timeout=timeout)
    resp.raise_for_status()
    return Image.open(BytesIO(resp.content))


def image_to_spotify_base64(
    image: Image.Image,
    target_size: int = 640,
    max_bytes: int = MAX_BASE64_BYTES,
) -> str:
    """Convert a Pillow Image to a square JPEG Base64 string under `max_bytes`.

    Spotify requires raw base64-encoded JPEG data (no data URI prefix)
    with a maximum encoded payload size of 256 KB.
    """
    rgb = ImageOps.exif_transpose(image).convert("RGB")

    for size in (target_size, 512, 400, 300):
        square = ImageOps.fit(
            rgb,
            (size, size),
            method=Image.Resampling.LANCZOS,
            centering=(0.5, 0.35),  # Slightly favor upper center for movie posters
        )
        for quality in (90, 82, 74, 66, 58, 50, 42, 34, 26):
            buffer = BytesIO()
            square.save(buffer, format="JPEG", quality=quality, optimize=True)
            encoded = base64.b64encode(buffer.getvalue()).decode("ascii")
            if len(encoded.encode("ascii")) <= max_bytes:
                return encoded

    raise ValueError(
        f"Unable to compress poster below {max_bytes // 1024} KB (base64 encoded)."
    )


def poster_url_to_base64(url: str, target_size: int = 640) -> str:
    """Download a movie poster URL and return a Spotify-ready Base64 JPEG string."""
    img = download_image(url)
    return image_to_spotify_base64(img, target_size=target_size)
