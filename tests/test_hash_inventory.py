"""Tests for persistent duplicate analysis."""

import tempfile
import unittest

from pathlib import Path
from unittest.mock import patch

from src.scanner import scan_media

from src.database import (
    open_database,
    start_scan,
    record_media,
    finish_scan,
)

from src.duplicates import hash_file
from src.hash_inventory import run_duplicate_analysis


class HashInventoryTests(unittest.TestCase):

    def setUp(self):

        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.source = self.root / "source"
        self.source.mkdir()

        subfolder = self.source / "Subfolder"
        subfolder.mkdir()

        self.original = self.source / "Original.jpg"
        self.copy = subfolder / "Copy.jpg"
        self.different = self.source / "Different.jpg"

        self.original.write_bytes(b"AAAA")
        self.copy.write_bytes(b"AAAA")
        self.different.write_bytes(b"BBBB")

        (self.source / "Unique.jpg").write_bytes(b"UNIQUE")

        self.connection = open_database(
            self.root / "inventory.sqlite3"
        )

        self.scan_id = start_scan(
            self.connection, self.source
        )

        for record in scan_media(self.source):
            record_media(
                self.connection, self.scan_id, record
            )

        finish_scan(self.connection, self.scan_id)

    def tearDown(self):

        self.connection.close()
        self.temp.cleanup()

    def test_persistent_hash_reuse(self):

        first = run_duplicate_analysis(
            self.connection, [self.scan_id]
        )

        self.assertEqual(first["new_hashes"], 3)
        self.assertEqual(first["duplicate_groups"], 1)
        self.assertEqual(first["redundant_files"], 1)
        self.assertEqual(first["redundant_bytes"], 4)

        # Confirm a repeat analysis does not read file contents.
        with patch(
            "src.hash_inventory.hash_file",
            side_effect=AssertionError("Unexpected rehash"),
        ):

            second = run_duplicate_analysis(
                self.connection, [self.scan_id]
            )

        self.assertEqual(second["new_hashes"], 0)
        self.assertEqual(second["cached_hashes"], 3)
        self.assertEqual(second["duplicate_groups"], 1)

    def test_changed_file_invalidates_hash(self):

        run_duplicate_analysis(
            self.connection, [self.scan_id]
        )

        self.copy.write_bytes(b"CHANGED")

        results = run_duplicate_analysis(
            self.connection, [self.scan_id]
        )

        self.assertEqual(results["errors"], 1)
        self.assertEqual(results["duplicate_groups"], 0)

        errors = self.connection.execute(
            "SELECT COUNT(*) FROM hash_errors"
        ).fetchone()[0]

        self.assertEqual(errors, 1)

    def test_interruption_preserves_progress(self):

        calls = 0

        def interrupt_second_hash(*args, **kwargs):

            nonlocal calls
            calls += 1

            if calls == 2:
                raise KeyboardInterrupt

            return hash_file(*args, **kwargs)

        with patch(
            "src.hash_inventory.hash_file",
            side_effect=interrupt_second_hash,
        ):

            with self.assertRaises(KeyboardInterrupt):

                run_duplicate_analysis(
                    self.connection, [self.scan_id]
                )

        # Reopen the database to prove progress was saved.
        self.connection.close()

        self.connection = open_database(
            self.root / "inventory.sqlite3"
        )

        results = run_duplicate_analysis(
            self.connection, [self.scan_id]
        )

        self.assertEqual(results["cached_hashes"], 1)
        self.assertEqual(results["new_hashes"], 2)
        self.assertEqual(results["duplicate_groups"], 1)

    def test_inventory_directory_exclusion(self):

        results = run_duplicate_analysis(
            self.connection,
            [self.scan_id],
            excluded_directories=[
                self.source / "Subfolder"
            ],
        )

        self.assertEqual(results["new_hashes"], 2)
        self.assertEqual(results["duplicate_groups"], 0)


if __name__ == "__main__":
    unittest.main()
