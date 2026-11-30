"""Automated tests for exact duplicate detection."""

import hashlib
import tempfile
import unittest

from pathlib import Path

from src.scanner import scan_media

from src.database import (
    open_database,
    start_scan,
    record_media,
    finish_scan,
)

from src.duplicates import (
    hash_file,
    candidate_groups,
    group_exact_duplicates,
)


class DuplicateTests(unittest.TestCase):

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)

    def tearDown(self):
        self.temp.cleanup()

    def test_known_hash(self):

        path = self.root / "Photo.jpg"
        path.write_bytes(b"abc")

        expected = hashlib.sha256(b"abc").hexdigest()

        self.assertEqual(hash_file(path), expected)

    def test_different_filenames_same_content(self):

        first = self.root / "Original.jpg"
        second = self.root / "Renamed.png"

        first.write_bytes(b"Identical image content")
        second.write_bytes(b"Identical image content")

        self.assertEqual(
            hash_file(first),
            hash_file(second)
        )

    def test_same_size_different_content(self):

        first = self.root / "First.jpg"
        second = self.root / "Second.jpg"

        first.write_bytes(b"AAAA")
        second.write_bytes(b"BBBB")

        self.assertNotEqual(
            hash_file(first),
            hash_file(second)
        )

    def test_changed_file_detection(self):

        path = self.root / "Photo.jpg"
        path.write_bytes(b"12345678")

        with self.assertRaises(OSError):
            hash_file(path, expected_size=4)

    def test_cross_scan_duplicate_detection(self):

        source_a = self.root / "SourceA"
        source_b = self.root / "SourceB"

        source_a.mkdir()
        source_b.mkdir()

        (source_a / "Photo.jpg").write_bytes(b"AAAA")
        (source_b / "Copy.jpg").write_bytes(b"AAAA")
        (source_b / "Different.jpg").write_bytes(b"BBBB")

        # This unique-size file should not become
        # a duplicate candidate.
        (source_b / "Unique.jpg").write_bytes(b"UNIQUE")

        connection = open_database(
            self.root / "inventory.sqlite3"
        )

        try:

            scan_ids = []

            for source in (source_a, source_b):

                scan_id = start_scan(connection, source)

                for record in scan_media(source):
                    record_media(connection, scan_id, record)

                finish_scan(connection, scan_id)
                scan_ids.append(scan_id)

            candidates = list(
                candidate_groups(connection, scan_ids)
            )

            self.assertEqual(len(candidates), 1)
            self.assertEqual(len(candidates[0]), 3)

            duplicates = group_exact_duplicates(
                candidates[0]
            )

            self.assertEqual(len(duplicates), 1)

            matching_files = next(iter(duplicates.values()))

            self.assertEqual(len(matching_files), 2)

            names = {
                record["filename"]
                for record in matching_files
            }

            self.assertEqual(
                names,
                {"Photo.jpg", "Copy.jpg"}
            )

        finally:
            connection.close()


if __name__ == "__main__":
    unittest.main()
