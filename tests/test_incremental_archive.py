"""Tests for incremental archive planning."""

import hashlib
import tempfile
import unittest

from pathlib import Path, PureWindowsPath

from src.archive_planner import (
    ArchiveCandidate,
    build_archive_plan,
)

from src.incremental_archive import (
    build_incremental_plan,
    is_private,
)


class IncrementalArchiveTests(unittest.TestCase):

    def setUp(self):

        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)

        self.root = Path(self.temp.name)

        self.destination = self.root / "Archive"
        self.destination.mkdir()

        self.content = b"Example photograph contents"

        self.digest = hashlib.sha256(
            self.content
        ).hexdigest()

    def make_plan(self, sensitive="not_flagged", person_folders=()):

        candidate = ArchiveCandidate(
            media_id=1,
            path="D:/Photos/Original.jpg",
            size_bytes=len(self.content),
            sha256=self.digest,
            metadata_type="image",
            sensitive_category=sensitive,
            person_folders=person_folders,
            capture_date="2008-12-25",
            date_confidence="high",
            rankings=(
                {
                    "category": "People and Portraits",
                    "similarity": 0.35,
                },
                {
                    "category": "Other",
                    "similarity": 0.20,
                },
            ),
        )

        return build_archive_plan([candidate])

    def create_existing(self, relative, content=None):

        path = self.destination.joinpath(
            *PureWindowsPath(relative).parts
        )

        path.parent.mkdir(
            parents=True,
            exist_ok=True,
        )

        path.write_bytes(
            self.content if content is None
            else content
        )

        return path

    def test_private_existing_copy_suppresses_all_new_public_placements(self):
        self.create_existing(r"05 - Sensitive Content\Private Review\Original.jpg")
        result = build_incremental_plan(
            self.make_plan(person_folders=("Person 1", "Person 2")),
            self.destination,
        )
        self.assertEqual(result["summary"]["additional_photo_placements"], 0)
        self.assertEqual(result["summary"]["new_copies"], 0)
        self.assertEqual(result["summary"]["copy"], 1)
        self.assertTrue(is_private(result["entries"][0]["destination"]))

    def test_empty_archive(self):

        result = build_incremental_plan(
            self.make_plan(),
            self.destination,
        )

        self.assertEqual(
            result["summary"]["new_copies"], 1
        )

        self.assertEqual(
            result["summary"]["already_archived"], 0
        )

        self.assertEqual(
            result["summary"]["additional_bytes"],
            len(self.content),
        )

    def test_manually_reorganized_file_reused(self):

        existing = self.create_existing(
            r"Family\Christmas 2008.jpg"
        )

        result = build_incremental_plan(
            self.make_plan(),
            self.destination,
        )

        self.assertEqual(
            result["summary"]["new_copies"], 0
        )

        self.assertEqual(
            result["summary"]["already_archived"], 1
        )

        self.assertEqual(
            result["summary"]["additional_bytes"], 0
        )

        self.assertEqual(
            result["entries"][0]["destination"],
            r"Family\Christmas 2008.jpg",
        )

        self.assertEqual(
            existing.read_bytes(),
            self.content,
        )

    def test_existing_filename_collision(self):

        plan = self.make_plan()

        original = plan["entries"][0]["destination"]

        existing = self.create_existing(
            original,
            b"Different photograph contents",
        )

        result = build_incremental_plan(
            plan,
            self.destination,
        )

        self.assertNotEqual(
            result["entries"][0]["destination"],
            original,
        )

        self.assertEqual(
            result["summary"]["new_copies"], 1
        )

        self.assertEqual(
            existing.read_bytes(),
            b"Different photograph contents",
        )

    def test_private_classification_takes_precedence(self):

        existing = self.create_existing(
            r"Family\PrivateExample.jpg"
        )

        result = build_incremental_plan(
            self.make_plan(sensitive="sensitive"),
            self.destination,
        )

        self.assertEqual(
            result["summary"]["new_copies"], 1
        )

        self.assertEqual(
            result["summary"]["privacy_conflicts"], 1
        )

        self.assertTrue(
            is_private(
                result["entries"][0]["destination"]
            )
        )

        self.assertEqual(
            existing.read_bytes(),
            self.content,
        )

    def test_existing_private_content_stays_private(self):

        self.create_existing(
            r"05 - Sensitive Content\Example.jpg"
        )

        result = build_incremental_plan(
            self.make_plan(),
            self.destination,
        )

        self.assertEqual(
            result["summary"]["new_copies"], 0
        )

        self.assertTrue(
            is_private(
                result["entries"][0]["destination"]
            )
        )


if __name__ == "__main__":
    unittest.main()
