"""Tests for persistent facial analysis."""

import json
import tempfile
import unittest

from pathlib import Path
from unittest.mock import Mock

import numpy as np

from src.scanner import scan_media
from src.duplicates import hash_file
from src.hash_inventory import inventory_signature

from src.database import (
    open_database,
    start_scan,
    record_media,
    finish_scan,
)

from src.metadata_inventory import save_metadata

from src.sensitive_inventory import (
    make_policy_key,
    save_result,
)

from src.sensitive_classifier import (
    DEFAULT_SENSITIVE_THRESHOLD,
    DEFAULT_REVIEW_THRESHOLD,
)

from src.face_inventory import (
    initialize_face_storage,
    run_face_analysis,
)


class FaceInventoryTests(unittest.TestCase):

    def setUp(self):

        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.source = self.root / "source"
        self.source.mkdir()

        files = {
            "Original.jpg": b"Photograph with people",
            "Copy.jpg": b"Photograph with people",
            "Landscape.jpg": b"Landscape photograph",
            "Private.jpg": b"Private test placeholder",
            "Pending.jpg": b"Unclassified placeholder",
        }

        for name, content in files.items():

            (self.source / name).write_bytes(content)

        self.database_path = self.root / "inventory.db"

        self.connection = open_database(
            self.database_path
        )

        self.scan_id = start_scan(
            self.connection, self.source
        )

        for record in scan_media(self.source):

            record_media(
                self.connection,
                self.scan_id,
                record,
            )

        finish_scan(self.connection, self.scan_id)

        initialize_face_storage(self.connection)

        self.policy = make_policy_key(
            DEFAULT_SENSITIVE_THRESHOLD,
            DEFAULT_REVIEW_THRESHOLD,
        )

        for record in self.connection.execute(
            "SELECT * FROM media_files"
        ).fetchall():

            signature = inventory_signature(record)

            save_metadata(
                self.connection,
                record,
                signature,
                {"MIMEType": "image/jpeg"},
                "completed",
            )

            if record["filename"] == "Pending.jpg":
                continue

            category = (
                "sensitive"
                if record["filename"] == "Private.jpg"
                else "not_flagged"
            )

            save_result(
                self.connection,
                record["id"],
                self.policy,
                hash_file(record["path"]),
                signature,
                {
                    "category": category,
                    "score": 0.0,
                },
            )

        self.connection.commit()

        self.analyzer = Mock()

        self.analyzer.analyze_file.side_effect = (
            self.simulated_analysis
        )

        self.factory = Mock(
            return_value=self.analyzer
        )

    def tearDown(self):

        self.connection.close()
        self.temp.cleanup()

    def simulated_analysis(self, filename):

        name = Path(filename).name

        if name == "Landscape.jpg":
            return []

        if name not in ("Original.jpg", "Copy.jpg"):
            raise AssertionError(
                "Ineligible image reached facial analysis"
            )

        return [
            {
                "bounding_box": [
                    float(index * 100), 20.0, 80.0, 80.0
                ],
                "landmarks": [20.0] * 10,
                "detection_score": 0.98,
                "embedding": np.ones(
                    128, dtype=np.float32
                ),
            }
            for index in range(2)
        ]

    def analyze(self, **kwargs):

        return run_face_analysis(
            self.connection,
            [self.scan_id],
            analyzer_factory=self.factory,
            **kwargs,
        )

    def test_exact_duplicate_reuse(self):

        stats = self.analyze()

        self.assertEqual(stats["eligible"], 3)
        self.assertEqual(stats["gated_out"], 2)
        self.assertEqual(stats["new_analyses"], 2)
        self.assertEqual(stats["reused"], 1)
        self.assertEqual(stats["images_with_faces"], 2)
        self.assertEqual(stats["images_without_faces"], 1)
        self.assertEqual(stats["face_occurrences"], 4)

        self.assertEqual(
            self.analyzer.analyze_file.call_count, 2
        )

    def test_persistent_face_embeddings(self):

        self.analyze()

        rows = self.connection.execute(
            "SELECT * FROM face_sets WHERE face_count = 2"
        ).fetchall()

        self.assertEqual(len(rows), 1)

        faces = json.loads(rows[0]["faces_json"])

        self.assertEqual(len(faces), 2)
        self.assertEqual(len(faces[0]["embedding"]), 128)

        self.assertAlmostEqual(
            float(np.linalg.norm(faces[0]["embedding"])),
            1.0,
            places=5,
        )

    def test_cached_results_after_reopening(self):

        self.analyze()

        self.connection.close()

        self.connection = open_database(
            self.database_path
        )

        self.factory.reset_mock()

        stats = self.analyze()

        self.assertEqual(stats["new_analyses"], 0)
        self.assertEqual(stats["reused"], 3)

        # Includes the cached zero-face result.
        self.factory.assert_not_called()

    def test_private_and_pending_images_gated(self):

        self.analyze()

        rows = self.connection.execute(
            """
            SELECT filename, status, sha256
            FROM face_results
            JOIN media_files
                ON media_files.id = face_results.media_id
            WHERE status = 'gated'
            """
        ).fetchall()

        self.assertEqual(
            {row["filename"] for row in rows},
            {"Private.jpg", "Pending.jpg"},
        )

        self.assertTrue(
            all(row["sha256"] is None for row in rows)
        )

    def test_changed_source_requires_review(self):

        self.analyze()

        (self.source / "Original.jpg").write_bytes(
            b"Changed original photograph"
        )

        stats = self.analyze()

        self.assertEqual(stats["review"], 1)
        self.assertEqual(stats["images_with_faces"], 1)

    def test_new_detection_settings_require_analysis(self):

        self.analyze()

        stats = self.analyze(
            detection_threshold=0.90
        )

        self.assertEqual(stats["new_analyses"], 2)
        self.assertEqual(stats["reused"], 1)


if __name__ == "__main__":
    unittest.main()
