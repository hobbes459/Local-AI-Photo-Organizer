"""Local sensitive-content classification."""

import math

from pathlib import Path

import cv2

from nudenet import NudeDetector

from src.image_decoder import (
    decode_image,
    ImageDecodeError,
    SUPPORTED_EXTENSIONS,
)


# Initial classification policy.
# Thresholds are configurable and require calibration.
DEFAULT_SENSITIVE_THRESHOLD = 0.55
DEFAULT_REVIEW_THRESHOLD = 0.20

MODEL_VERSION = "nudenet-3.4.2-320n"
POLICY_VERSION = "2"

SENSITIVE_CLASSES = frozenset({
    "FEMALE_BREAST_EXPOSED",
    "FEMALE_GENITALIA_EXPOSED",
    "MALE_GENITALIA_EXPOSED",
    "BUTTOCKS_EXPOSED",
    "ANUS_EXPOSED",
})

def classify_detections(
    detections,
    sensitive_threshold=DEFAULT_SENSITIVE_THRESHOLD,
    review_threshold=DEFAULT_REVIEW_THRESHOLD,
):
    """Convert model detections into a routing decision."""

    if not (
        0 <= review_threshold <= sensitive_threshold <= 1
    ):
        raise ValueError("Invalid classification thresholds")

    scores = []

    for detection in detections:

        label = detection["class"]
        score = float(detection["score"])

        if not math.isfinite(score) or not 0 <= score <= 1:
            raise ValueError("Invalid model detection score")

        if label in SENSITIVE_CLASSES:
            scores.append(score)

    highest = max(scores, default=0.0)

    if scores and highest >= sensitive_threshold:
        category = "sensitive"

    elif scores and highest >= review_threshold:
        category = "review"

    else:
        category = "not_flagged"

    return {
        "category": category,
        "score": highest,
        "model": MODEL_VERSION,
        "policy": POLICY_VERSION,
    }


def unprocessed_result(reason):
    """Record images that could not be fully analyzed."""

    return {
        "category": "unprocessed",
        "score": None,
        "model": MODEL_VERSION,
        "policy": POLICY_VERSION,
        "reason": reason,
    }


class SensitiveContentClassifier:
    """Load the local AI model once and reuse it."""

    def __init__(
        self,
        sensitive_threshold=DEFAULT_SENSITIVE_THRESHOLD,
        review_threshold=DEFAULT_REVIEW_THRESHOLD,
        detector=None,
    ):

        if not (
            0 <= review_threshold <= sensitive_threshold <= 1
        ):
            raise ValueError("Invalid classification thresholds")

        self.sensitive_threshold = sensitive_threshold
        self.review_threshold = review_threshold

        self.detector = (
            detector if detector is not None
            else NudeDetector()
        )

    def classify_file(self, filename):
        """Decode and classify an image without modifying it."""

        path = Path(filename)

        if path.suffix.lower() not in SUPPORTED_EXTENSIONS:
            return unprocessed_result("Unsupported image extension")

        try:

            rgb = decode_image(path)

            pixels = cv2.cvtColor(
                rgb, cv2.COLOR_RGB2BGR
            )

        except (ImageDecodeError, cv2.error) as error:

            return unprocessed_result(str(error))

        # Perform inference entirely in memory.
        # No thumbnails or temporary images are created.
        detections = self.detector.detect(pixels)

        return classify_detections(
            detections,
            sensitive_threshold=self.sensitive_threshold,
            review_threshold=self.review_threshold,
        )
