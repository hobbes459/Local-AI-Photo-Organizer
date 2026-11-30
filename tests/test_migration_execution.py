"""Tests for persistent archive migration execution."""

import json
import unittest

from pathlib import PureWindowsPath
from unittest.mock import patch

import test_archive_inventory as fixtures

from src.duplicates import hash_file
from src.transfer_inventory import transfer_media

from src.migration_session import MigrationSessionError

from src.migration_execution import (
    prepare_migration,
    execute_migration,
    load_migration,
)


class MigrationExecutionTests(unittest.TestCase):

    def setUp(self):

        self.fixture = fixtures.ArchiveInventoryTests(
            "test_complete_archive_plan"
        )

        self.addCleanup(
            self.fixture.doCleanups
        )

        self.fixture.setUp()

        self.connection = self.fixture.connection
        self.source = self.fixture.source

        self.destination = (
            self.fixture.fixture.root / "Archive"
        )

        report = self.fixture.process()

        self.plan = self.fixture.plan(report)

        self.session_id = prepare_migration(
            self.connection,
            self.plan,
            self.destination,
            [self.source],
        )

    def session_status(self):

        row, _, _ = load_migration(
            self.connection,
            self.session_id,
        )

        return row["status"]

    def execute(self, **kwargs):

        return execute_migration(
            self.connection,
            self.session_id,
            **kwargs,
        )

    def verify_archive(self):

        files = [
            path for path in self.destination.rglob("*")
            if path.is_file()
        ]

        self.assertEqual(len(files), 2)

        for entry in self.plan["entries"]:

            if entry["action"] not in (
                "copy", "exact_duplicate"
            ):
                continue

            relative = PureWindowsPath(
                entry["destination"]
            )

            target = self.destination.joinpath(
                *relative.parts
            )

            self.assertEqual(
                hash_file(target),
                entry["sha256"],
            )

        original_contents = (
            self.fixture.fixture.original_contents
        )

        current_contents = {
            path.name: path.read_bytes()
            for path in self.source.iterdir()
        }

        self.assertEqual(
            current_contents,
            original_contents,
        )

    def test_prepare_and_execute_migration(self):

        self.assertEqual(
            self.session_status(), "prepared"
        )

        self.assertFalse(self.destination.exists())

        stats = self.execute()

        self.assertEqual(stats["new_copies"], 2)
        self.assertEqual(stats["verified_copies"], 2)
        self.assertEqual(stats["exact_duplicates"], 1)
        self.assertEqual(stats["excluded"], 1)

        self.assertEqual(
            self.session_status(), "transferred"
        )

        self.verify_archive()

    def test_interrupted_migration_resume(self):

        calls = 0

        def interrupted_transfer(*args, **kwargs):

            nonlocal calls

            calls += 1

            if calls == 2:
                raise KeyboardInterrupt()

            return transfer_media(*args, **kwargs)

        with patch(
            "src.migration_execution.transfer_media",
            side_effect=interrupted_transfer,
        ):

            with self.assertRaises(KeyboardInterrupt):
                self.execute()

        self.assertEqual(
            self.session_status(), "interrupted"
        )

        files = [
            path for path in self.destination.rglob("*")
            if path.is_file()
        ]

        self.assertEqual(len(files), 1)

        stats = self.execute()

        self.assertEqual(stats["new_copies"], 1)
        self.assertEqual(stats["reused_copies"], 1)
        self.assertEqual(stats["verified_copies"], 2)

        self.assertEqual(
            self.session_status(), "transferred"
        )

        self.verify_archive()

    def test_repeat_execution_does_not_duplicate(self):

        self.execute()

        second = self.execute()

        self.assertEqual(second["new_copies"], 0)
        self.assertEqual(second["reused_copies"], 2)

        self.verify_archive()

    def test_changed_source_prevents_transfer(self):

        first = next(
            entry for entry in self.plan["entries"]
            if entry["action"] == "copy"
        )

        from pathlib import Path

        Path(first["source"]).write_bytes(
            b"Changed after migration preparation"
        )

        with self.assertRaises(
            (MigrationSessionError, OSError)
        ):

            self.execute()

        self.assertEqual(
            self.session_status(), "failed"
        )

    def test_changed_saved_manifest_rejected(self):

        changed = json.loads(
            json.dumps(self.plan)
        )

        changed["summary"]["required_bytes"] += 1

        self.connection.execute(
            """
            UPDATE migration_sessions
            SET plan_json = ?
            WHERE id = ?
            """,
            (
                json.dumps(changed),
                self.session_id,
            ),
        )

        self.connection.commit()

        with self.assertRaises(MigrationSessionError):

            self.execute()

        self.assertFalse(self.destination.exists())


if __name__ == "__main__":
    unittest.main()
