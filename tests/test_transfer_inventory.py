"""Tests for persistent and recoverable file transfers."""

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

from src.file_transfer import verified_copy

from src.transfer_inventory import (
    transfer_media,
    initialize_transfer_storage,
)


class TransferInventoryTests(unittest.TestCase):

    def setUp(self):

        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)

        self.source = self.root / "source"
        self.destination = self.root / "destination"

        self.source.mkdir()
        self.destination.mkdir()

        self.original = self.source / "Photo.jpg"
        self.original.write_bytes(b"Test photograph")

        self.target = self.destination / "Photo.jpg"

        self.database_path = self.root / "inventory.sqlite3"

        self.connection = open_database(
            self.database_path
        )

        self.scan_id = start_scan(
            self.connection, self.source
        )

        for item in scan_media(self.source):
            record_media(
                self.connection,
                self.scan_id,
                item,
            )

        finish_scan(self.connection, self.scan_id)

        self.record = dict(
            self.connection.execute(
                "SELECT * FROM media_files"
            ).fetchone()
        )

        initialize_transfer_storage(self.connection)

    def tearDown(self):

        self.connection.close()
        self.temp.cleanup()

    def test_persistent_verified_transfer(self):

        result = transfer_media(
            self.connection,
            self.record,
            self.target,
        )

        self.assertTrue(result["verified"])
        self.assertFalse(result["reused"])

        row = self.connection.execute(
            "SELECT * FROM media_transfers"
        ).fetchone()

        self.assertEqual(row["status"], "verified")
        self.assertEqual(row["sha256"], result["sha256"])

        self.assertEqual(
            self.target.read_bytes(),
            self.original.read_bytes(),
        )

    def test_repeat_transfer_does_not_duplicate(self):

        transfer_media(
            self.connection,
            self.record,
            self.target,
        )

        with patch(
            "src.transfer_inventory.verified_copy",
            side_effect=AssertionError("Unexpected copying"),
        ):

            result = transfer_media(
                self.connection,
                self.record,
                self.target,
            )

        self.assertTrue(result["reused"])

        self.assertEqual(
            len(list(self.destination.iterdir())), 1
        )

    def test_recovery_after_interruption(self):

        def interrupted_copy(*args, **kwargs):

            verified_copy(*args, **kwargs)

            # Simulate interruption after publication
            # but before the database is updated.
            raise KeyboardInterrupt

        with patch(
            "src.transfer_inventory.verified_copy",
            side_effect=interrupted_copy,
        ):

            with self.assertRaises(KeyboardInterrupt):

                transfer_media(
                    self.connection,
                    self.record,
                    self.target,
                )

        self.assertTrue(self.target.exists())

        self.connection.close()

        self.connection = open_database(
            self.database_path
        )

        result = transfer_media(
            self.connection,
            self.record,
            self.target,
        )

        self.assertTrue(result["verified"])
        self.assertTrue(result["reused"])

        self.assertEqual(
            len(list(self.destination.iterdir())), 1
        )

    def test_untracked_destination_protection(self):

        self.target.write_bytes(b"Unrelated photograph")

        with self.assertRaises(FileExistsError):

            transfer_media(
                self.connection,
                self.record,
                self.target,
            )

        self.assertEqual(
            self.target.read_bytes(),
            b"Unrelated photograph",
        )

    def test_failed_transfer_can_be_retried(self):

        with patch(
            "src.transfer_inventory.verified_copy",
            side_effect=OSError("Simulated transfer failure"),
        ):

            with self.assertRaises(OSError):

                transfer_media(
                    self.connection,
                    self.record,
                    self.target,
                )

        status = self.connection.execute(
            "SELECT status FROM media_transfers"
        ).fetchone()[0]

        self.assertEqual(status, "failed")

        result = transfer_media(
            self.connection,
            self.record,
            self.target,
        )

        self.assertTrue(result["verified"])

        status = self.connection.execute(
            "SELECT status FROM media_transfers"
        ).fetchone()[0]

        self.assertEqual(status, "verified")


if __name__ == "__main__":
    unittest.main()
