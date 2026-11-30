"""Tests for persistent visual duplicate analysis."""

import tempfile
import unittest

from pathlib import Path
from unittest.mock import patch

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

from src.sensitive_classifier import (
    DEFAULT_SENSITIVE_THRESHOLD,
    DEFAULT_REVIEW_THRESHOLD,
)

from src.sensitive_inventory import (
    make_policy_key,
    save_result,
)

from src.visual_inventory import (
    initialize_visual_storage,
    run_visual_analysis,
)


class VisualInventoryTests(unittest.TestCase):

    def setUp(self):

        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.source = self.root / "source"
        self.source.mkdir()

        files = {
            "Original.jpg": b"Original photograph",
            "Copy.jpg": b"Original photograph",
            "Modified.jpg": b"Modified photograph",
            "Similar.jpg": b"Similar photograph",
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

        initialize_visual_storage(self.connection)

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

    def tearDown(self):

        self.connection.close()
        self.temp.cleanup()

    def simulated_fingerprint(self, filename):

        name = Path(filename).name

        fingerprints = {
            "Original.jpg": 1000,
            "Copy.jpg": 1000,
            "Modified.jpg": 1000,
            "Similar.jpg": 1001,
        }

        # Private and pending files must never reach
        # the general visual fingerprinting engine.
        return fingerprints[name]

    def analyze(self):

        return run_visual_analysis(
            self.connection, [self.scan_id]
        )

    def test_persistent_visual_matches(self):

        with patch(
            "src.visual_inventory.fingerprint_file",
            side_effect=self.simulated_fingerprint,
        ) as model:

            stats = self.analyze()

        self.assertEqual(stats["eligible"], 4)
        self.assertEqual(stats["gated_out"], 2)
        self.assertEqual(stats["new_fingerprints"], 3)
        self.assertEqual(stats["reused"], 1)
        self.assertEqual(stats["equal_fingerprint_groups"], 1)
        self.assertEqual(stats["similar_fingerprint_pairs"], 1)
        self.assertEqual(model.call_count, 3)

        match = self.connection.execute(
            """
            SELECT distance
            FROM visual_matches
            WHERE run_id = ?
            """,
            (stats["run_id"],),
        ).fetchone()

        self.assertEqual(match["distance"], 1)

    def test_fingerprint_reuse_after_reopening(self):

        with patch(
            "src.visual_inventory.fingerprint_file",
            side_effect=self.simulated_fingerprint,
        ):

            self.analyze()

        self.connection.close()

        self.connection = open_database(
            self.database_path
        )

        with patch(
            "src.visual_inventory.fingerprint_file",
            side_effect=AssertionError(
                "Unexpected fingerprint recalculation"
            ),
        ):

            stats = self.analyze()

        self.assertEqual(stats["new_fingerprints"], 0)
        self.assertEqual(stats["reused"], 4)
        self.assertEqual(stats["similar_fingerprint_pairs"], 1)

    def test_changed_source_requires_review(self):

        path = self.source / "Modified.jpg"
        path.write_bytes(b"Changed source contents")

        with patch(
            "src.visual_inventory.fingerprint_file",
            side_effect=self.simulated_fingerprint,
        ):

            stats = self.analyze()

        self.assertEqual(stats["review"], 1)
        self.assertEqual(stats["equal_fingerprint_groups"], 0)

        row = self.connection.execute(
            """
            SELECT status
            FROM visual_members
            JOIN media_files
              ON visual_members.media_id = media_files.id
            WHERE run_id = ?
            AND filename = 'Modified.jpg'
            """,
            (stats["run_id"],),
        ).fetchone()

        self.assertEqual(row["status"], "review")

    def test_private_and_pending_images_excluded(self):

        with patch(
            "src.visual_inventory.fingerprint_file",
            side_effect=self.simulated_fingerprint,
        ):

            stats = self.analyze()

        names = {
            row[0]
            for row in self.connection.execute(
                """
                SELECT filename
                FROM visual_members
                JOIN media_files
                  ON visual_members.media_id = media_files.id
                WHERE run_id = ?
                """,
                (stats["run_id"],),
            )
        }

        self.assertNotIn("Private.jpg", names)
        self.assertNotIn("Pending.jpg", names)
        self.assertEqual(len(names), 4)


if __name__ == "__main__":
    unittest.main()
