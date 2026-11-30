"""Tests for local sensitive-content classification."""

import tempfile
import unittest

from pathlib import Path
from unittest.mock import Mock

from PIL import Image

from src.sensitive_classifier import (
    classify_detections,
    SensitiveContentClassifier,
)


class SensitiveClassifierTests(unittest.TestCase):

    def test_no_detections(self):

        result = classify_detections([])

        self.assertEqual(result["category"], "not_flagged")

    def test_ordinary_detection(self):

        result = classify_detections([
            {"class": "FACE_MALE", "score": 0.95}
        ])

        self.assertEqual(result["category"], "not_flagged")

    def test_sensitive_detection(self):

        result = classify_detections([
            {"class": "BUTTOCKS_EXPOSED", "score": 0.85}
        ])

        self.assertEqual(result["category"], "sensitive")

    def test_uncertain_detection(self):

        result = classify_detections([
            {"class": "BUTTOCKS_EXPOSED", "score": 0.35}
        ])

        self.assertEqual(result["category"], "review")

    def test_configurable_threshold(self):

        result = classify_detections(
            [{"class": "BUTTOCKS_EXPOSED", "score": 0.65}],
            sensitive_threshold=0.80,
        )

        self.assertEqual(result["category"], "review")

    def test_invalid_thresholds(self):

        with self.assertRaises(ValueError):

            classify_detections(
                [],
                sensitive_threshold=0.30,
                review_threshold=0.50,
            )

    def test_damaged_image(self):

        with tempfile.TemporaryDirectory() as temp:

            path = Path(temp) / "Damaged.jpg"
            path.write_bytes(b"Invalid image")

            detector = Mock()

            classifier = SensitiveContentClassifier(
                detector=detector
            )

            result = classifier.classify_file(path)

            self.assertEqual(
                result["category"], "unprocessed"
            )

            detector.detect.assert_not_called()

    def test_unsupported_image(self):

        classifier = SensitiveContentClassifier(
            detector=Mock()
        )

        result = classifier.classify_file("Photo.ico")

        self.assertEqual(
            result["category"], "unprocessed"
        )

    def test_animated_image(self):

        with tempfile.TemporaryDirectory() as temp:

            path = Path(temp) / "Animation.gif"

            first = Image.new("RGB", (64, 64), "red")
            second = Image.new("RGB", (64, 64), "blue")

            first.save(
                path,
                save_all=True,
                append_images=[second],
                duration=100,
                loop=0,
            )

            detector = Mock()

            classifier = SensitiveContentClassifier(
                detector=detector
            )

            result = classifier.classify_file(path)

            self.assertEqual(
                result["category"], "unprocessed"
            )

            detector.detect.assert_not_called()

    def test_real_model_inference(self):

        with tempfile.TemporaryDirectory() as temp:

            path = Path(temp) / "Synthetic.png"

            Image.new(
                "RGB", (640, 480), "blue"
            ).save(path)

            original = path.read_bytes()

            classifier = SensitiveContentClassifier()

            result = classifier.classify_file(path)

            self.assertEqual(
                result["category"], "not_flagged"
            )

            # Verify that inference did not alter the file.
            self.assertEqual(path.read_bytes(), original)


if __name__ == "__main__":
    unittest.main()
