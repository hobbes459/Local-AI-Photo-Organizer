"""Tests for persistent semantic image analysis."""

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

from src.semantic_inventory import (
    initialize_semantic_storage,
    run_semantic_analysis,
    make_category_key,
)


class SemanticInventoryTests(unittest.TestCase):

    def setUp(self):

        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.source = self.root / "source"
        self.source.mkdir()

        files = {
            "Original.jpg": b"Identical photograph",
            "Copy.jpg": b"Identical photograph",
            "Other.jpg": b"Different photograph",
            "Private.jpg": b"Private test placeholder",
            "Pending.jpg": b"Pending test placeholder",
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
                self.connection, self.scan_id, record
            )

        finish_scan(self.connection, self.scan_id)

        initialize_semantic_storage(self.connection)

        policy = make_policy_key(
            DEFAULT_SENSITIVE_THRESHOLD,
            DEFAULT_REVIEW_THRESHOLD,
        )

        records = self.connection.execute(
            "SELECT * FROM media_files"
        ).fetchall()

        for record in records:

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
                policy,
                hash_file(record["path"]),
                signature,
                {
                    "category": category,
                    "score": 0.0,
                },
            )

        self.connection.commit()

        self.categories = {
            "People": "a photograph of people",
            "Nature": "a photograph of nature",
        }

        self.classifier = Mock()

        self.classifier.embed_image.return_value = (
            np.ones(512, dtype=np.float32)
        )

        def rank(embedding, categories):

            return [
                {
                    "category": label,
                    "description": description,
                    "similarity": 0.25,
                }
                for label, description in categories.items()
            ]

        self.classifier.rank_categories.side_effect = rank

        self.factory = Mock(
            return_value=self.classifier
        )

    def tearDown(self):

        self.connection.close()
        self.temp.cleanup()

    def analyze(self, categories=None):

        return run_semantic_analysis(
            self.connection,
            [self.scan_id],
            categories=(
                self.categories
                if categories is None
                else categories
            ),
            classifier_factory=self.factory,
        )

    def test_exact_duplicate_reuse(self):

        stats = self.analyze()

        self.assertEqual(stats["eligible"], 3)
        self.assertEqual(stats["gated_out"], 2)
        self.assertEqual(stats["new_embeddings"], 2)
        self.assertEqual(stats["reused_rankings"], 1)
        self.assertEqual(stats["ranked"], 3)

        self.assertEqual(
            self.classifier.embed_image.call_count, 2
        )

    def test_persistence_after_reopening(self):

        self.analyze()

        self.connection.close()

        self.connection = open_database(
            self.database_path
        )

        self.factory.reset_mock()

        stats = self.analyze()

        self.assertEqual(stats["new_embeddings"], 0)
        self.assertEqual(stats["reused_rankings"], 3)

        self.factory.assert_not_called()

    def test_new_categories_reuse_embeddings(self):

        self.analyze()

        self.classifier.embed_image.reset_mock()

        stats = self.analyze({
            "Vehicles": "a photograph of a vehicle"
        })

        self.assertEqual(stats["new_embeddings"], 0)
        self.assertEqual(stats["reused_embeddings"], 2)
        self.assertEqual(stats["reused_rankings"], 1)

        self.classifier.embed_image.assert_not_called()

    def test_private_images_are_excluded(self):

        self.analyze()

        names = {
            row[0]
            for row in self.connection.execute(
                """
                SELECT filename
                FROM semantic_results
                JOIN media_files
                    ON media_files.id =
                       semantic_results.media_id
                """
            )
        }

        self.assertNotIn("Private.jpg", names)
        self.assertNotIn("Pending.jpg", names)
        self.assertEqual(len(names), 3)

    def test_changed_source_requires_review(self):

        self.analyze()

        (self.source / "Other.jpg").write_bytes(
            b"Changed photograph contents"
        )

        stats = self.analyze()

        self.assertEqual(stats["review"], 1)
        self.assertEqual(stats["ranked"], 2)

    def test_category_configuration_identity(self):

        first = {"A": "one", "B": "two"}
        second = {"B": "two", "A": "one"}

        self.assertEqual(
            make_category_key(first),
            make_category_key(second),
        )

        self.assertNotEqual(
            make_category_key(first),
            make_category_key({"A": "different"}),
        )


if __name__ == "__main__":
    unittest.main()
