"""Tests for persistent person groups and labels."""

import math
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
from src.sensitive_inventory import make_policy_key, save_result

from src.sensitive_classifier import (
    DEFAULT_SENSITIVE_THRESHOLD,
    DEFAULT_REVIEW_THRESHOLD,
)

from src.face_inventory import run_face_analysis

from src.person_inventory import (
    initialize_person_storage,
    run_person_grouping,
    assign_group_label,
)


class PersonInventoryTests(unittest.TestCase):

    def setUp(self):

        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.source = self.root / "source"
        self.source.mkdir()

        files = {
            "Original.jpg": b"First photograph",
            "Copy.jpg": b"First photograph",
            "Related.jpg": b"Related photograph",
            "Different.jpg": b"Different photograph",
            "Private.jpg": b"Private placeholder",
            "Pending.jpg": b"Pending placeholder",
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

        initialize_person_storage(self.connection)

        policy = make_policy_key(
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
                policy,
                hash_file(record["path"]),
                signature,
                {
                    "category": category,
                    "score": 0.0,
                },
            )

        self.connection.commit()

        analyzer = Mock()

        analyzer.analyze_file.side_effect = (
            self.simulated_analysis
        )

        run_face_analysis(
            self.connection,
            [self.scan_id],
            analyzer_factory=Mock(return_value=analyzer),
        )

    def tearDown(self):

        self.connection.close()
        self.temp.cleanup()

    def simulated_analysis(self, filename):

        angles = {
            "Original.jpg": 0,
            "Copy.jpg": 0,
            "Related.jpg": 10,
            "Different.jpg": 90,
        }

        angle = math.radians(
            angles[Path(filename).name]
        )

        vector = np.zeros(128, dtype=np.float32)

        vector[0] = math.cos(angle)
        vector[1] = math.sin(angle)

        return [{
            "bounding_box": [20.0, 20.0, 80.0, 80.0],
            "landmarks": [20.0] * 10,
            "detection_score": 0.98,
            "embedding": vector,
        }]

    def group(self, **kwargs):

        return run_person_grouping(
            self.connection,
            [self.scan_id],
            **kwargs,
        )

    def find_largest_group(self, run_id):

        return self.connection.execute(
            """
            SELECT anchor_sha256, anchor_face_index
            FROM person_group_members
            WHERE run_id = ?
            AND anchor_sha256 IS NOT NULL
            GROUP BY anchor_sha256, anchor_face_index
            ORDER BY COUNT(*) DESC
            LIMIT 1
            """,
            (run_id,),
        ).fetchone()

    def test_persistent_groups_and_duplicate_reuse(self):

        stats = self.group()

        self.assertEqual(stats["eligible_images"], 4)
        self.assertEqual(stats["unique_images"], 3)
        self.assertEqual(stats["faces"], 3)
        self.assertEqual(stats["groups"], 2)
        self.assertEqual(stats["matched_faces"], 1)

        sources = self.connection.execute(
            "SELECT COUNT(*) FROM person_group_sources"
        ).fetchone()[0]

        self.assertEqual(sources, 4)

    def test_ineligible_images_excluded(self):

        stats = self.group()

        self.assertEqual(stats["gated_out"], 2)

        names = {
            row[0]
            for row in self.connection.execute(
                """
                SELECT filename
                FROM person_group_sources
                JOIN media_files
                    ON media_files.id =
                       person_group_sources.media_id
                """
            )
        }

        self.assertNotIn("Private.jpg", names)
        self.assertNotIn("Pending.jpg", names)

    def test_changed_source_excluded(self):

        (self.source / "Related.jpg").write_bytes(
            b"Changed photograph"
        )

        stats = self.group()

        self.assertEqual(
            stats["stale_or_unavailable"], 1
        )

        self.assertEqual(stats["faces"], 2)

    def test_labels_survive_regrouping(self):

        first = self.group()

        anchor = self.find_largest_group(
            first["run_id"]
        )

        count = assign_group_label(
            self.connection,
            first["run_id"],
            anchor["anchor_sha256"],
            anchor["anchor_face_index"],
            "Example Person",
        )

        self.assertEqual(count, 2)

        second = self.group(
            match_threshold=0.70
        )

        self.assertNotEqual(
            first["run_id"], second["run_id"]
        )

        labels = self.connection.execute(
            "SELECT person_name FROM person_labels"
        ).fetchall()

        self.assertEqual(len(labels), 2)

        self.assertTrue(
            all(
                row["person_name"] == "Example Person"
                for row in labels
            )
        )

    def test_conflicting_label_not_overwritten(self):

        stats = self.group()

        anchor = self.find_largest_group(
            stats["run_id"]
        )

        arguments = (
            self.connection,
            stats["run_id"],
            anchor["anchor_sha256"],
            anchor["anchor_face_index"],
        )

        assign_group_label(
            *arguments, "Example Person"
        )

        with self.assertRaises(ValueError):

            assign_group_label(
                *arguments, "Conflicting Name"
            )

        names = {
            row[0]
            for row in self.connection.execute(
                "SELECT person_name FROM person_labels"
            )
        }

        self.assertEqual(names, {"Example Person"})

    def test_grouping_persistence_after_reopening(self):

        stats = self.group()

        self.connection.close()

        self.connection = open_database(
            self.database_path
        )

        count = self.connection.execute(
            """
            SELECT COUNT(*)
            FROM person_group_members
            WHERE run_id = ?
            """,
            (stats["run_id"],),
        ).fetchone()[0]

        self.assertEqual(count, 3)


if __name__ == "__main__":
    unittest.main()
