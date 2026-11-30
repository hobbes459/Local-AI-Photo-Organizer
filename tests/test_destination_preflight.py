"""Tests for archive destination preflight validation."""

import tempfile
import unittest

from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from src.archive_planner import (
    ArchiveCandidate,
    build_archive_plan,
)

from src.destination_preflight import (
    validate_destination,
    validate_relative_destination,
    PreflightError,
    FAT32_MAX_FILE_SIZE,
)


class DestinationPreflightTests(unittest.TestCase):

    def setUp(self):

        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)

        self.root = Path(self.temp.name)

        self.source = self.root / "Source"
        self.source.mkdir()

        self.destination = self.root / "Archive"

        self.volume = patch(
            "src.destination_preflight.volume_information",
            return_value={
                "filesystem": "NTFS",
                "allocation_unit": 4096,
            },
        )

        self.volume_mock = self.volume.start()
        self.addCleanup(self.volume.stop)

        self.capacity = patch(
            "src.destination_preflight.shutil.disk_usage",
            return_value=SimpleNamespace(
                free=100 * 1024 ** 3
            ),
        )

        self.capacity_mock = self.capacity.start()
        self.addCleanup(self.capacity.stop)

    def make_candidate(
        self,
        media_id=1,
        size=1000,
        digest=None,
    ):

        path = self.source / f"Photo{media_id}.jpg"

        return ArchiveCandidate(
            media_id=media_id,
            path=str(path),
            size_bytes=size,
            sha256=digest or f"{media_id:064x}",
            metadata_type="image",
            sensitive_category="not_flagged",
        )

    def make_plan(self):

        return build_archive_plan([
            self.make_candidate()
        ])

    def validate(self, plan=None, destination=None):

        return validate_destination(
            self.make_plan() if plan is None else plan,
            self.destination if destination is None
                else destination,
            [self.source],
        )

    def test_valid_destination(self):

        result = self.validate()

        self.assertEqual(result["status"], "passed")
        self.assertEqual(result["files_to_copy"], 1)
        self.assertEqual(result["required_bytes"], 1000)
        self.assertEqual(result["allocated_bytes"], 4096)

        # Preflight must not create the archive.
        self.assertFalse(self.destination.exists())

    def test_source_destination_overlap(self):

        for destination in (
            self.source,
            self.source / "Archive",
            self.root,
        ):

            with self.subTest(destination=destination):

                with self.assertRaises(PreflightError):
                    self.validate(destination=destination)

    def test_nonempty_destination_rejected(self):

        self.destination.mkdir()

        existing = self.destination / "Existing.txt"
        existing.write_text("Preserve this file")

        with self.assertRaises(PreflightError):
            self.validate()

        self.assertEqual(
            existing.read_text(),
            "Preserve this file",
        )

    def test_insufficient_capacity(self):

        self.capacity_mock.return_value = (
            SimpleNamespace(free=512)
        )

        with self.assertRaisesRegex(
            PreflightError, "Insufficient"
        ):
            self.validate()

    def test_fat32_file_size_limit(self):

        self.volume_mock.return_value = {
            "filesystem": "FAT32",
            "allocation_unit": 4096,
        }

        plan = build_archive_plan([
            self.make_candidate(
                size=FAT32_MAX_FILE_SIZE + 1
            )
        ])

        with self.assertRaisesRegex(
            PreflightError, "FAT32"
        ):
            self.validate(plan)

    def test_unsafe_relative_paths(self):

        unsafe_paths = [
            r"..\Photo.jpg",
            r"Folder\..\Photo.jpg",
            r"D:\Photo.jpg",
            r"\\Server\Share\Photo.jpg",
            r"Folder\CON.jpg",
            r"Folder\Photo.jpg:stream",
            r"Folder\Photo.jpg.",
        ]

        for value in unsafe_paths:

            with self.subTest(path=value):

                with self.assertRaises(PreflightError):
                    validate_relative_destination(value)

    def test_exact_duplicate_destination_validation(self):

        first = self.make_candidate()

        second = self.make_candidate(
            media_id=2,
            digest=first.sha256,
        )

        plan = build_archive_plan([first, second])

        result = self.validate(plan)

        self.assertEqual(result["files_to_copy"], 1)
        self.assertEqual(result["required_bytes"], 1000)

        duplicate = next(
            entry for entry in plan["entries"]
            if entry["action"] == "exact_duplicate"
        )

        duplicate["destination"] = "Missing.jpg"

        with self.assertRaises(PreflightError):
            self.validate(plan)

    def test_manifest_summary_mismatch(self):

        plan = self.make_plan()

        plan["summary"]["required_bytes"] = 1

        with self.assertRaisesRegex(
            PreflightError, "summary mismatch"
        ):
            self.validate(plan)

    def test_excessive_path_length(self):

        plan = self.make_plan()

        plan["entries"][0]["destination"] = (
            "\\".join(["Folder" * 15] * 4)
            + "\\Photo.jpg"
        )

        with self.assertRaisesRegex(
            PreflightError, "too long"
        ):
            self.validate(plan)

    def test_file_directory_conflict(self):

        plan = build_archive_plan([
            self.make_candidate(1),
            self.make_candidate(2),
        ])

        plan["entries"][0]["destination"] = "Folder"
        plan["entries"][1]["destination"] = r"Folder\Photo.jpg"

        with self.assertRaisesRegex(
            PreflightError, "path conflict"
        ):
            self.validate(plan)


if __name__ == "__main__":
    unittest.main()
