"""Regression tests for local CLIP inference."""

import json
import unittest

import numpy as np

from src.semantic_classifier import (
    SemanticClassifier,
    normalize_embedding,
    prepare_image,
    MODEL_DIRECTORY,
)


class SemanticClassifierTests(unittest.TestCase):

    def test_normalized_embedding(self):

        vector = normalize_embedding(
            np.ones(512, dtype=np.float32)
        )

        self.assertEqual(vector.shape, (512,))

        self.assertAlmostEqual(
            float(np.linalg.norm(vector)),
            1.0,
            places=5,
        )

    def test_invalid_embedding(self):

        with self.assertRaises(ValueError):
            normalize_embedding(np.zeros(512))

        with self.assertRaises(ValueError):
            normalize_embedding(np.ones(128))

    def test_image_preprocessing(self):

        configuration = json.loads(
            (MODEL_DIRECTORY / "preprocessor_config.json")
            .read_text(encoding="utf-8")
        )

        pixels = np.zeros(
            (480, 640, 3), dtype=np.uint8
        )

        tensor = prepare_image(pixels, configuration)

        self.assertEqual(
            tensor.shape, (1, 3, 224, 224)
        )

        self.assertEqual(tensor.dtype, np.float32)
        self.assertTrue(np.isfinite(tensor).all())

    def test_real_clip_inference(self):

        classifier = SemanticClassifier()

        pixels = np.zeros(
            (320, 480, 3), dtype=np.uint8
        )

        pixels[:, :, 2] = 255

        embedding = classifier.embed_rgb(pixels)

        self.assertEqual(embedding.shape, (512,))
        self.assertTrue(np.isfinite(embedding).all())

        results = classifier.rank_categories(
            embedding,
            {
                "Blue": "a blue image",
                "Red": "a red image",
            },
        )

        self.assertEqual(len(results), 2)

        self.assertGreaterEqual(
            results[0]["similarity"],
            results[1]["similarity"],
        )

        for result in results:

            self.assertTrue(
                -1 <= result["similarity"] <= 1
            )


if __name__ == "__main__":
    unittest.main()
