"""Shared image decoding for local AI models."""

import warnings

from pathlib import Path

import numpy as np
import rawpy

from PIL import Image, ImageOps
from pillow_heif import register_heif_opener


# Register HEIC and HEIF support with Pillow.
register_heif_opener()


STANDARD_EXTENSIONS = frozenset({
    ".jpg", ".jpeg", ".jpe", ".jfif",
    ".jif", ".jfi", ".png", ".bmp",
    ".gif", ".webp", ".tif", ".tiff",
    ".heic", ".heif", ".avif",
})


RAW_EXTENSIONS = frozenset({
    ".raw", ".dng", ".cr2", ".cr3", ".crw",
    ".nef", ".nrw", ".arw", ".srf", ".sr2",
    ".orf", ".rw2", ".raf", ".pef",
    ".srw", ".x3f",
})


SUPPORTED_EXTENSIONS = (
    STANDARD_EXTENSIONS | RAW_EXTENSIONS
)


SUPPORTED_FORMATS = (
    "JPEG", "PNG", "BMP", "GIF",
    "WEBP", "TIFF", "HEIF", "AVIF",
)


# Protect available memory when decoding large images.
MAX_IMAGE_PIXELS = 50_000_000


class ImageDecodeError(Exception):
    """Image could not be safely or completely decoded."""


def check_dimensions(width, height):

    if width * height > MAX_IMAGE_PIXELS:
        raise ImageDecodeError(
            "Image exceeds decoding pixel limit"
        )


def decode_raw(path):
    """Develop a camera RAW photograph in memory."""

    # Read through a file object for Unicode path support.
    with path.open("rb") as source:

        with rawpy.imread(source) as raw:

            check_dimensions(
                raw.sizes.width,
                raw.sizes.height,
            )

            # Half-size development reduces CPU and RAM
            # requirements while retaining useful detail.
            rgb = raw.postprocess(
                half_size=True,
                use_camera_wb=True,
                output_bps=8,
            )

    return rgb


def decode_standard(path):
    """Decode a standard photograph and correct orientation."""

    with warnings.catch_warnings():

        warnings.simplefilter(
            "error", Image.DecompressionBombWarning
        )

        with Image.open(
            path, formats=SUPPORTED_FORMATS
        ) as image:

            check_dimensions(*image.size)

            # A single frame cannot safely represent
            # the contents of a multi-frame image.
            if getattr(image, "n_frames", 1) > 1:
                raise ImageDecodeError(
                    "Multiple image frames"
                )

            image = ImageOps.exif_transpose(image)

            return np.array(
                image.convert("RGB"),
                dtype=np.uint8,
            )


def decode_image(filename):
    """Return decoded RGB pixels without modifying the source."""

    path = Path(filename)
    extension = path.suffix.lower()

    if extension not in SUPPORTED_EXTENSIONS:
        raise ImageDecodeError(
            "Unsupported image extension"
        )

    try:

        if extension in RAW_EXTENSIONS:
            return decode_raw(path)

        return decode_standard(path)

    except (
        OSError,
        ValueError,
        rawpy.LibRawError,
        Image.DecompressionBombError,
        Image.DecompressionBombWarning,
    ) as error:

        raise ImageDecodeError(
            "Image decoding failed"
        ) from error
