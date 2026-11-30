"""Tests for independent physical archive verification."""

import unittest

from pathlib import Path, PureWindowsPath

import test_migration_execution as fixtures

from src.archive_audit import audit_archive


class ArchiveAuditTests(unittest.TestCase):

    def setUp(self):

        self.fixture = fixtures.MigrationExecutionTests(
            "test_prepare_and_execute_migration"
        )

        self.addCleanup(self.fixture.doCleanups)
        self.fixture.setUp()

        self.connection = self.fixture.connection
        self.destination = self.fixture.destination
        self.plan = self.fixture.plan

        self.fixture.execute()

    def audit(self):

        return audit_archive(
            self.connection,
            self.fixture.session_id,
        )

    def first_copy(self):

        entry = next(
            item for item in self.plan["entries"]
            if item["action"] == "copy"
        )

        relative = PureWindowsPath(
            entry["destination"]
        )

        return self.destination.joinpath(
            *relative.parts
        )

    def test_successful_archive_audit(self):

        result = self.audit()

        self.assertEqual(
            result["audit_status"], "passed"
        )

        self.assertTrue(
            result["archive_integrity_verified"]
        )

        summary = result["summary"]

        self.assertEqual(summary["verified_copies"], 2)

        self.assertEqual(
            summary["verified_duplicate_references"],
            1,
        )

        self.assertEqual(summary["excluded"], 1)

        self.assertEqual(result["issues"], [])

    def test_missing_archive_file(self):

        self.first_copy().unlink()

        result = self.audit()

        self.assertEqual(
            result["audit_status"], "failed"
        )

        self.assertEqual(
            result["summary"]["missing_copies"], 1
        )

    def test_truncated_archive_file(self):

        self.first_copy().write_bytes(b"x")

        result = self.audit()

        self.assertEqual(
            result["audit_status"], "failed"
        )

        self.assertEqual(
            result["summary"]["size_mismatches"], 1
        )

    def test_same_size_corruption_detected(self):

        target = self.first_copy()

        contents = bytearray(target.read_bytes())

        contents[0] ^= 255

        target.write_bytes(contents)

        result = self.audit()

        self.assertEqual(
            result["audit_status"], "failed"
        )

        self.assertEqual(
            result["summary"]["hash_mismatches"], 1
        )

    def test_unexpected_archive_file(self):

        unexpected = (
            self.destination / "Unexpected.txt"
        )

        unexpected.write_text("Preserve this file")

        result = self.audit()

        self.assertEqual(
            result["summary"]["unexpected_files"], 1
        )

        self.assertEqual(
            result["audit_status"], "failed"
        )

        self.assertEqual(
            unexpected.read_text(),
            "Preserve this file",
        )

    def test_changed_duplicate_source(self):

        duplicate = next(
            item for item in self.plan["entries"]
            if item["action"] == "exact_duplicate"
        )

        Path(duplicate["source"]).write_bytes(
            b"Changed original after migration"
        )

        result = self.audit()

        self.assertEqual(
            result["audit_status"], "incomplete"
        )

        self.assertTrue(
            result["archive_integrity_verified"]
        )

        self.assertEqual(
            result["summary"][
                "changed_or_unavailable_sources"
            ],
            1,
        )


if __name__ == "__main__":
    unittest.main()
