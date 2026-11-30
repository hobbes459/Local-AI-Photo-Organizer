"""Automated tests for verified file transfers."""

import hashlib
import tempfile
import unittest

from pathlib import Path
from unittest.mock import patch

from src.file_transfer import verified_copy


class FileTransferTests(unittest.TestCase):

    def setUp(self):

        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)

        self.source_directory = self.root / "source"
        self.destination = self.root / "destination"

        self.source_directory.mkdir()
        self.destination.mkdir()

        self.source = self.source_directory / "Photo.jpg"
        self.content = b"Simulated photograph contents"

        self.source.write_bytes(self.content)

    def tearDown(self):

        self.temp.cleanup()

    def test_successful_verified_copy(self):

        result = verified_copy(
            self.source,
            self.destination,
        )

        copied = Path(result["destination_path"])

        self.assertTrue(result["verified"])
        self.assertEqual(copied.read_bytes(), self.content)
        self.assertEqual(
            self.source.read_bytes(),
            self.content,
        )
        self.assertEqual(
            result["sha256"],
            hashlib.sha256(self.content).hexdigest(),
        )
        self.assertEqual(
            result["size_bytes"],
            len(self.content),
        )

    def test_filename_collision(self):

        existing = self.destination / "Photo.jpg"
        existing.write_bytes(b"Different photograph")

        result = verified_copy(
            self.source,
            self.destination,
        )

        copied = Path(result["destination_path"])

        self.assertEqual(copied.name, "Photo (1).jpg")

        self.assertEqual(
            existing.read_bytes(),
            b"Different photograph",
        )

        self.assertEqual(
            copied.read_bytes(),
            self.content,
        )

    def test_expected_hash_mismatch(self):

        with self.assertRaises(OSError):

            verified_copy(
                self.source,
                self.destination,
                expected_sha256="0" * 64,
            )

        self.assertEqual(
            list(self.destination.iterdir()),
            [],
        )

        self.assertTrue(self.source.exists())

    def test_insufficient_storage(self):

        with patch(
            "src.file_transfer.check_destination_capacity",
            side_effect=OSError("Insufficient storage"),
        ):

            with self.assertRaises(OSError):

                verified_copy(
                    self.source,
                    self.destination,
                )

        self.assertEqual(
            list(self.destination.iterdir()),
            [],
        )

    def test_failed_destination_verification(self):

        with patch(
            "src.file_transfer.hash_file",
            return_value="0" * 64,
        ):

            with self.assertRaises(OSError):

                verified_copy(
                    self.source,
                    self.destination,
                )

        # A failed copy must not leave an incomplete
        # or unverified destination file.
        self.assertEqual(
            list(self.destination.iterdir()),
            [],
        )

        self.assertEqual(
            self.source.read_bytes(),
            self.content,
        )

    def test_changed_source_size(self):

        with self.assertRaises(OSError):

            verified_copy(
                self.source,
                self.destination,
                expected_size=1,
            )

        self.assertEqual(
            list(self.destination.iterdir()),
            [],
        )

    def test_same_directory_rejected(self):

        with self.assertRaises(ValueError):

            verified_copy(
                self.source,
                self.source_directory,
            )

        self.assertEqual(
            self.source.read_bytes(),
            self.content,
        )


if __name__ == "__main__":
    unittest.main()
