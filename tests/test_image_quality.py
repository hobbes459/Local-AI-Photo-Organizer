"""Tests for image quality and persistent measurements."""

import unittest

from unittest.mock import patch

import cv2
import numpy as np

import test_semantic_inventory as fixtures

from src.image_quality import assess_rgb
from src.quality_inventory import run_quality_analysis
from src.image_decoder import ImageDecodeError


class ImageQualityTests(unittest.TestCase):

    def test_uniform_image(self):

        pixels = np.full(
            (640, 640, 3), 128, dtype=np.uint8
        )

        result = assess_rgb(pixels)

        self.assertAlmostEqual(result["brightness"], 128)
        self.assertAlmostEqual(result["sharpness"], 0)
        self.assertAlmostEqual(result["contrast"], 0)

        self.assertIn(
            "low_contrast", result["flags"]
        )

    def test_blurred_image_has_lower_sharpness(self):

        generator = np.random.default_rng(42)

        sharp = generator.integers(
            0, 256,
            size=(640, 640, 3),
            dtype=np.uint8,
        )

        blurred = cv2.GaussianBlur(
            sharp, (15, 15), 4
        )

        first = assess_rgb(sharp)
        second = assess_rgb(blurred)

        self.assertGreater(
            first["sharpness"],
            second["sharpness"],
        )

    def test_low_resolution(self):

        pixels = np.zeros(
            (240, 320, 3), dtype=np.uint8
        )

        result = assess_rgb(pixels)

        self.assertEqual(result["decoded_width"], 320)
        self.assertEqual(result["decoded_height"], 240)

        self.assertIn(
            "low_resolution", result["flags"]
        )

    def test_invalid_image(self):

        with self.assertRaises(ValueError):

            assess_rgb(
                np.zeros((64, 64), dtype=np.uint8)
            )


class QualityInventoryTests(unittest.TestCase):

    def setUp(self):

        self.fixture = fixtures.SemanticInventoryTests(
            "test_exact_duplicate_reuse"
        )

        self.fixture.setUp()
        self.addCleanup(self.fixture.tearDown)

        self.connection = self.fixture.connection

        self.measurements = assess_rgb(
            np.zeros(
                (480, 640, 3), dtype=np.uint8
            )
        )

    def analyze(self):

        return run_quality_analysis(
            self.connection,
            [self.fixture.scan_id],
        )

    def test_exact_duplicate_and_cache_reuse(self):

        with patch(
            "src.quality_inventory.assess_image",
            return_value=self.measurements,
        ) as analyzer:

            first = self.analyze()

        self.assertEqual(first["eligible"], 3)
        self.assertEqual(first["new_measurements"], 2)
        self.assertEqual(first["reused"], 1)
        self.assertEqual(analyzer.call_count, 2)

        with patch(
            "src.quality_inventory.assess_image",
            side_effect=AssertionError("Repeated assessment"),
        ):

            second = self.analyze()

        self.assertEqual(second["new_measurements"], 0)
        self.assertEqual(second["reused"], 3)

    def test_ineligible_images_excluded(self):

        with patch(
            "src.quality_inventory.assess_image",
            return_value=self.measurements,
        ):

            result = self.analyze()

        self.assertEqual(result["gated_out"], 2)

        names = {
            row[0]
            for row in self.connection.execute(
                """
                SELECT filename
                FROM quality_results
                JOIN media_files
                    ON media_files.id =
                       quality_results.media_id
                """
            )
        }

        self.assertNotIn("Private.jpg", names)
        self.assertNotIn("Pending.jpg", names)

    def test_changed_source_requires_review(self):

        (self.fixture.source / "Other.jpg").write_bytes(
            b"Changed source file"
        )

        with patch(
            "src.quality_inventory.assess_image",
            return_value=self.measurements,
        ):

            result = self.analyze()

        self.assertEqual(result["review"], 1)
        self.assertEqual(result["assessed"], 2)

    def test_decoding_failure_requires_review(self):

        with patch(
            "src.quality_inventory.assess_image",
            side_effect=ImageDecodeError("Unreadable image"),
        ):

            result = self.analyze()

        self.assertEqual(result["review"], 3)
        self.assertEqual(result["assessed"], 0)

        count = self.connection.execute(
            "SELECT COUNT(*) FROM quality_measurements"
        ).fetchone()[0]

        self.assertEqual(count, 0)


if __name__ == "__main__":
    unittest.main()
