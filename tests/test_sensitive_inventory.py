"""Tests for persistent sensitive-content analysis."""

import tempfile
import unittest

from pathlib import Path
from unittest.mock import Mock

from src.scanner import scan_media

from src.database import (
    open_database,
    start_scan,
    record_media,
    finish_scan,
)

from src.sensitive_inventory import run_sensitive_analysis


class SensitiveInventoryTests(unittest.TestCase):

    def setUp(self):

        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.source = self.root / "source"
        self.source.mkdir()

        self.original = self.source / "Original.jpg"
        self.original.write_bytes(b"Identical image")

        (self.source / "Copy.jpg").write_bytes(
            b"Identical image"
        )

        (self.source / "Different.png").write_bytes(
            b"Different image"
        )

        (self.source / "Unsupported.ico").write_bytes(
            b"RAW photograph"
        )

        (self.source / "Video.3gp").write_bytes(
            b"Video contents"
        )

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

        self.classifier = Mock()

        self.classifier.classify_file.return_value = {
            "category": "not_flagged",
            "score": 0.0,
        }

        self.factory = Mock(return_value=self.classifier)

    def tearDown(self):

        self.connection.close()
        self.temp.cleanup()

    def analyze(self, **kwargs):

        return run_sensitive_analysis(
            self.connection,
            [self.scan_id],
            classifier_factory=self.factory,
            **kwargs,
        )

    def test_exact_duplicate_result_reuse(self):

        stats = self.analyze()

        self.assertEqual(stats["processed"], 4)
        self.assertEqual(stats["inference_calls"], 2)
        self.assertEqual(stats["reused"], 1)
        self.assertEqual(stats["not_flagged"], 3)
        self.assertEqual(stats["unprocessed"], 1)

        self.assertEqual(
            self.classifier.classify_file.call_count, 2
        )

    def test_persistence_after_database_reopen(self):

        self.analyze()

        self.connection.close()

        self.connection = open_database(
            self.database_path
        )

        self.factory.reset_mock()

        stats = self.analyze()

        self.assertEqual(stats["inference_calls"], 0)
        self.assertEqual(stats["reused"], 3)

        # Confirm the model did not even need to be loaded.
        self.factory.assert_not_called()

    def test_changed_policy_requires_new_analysis(self):

        self.analyze()

        stats = self.analyze(
            sensitive_threshold=0.80
        )

        self.assertEqual(stats["inference_calls"], 2)
        self.assertEqual(stats["reused"], 1)

    def test_changed_file_is_unprocessed(self):

        self.analyze()

        self.original.write_bytes(
            b"Changed photograph contents"
        )

        stats = self.analyze()

        self.assertEqual(stats["unprocessed"], 2)
        self.assertEqual(stats["not_flagged"], 2)

    def test_interrupted_analysis_preserves_results(self):

        self.classifier.classify_file.side_effect = [
            {"category": "not_flagged", "score": 0.0},
            KeyboardInterrupt(),
        ]

        with self.assertRaises(KeyboardInterrupt):

            self.analyze()

        self.connection.close()

        self.connection = open_database(
            self.database_path
        )

        self.classifier.classify_file.side_effect = None

        stats = self.analyze()

        self.assertEqual(stats["inference_calls"], 1)
        self.assertEqual(stats["reused"], 2)
        self.assertEqual(stats["not_flagged"], 3)


if __name__ == "__main__":
    unittest.main()
