"""Tests for conservative facial similarity grouping."""

import math
import unittest

import numpy as np

from src.face_grouping import (
    FaceCandidate,
    group_faces,
)


def vector(angle):
    """Create a synthetic normalized facial feature vector."""

    radians = math.radians(angle)

    result = np.zeros(
        128, dtype=np.float32
    )

    result[0] = math.cos(radians)
    result[1] = math.sin(radians)

    return result


def face(name, angle, index=0):

    return FaceCandidate(
        sha256=name,
        face_index=index,
        embedding=vector(angle),
    )


class FaceGroupingTests(unittest.TestCase):

    def test_empty_collection(self):

        self.assertEqual(group_faces([]), [])

    def test_matching_faces(self):

        results = group_faces([
            face("A", 0),
            face("B", 10),
            face("C", 90),
        ])

        self.assertEqual(
            results[0].status, "new_group"
        )

        self.assertEqual(
            results[1].status, "matched"
        )

        self.assertEqual(
            results[1].anchor_key, ("A", 0)
        )

        self.assertEqual(
            results[2].status, "new_group"
        )

    def test_ambiguous_match(self):

        results = group_faces([
            face("A", 0),
            face("B", 90),
            face("C", 45),
        ])

        self.assertEqual(
            results[2].status, "review"
        )

        self.assertIsNone(
            results[2].anchor_key
        )

        self.assertEqual(
            results[2].reason,
            "Competing group matches",
        )

    def test_same_image_conflict(self):

        results = group_faces([
            face("A", 0, index=0),
            face("A", 5, index=1),
        ])

        self.assertEqual(
            results[1].status, "review"
        )

        self.assertEqual(
            results[1].reason,
            "Group already present in image",
        )

    def test_fixed_anchor_prevents_chain_merging(self):

        results = group_faces(
            [
                face("A", 0),
                face("B", 40),
                face("C", 80),
            ],
            match_threshold=0.70,
        )

        self.assertEqual(
            results[1].anchor_key, ("A", 0)
        )

        self.assertEqual(
            results[2].status, "new_group"
        )

    def test_deterministic_grouping(self):

        candidates = [
            face("A", 0),
            face("B", 10),
            face("C", 90),
            face("D", 100),
        ]

        first = group_faces(candidates)

        second = group_faces(
            reversed(candidates)
        )

        self.assertEqual(first, second)

    def test_duplicate_face_reference(self):

        with self.assertRaises(ValueError):

            group_faces([
                face("A", 0),
                face("A", 10),
            ])

    def test_invalid_grouping_settings(self):

        with self.assertRaises(ValueError):

            group_faces(
                [], match_threshold=1.5
            )

        with self.assertRaises(ValueError):

            group_faces(
                [], ambiguity_margin=-0.1
            )


if __name__ == "__main__":
    unittest.main()
