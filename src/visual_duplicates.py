"""Perceptual image hashing and visual duplicate discovery."""

from collections import defaultdict

import cv2
import numpy as np

from src.image_decoder import decode_image


FINGERPRINT_VERSION = "phash63-v1"
HASH_BITS = 63
DEFAULT_MAX_DISTANCE = 6


class LowDetailImageError(Exception):
    """Image lacks sufficient contrast for reliable comparison."""


def fingerprint_rgb(rgb):
    """Generate a perceptual fingerprint from RGB pixels."""

    # Convert to grayscale.
    gray = cv2.cvtColor(
        rgb, cv2.COLOR_RGB2GRAY
    )

    # Normalize the image dimensions.
    resized = cv2.resize(
        gray,
        (32, 32),
        interpolation=cv2.INTER_AREA,
    )

    # Nearly uniform images can produce misleading matches.
    if float(np.std(resized)) < 2.0:

        raise LowDetailImageError(
            "Insufficient image contrast"
        )

    # Extract spatial frequency information.
    transformed = cv2.dct(
        resized.astype(np.float32)
    )

    # Retain the lower-frequency coefficients.
    # Exclude the DC coefficient, which represents
    # average image brightness.
    coefficients = transformed[:8, :8].flatten()[1:]

    median = np.median(coefficients)

    fingerprint = 0

    for coefficient in coefficients:

        fingerprint = (
            fingerprint << 1
        ) | int(coefficient > median)

    return fingerprint


def fingerprint_file(filename):
    """Decode an image and calculate its fingerprint."""

    pixels = decode_image(filename)

    return fingerprint_rgb(pixels)


def hamming_distance(first, second):
    """Count differing bits between two fingerprints."""

    return (first ^ second).bit_count()


def group_matching_fingerprints(records):
    """Group records sharing identical perceptual hashes.

    Input records are (media_id, fingerprint) pairs.
    Matching fingerprints are not proof of exact duplicates.
    """

    groups = defaultdict(list)

    for media_id, fingerprint in records:

        groups[fingerprint].append(media_id)

    return dict(groups)


def find_similar_hashes(
    fingerprints,
    max_distance=DEFAULT_MAX_DISTANCE,
):
    """Yield pairs of distinct, visually similar hashes.

    Uses a banded index rather than comparing every
    fingerprint against every other fingerprint.
    """

    if not 0 <= max_distance <= 8:

        raise ValueError(
            "Maximum distance must be between 0 and 8"
        )

    # Equal fingerprints are grouped separately.
    unique_hashes = sorted(set(fingerprints))

    # With distance D, dividing into D+1 bands ensures
    # that matching hashes share at least one exact band.
    number_of_bands = max_distance + 1

    base_width, remainder = divmod(
        HASH_BITS, number_of_bands
    )

    bands = []
    offset = 0

    for index in range(number_of_bands):

        width = base_width + int(index < remainder)

        bands.append(
            (offset, (1 << width) - 1)
        )

        offset += width

    indexes = [
        defaultdict(list)
        for _ in bands
    ]

    for fingerprint in unique_hashes:

        candidates = set()

        # Retrieve previously indexed hashes that
        # share at least one matching band.
        for index, (offset, mask) in enumerate(bands):

            key = (fingerprint >> offset) & mask

            candidates.update(
                indexes[index].get(key, ())
            )

        # Verify actual Hamming distance before
        # reporting a potential match.
        for candidate in sorted(candidates):

            distance = hamming_distance(
                candidate, fingerprint
            )

            if distance <= max_distance:

                yield candidate, fingerprint, distance

        # Index the current fingerprint for future matches.
        for index, (offset, mask) in enumerate(bands):

            key = (fingerprint >> offset) & mask

            indexes[index][key].append(fingerprint)
