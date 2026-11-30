"""Image quality assessment using local computer vision."""

import cv2
import numpy as np

from src.image_decoder import decode_image


QUALITY_VERSION = "opencv-quality-v1"

ANALYSIS_MAX_SIDE = 640

# Provisional quality indicators, not rejection criteria.
LOW_RESOLUTION_THRESHOLD = 480
LOW_SHARPNESS_THRESHOLD = 60.0
LOW_CONTRAST_THRESHOLD = 10.0
DARK_IMAGE_THRESHOLD = 35.0
BRIGHT_IMAGE_THRESHOLD = 220.0


def assess_rgb(rgb):
    """Measure image quality without modifying source pixels."""

    if (
        rgb.ndim != 3
        or rgb.shape[2] != 3
        or rgb.dtype != np.uint8
        or rgb.size == 0
    ):
        raise ValueError("Expected nonempty uint8 RGB image")

    height, width = rgb.shape[:2]

    gray = cv2.cvtColor(
        rgb, cv2.COLOR_RGB2GRAY
    )

    # Normalize large images for more consistent
    # quality measurements without enlarging small ones.
    scale = min(
        1.0,
        ANALYSIS_MAX_SIDE / max(width, height),
    )

    if scale < 1.0:

        gray = cv2.resize(
            gray,
            (
                max(1, round(width * scale)),
                max(1, round(height * scale)),
            ),
            interpolation=cv2.INTER_AREA,
        )

    sharpness = float(
        cv2.Laplacian(gray, cv2.CV_64F).var()
    )

    brightness = float(np.mean(gray))
    contrast = float(np.std(gray))

    flags = []

    if min(width, height) < LOW_RESOLUTION_THRESHOLD:
        flags.append("low_resolution")

    if sharpness < LOW_SHARPNESS_THRESHOLD:
        flags.append("possible_blur")

    if contrast < LOW_CONTRAST_THRESHOLD:
        flags.append("low_contrast")

    if brightness < DARK_IMAGE_THRESHOLD:
        flags.append("very_dark")

    if brightness > BRIGHT_IMAGE_THRESHOLD:
        flags.append("very_bright")

    return {
        "decoded_width": width,
        "decoded_height": height,
        "megapixels": width * height / 1_000_000,
        "sharpness": sharpness,
        "brightness": brightness,
        "contrast": contrast,
        "analysis_width": gray.shape[1],
        "analysis_height": gray.shape[0],
        "flags": flags,
        "version": QUALITY_VERSION,
    }


def assess_image(filename):
    """Decode and assess a photograph in memory."""

    return assess_rgb(
        decode_image(filename)
    )
