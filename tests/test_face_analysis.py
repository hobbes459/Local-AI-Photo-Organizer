"""Regression tests for local facial analysis."""

import unittest

from unittest.mock import Mock

import numpy as np

from src.face_analysis import (
    FaceAnalyzer,
    normalize_face_embedding,
    face_similarity,
)


class FaceAnalysisTests(unittest.TestCase):

    def test_normalized_embedding(self):

        vector = normalize_face_embedding(
            np.ones(128, dtype=np.float32)
        )

        self.assertEqual(vector.shape, (128,))

        self.assertAlmostEqual(
            float(np.linalg.norm(vector)),
            1.0,
            places=5,
        )

    def test_invalid_embedding(self):

        with self.assertRaises(ValueError):
            normalize_face_embedding(np.zeros(128))

        with self.assertRaises(ValueError):
            normalize_face_embedding(np.ones(64))

        with self.assertRaises(ValueError):
            normalize_face_embedding(
                np.full(128, np.nan)
            )

    def test_cosine_similarity(self):

        first = np.zeros(128, dtype=np.float32)
        second = np.zeros(128, dtype=np.float32)

        first[0] = 1
        second[1] = 1

        self.assertAlmostEqual(
            face_similarity(first, first), 1.0
        )

        self.assertAlmostEqual(
            face_similarity(first, second), 0.0
        )

        self.assertAlmostEqual(
            face_similarity(first, -first), -1.0
        )

    def test_no_faces(self):

        detector = Mock()
        recognizer = Mock()

        detector.detect.return_value = (1, None)

        analyzer = FaceAnalyzer(
            detector=detector,
            recognizer=recognizer,
        )

        pixels = np.zeros(
            (480, 640, 3), dtype=np.uint8
        )

        self.assertEqual(
            analyzer.analyze_rgb(pixels), []
        )

        recognizer.alignCrop.assert_not_called()
        recognizer.feature.assert_not_called()

    def test_multiple_faces_and_coordinate_scaling(self):

        detector = Mock()
        recognizer = Mock()

        faces = np.array([
            [
                100, 100, 80, 80,
                120, 125, 155, 125,
                138, 140, 123, 160,
                153, 160, 0.98,
            ],
            [
                300, 100, 80, 80,
                320, 125, 355, 125,
                338, 140, 323, 160,
                353, 160, 0.97,
            ],
        ], dtype=np.float32)

        detector.detect.return_value = (1, faces)

        recognizer.alignCrop.return_value = np.zeros(
            (112, 112, 3), dtype=np.uint8
        )

        recognizer.feature.return_value = np.ones(
            (1, 128), dtype=np.float32
        )

        analyzer = FaceAnalyzer(
            max_image_side=640,
            detector=detector,
            recognizer=recognizer,
        )

        pixels = np.zeros(
            (960, 1280, 3), dtype=np.uint8
        )

        results = analyzer.analyze_rgb(pixels)

        self.assertEqual(len(results), 2)

        detector.setInputSize.assert_called_once_with(
            (640, 480)
        )

        self.assertEqual(
            results[0]["bounding_box"],
            [200.0, 200.0, 160.0, 160.0],
        )

        self.assertEqual(
            recognizer.alignCrop.call_count, 2
        )

        self.assertEqual(
            recognizer.feature.call_count, 2
        )

        for result in results:

            self.assertEqual(
                result["embedding"].shape, (128,)
            )

    def test_invalid_image(self):

        analyzer = FaceAnalyzer(
            detector=Mock(),
            recognizer=Mock(),
        )

        with self.assertRaises(ValueError):

            analyzer.analyze_rgb(
                np.zeros((64, 64), dtype=np.uint8)
            )

    def test_real_model_execution(self):

        analyzer = FaceAnalyzer()

        blank = np.zeros(
            (640, 640, 3), dtype=np.uint8
        )

        self.assertEqual(
            analyzer.analyze_rgb(blank), []
        )

        # Exercise actual alignment and feature extraction
        # using synthetic pixels and example landmarks.
        face = np.array([
            200, 200, 200, 200,
            250, 260, 350, 260,
            300, 300, 260, 350,
            340, 350, 0.99,
        ], dtype=np.float32)

        generator = np.random.default_rng(42)

        pixels = generator.integers(
            0, 256,
            size=(640, 640, 3),
            dtype=np.uint8,
        )

        aligned = analyzer.recognizer.alignCrop(
            pixels, face
        )

        self.assertEqual(aligned.shape, (112, 112, 3))

        embedding = normalize_face_embedding(
            analyzer.recognizer.feature(aligned)
        )

        self.assertEqual(embedding.shape, (128,))
        self.assertTrue(np.isfinite(embedding).all())


if __name__ == "__main__":
    unittest.main()
