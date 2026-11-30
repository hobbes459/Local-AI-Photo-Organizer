"""Tests for perceptual image hashing."""

import random
import tempfile
import unittest

from itertools import combinations
from pathlib import Path

import numpy as np

from PIL import Image

from src.visual_duplicates import (
    fingerprint_rgb,
    fingerprint_file,
    hamming_distance,
    group_matching_fingerprints,
    find_similar_hashes,
    LowDetailImageError,
)


class VisualDuplicateTests(unittest.TestCase):

    def create_test_image(self):

        # Generate a repeatable synthetic image
        # containing varied visual structures.
        generator = np.random.default_rng(42)

        pixels = generator.integers(
            0, 256,
            size=(32, 32),
            dtype=np.uint8,
        )

        return Image.fromarray(pixels).convert("RGB")

    def test_identical_images(self):

        image = self.create_test_image()

        pixels = np.asarray(image)

        first = fingerprint_rgb(pixels)
        second = fingerprint_rgb(pixels.copy())

        self.assertEqual(first, second)
        self.assertEqual(
            hamming_distance(first, second), 0
        )

    def test_resized_recompressed_image(self):

        with tempfile.TemporaryDirectory() as temp:

            root = Path(temp)

            original = root / "Original.png"
            modified = root / "Modified.jpg"

            image = self.create_test_image()

            image.resize(
                (256, 256),
                Image.Resampling.NEAREST,
            ).save(original)

            image.resize(
                (128, 128),
                Image.Resampling.NEAREST,
            ).save(modified, quality=90)

            first = fingerprint_file(original)
            second = fingerprint_file(modified)

            self.assertLessEqual(
                hamming_distance(first, second), 6
            )

    def test_low_detail_image(self):

        pixels = np.zeros(
            (64, 64, 3),
            dtype=np.uint8,
        )

        with self.assertRaises(LowDetailImageError):

            fingerprint_rgb(pixels)

    def test_hamming_distance(self):

        self.assertEqual(
            hamming_distance(0b0000, 0b1111), 4
        )

        self.assertEqual(
            hamming_distance(0b1010, 0b1000), 1
        )

    def test_matching_fingerprint_groups(self):

        groups = group_matching_fingerprints([
            (1, 12345),
            (2, 12345),
            (3, 54321),
        ])

        self.assertEqual(groups[12345], [1, 2])
        self.assertEqual(groups[54321], [3])

    def test_indexed_search_matches_brute_force(self):

        generator = random.Random(42)

        fingerprints = {
            generator.getrandbits(63)
            for _ in range(100)
        }

        # Add known nearby fingerprints.
        fingerprints.update([
            0,
            1,
            3,
            7,
            255,
            1023,
            123456789,
            123456788,
        ])

        expected = {
            (first, second, hamming_distance(first, second))
            for first, second in combinations(
                sorted(fingerprints), 2
            )
            if hamming_distance(first, second) <= 6
        }

        actual = set(
            find_similar_hashes(
                fingerprints,
                max_distance=6,
            )
        )

        self.assertEqual(actual, expected)


if __name__ == "__main__":
    unittest.main()
