"""Tests for migration session binding and verification."""

import tempfile
import unittest

from pathlib import Path
from unittest.mock import patch

from src.migration_session import (
    create_migration_binding,
    verify_migration_binding,
    manifest_fingerprint,
    MigrationSessionError,
)


class MigrationSessionTests(unittest.TestCase):

    def setUp(self):

        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)

        self.root = Path(self.temp.name)

        self.source = self.root / "Source"
        self.source.mkdir()

        self.destination = self.root / "Archive"

        self.plan = {
            "entries": [
                {
                    "media_id": 1,
                    "action": "copy",
                    "size_bytes": 1000,
                }
            ],
            "summary": {"copy": 1},
        }

        volume = patch(
            "src.migration_session.volume_identity",
            return_value="example-volume-a",
        )

        self.volume = volume.start()
        self.addCleanup(volume.stop)

        preflight = patch(
            "src.migration_session.validate_destination",
            return_value={"status": "passed"},
        )

        self.preflight = preflight.start()
        self.addCleanup(preflight.stop)

    def create(self):

        return create_migration_binding(
            self.plan,
            self.destination,
            [self.source],
        )

    def verify(self, binding):

        return verify_migration_binding(
            binding,
            self.plan,
            self.destination,
            [self.source],
        )

    def test_valid_binding(self):

        binding = self.create()

        self.assertTrue(self.verify(binding))

        self.assertFalse(self.destination.exists())

        self.preflight.assert_called_once()

    def test_manifest_fingerprint_deterministic(self):

        first = {"a": 1, "b": 2}
        second = {"b": 2, "a": 1}

        self.assertEqual(
            manifest_fingerprint(first),
            manifest_fingerprint(second),
        )

    def test_changed_manifest_rejected(self):

        binding = self.create()

        self.plan["entries"][0]["size_bytes"] = 2000

        with self.assertRaises(MigrationSessionError):

            self.verify(binding)

    def test_changed_volume_rejected(self):

        binding = self.create()

        self.volume.return_value = "example-volume-b"

        with self.assertRaises(MigrationSessionError):

            self.verify(binding)

    def test_changed_destination_rejected(self):

        binding = self.create()

        self.destination = self.root / "Different Archive"

        with self.assertRaises(MigrationSessionError):

            self.verify(binding)

    def test_changed_sources_rejected(self):

        binding = self.create()

        self.source = self.root / "Different Source"

        with self.assertRaises(MigrationSessionError):

            self.verify(binding)

    def test_volume_change_during_preflight(self):

        self.volume.side_effect = [
            "example-volume-a",
            "example-volume-b",
        ]

        with self.assertRaises(MigrationSessionError):

            self.create()

    def test_existing_archive_binding_verification(self):

        binding = self.create()

        self.destination.mkdir()

        existing = self.destination / "Existing.txt"
        existing.write_text("Preserve existing contents")

        # Binding verification itself must not require
        # an empty archive or modify its existing files.
        self.assertTrue(self.verify(binding))

        self.assertEqual(
            existing.read_text(),
            "Preserve existing contents",
        )

        self.preflight.assert_called_once()


if __name__ == "__main__":
    unittest.main()
