"""End-to-end validation of physical archive creation."""

import unittest

from pathlib import PureWindowsPath

import test_archive_inventory as fixtures

from src.duplicates import hash_file

from src.destination_preflight import (
    validate_destination,
)

from src.transfer_inventory import (
    initialize_transfer_storage,
    transfer_media,
)


class ArchiveMigrationTests(unittest.TestCase):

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

    def test_complete_physical_archive(self):

        # Analyze the temporary source collection.
        report = self.fixture.process()

        # Generate the copy-free archive manifest.
        plan = self.fixture.plan(report)

        # Verify the proposed destination.
        preflight = validate_destination(
            plan,
            self.destination,
            [self.source],
        )

        self.assertEqual(
            preflight["status"], "passed"
        )

        self.assertEqual(
            preflight["files_to_copy"], 2
        )

        self.assertFalse(
            self.destination.exists()
        )

        initialize_transfer_storage(
            self.connection
        )

        # Copy only unique archive representatives.
        copy_entries = [
            entry for entry in plan["entries"]
            if entry["action"] == "copy"
        ]

        def execute_test_transfers():

            for entry in copy_entries:

                relative = PureWindowsPath(
                    entry["destination"]
                )

                target = self.destination.joinpath(
                    *relative.parts
                )

                target.parent.mkdir(
                    parents=True,
                    exist_ok=True,
                )

                record = self.connection.execute(
                    """
                    SELECT *
                    FROM media_files
                    WHERE id = ?
                    """,
                    (entry["media_id"],),
                ).fetchone()

                transfer_media(
                    self.connection,
                    record,
                    target,
                    expected_sha256=entry["sha256"],
                )

                # Independently verify the physical copy.
                self.assertTrue(target.is_file())

                self.assertEqual(
                    target.stat().st_size,
                    entry["size_bytes"],
                )

                self.assertEqual(
                    hash_file(target),
                    entry["sha256"],
                )

        execute_test_transfers()

        # Verify exact duplicates reference valid
        # archive files without producing extra copies.
        for entry in plan["entries"]:

            if entry["action"] != "exact_duplicate":
                continue

            relative = PureWindowsPath(
                entry["destination"]
            )

            target = self.destination.joinpath(
                *relative.parts
            )

            self.assertTrue(target.is_file())

            self.assertEqual(
                hash_file(target),
                entry["sha256"],
            )

        files_before = {
            str(path.relative_to(self.destination)):
                hash_file(path)
            for path in self.destination.rglob("*")
            if path.is_file()
        }

        self.assertEqual(len(files_before), 2)

        # Repeat the same individual transfers.
        # Persistent transfer records should prevent
        # redundant copies or filename collisions.
        execute_test_transfers()

        files_after = {
            str(path.relative_to(self.destination)):
                hash_file(path)
            for path in self.destination.rglob("*")
            if path.is_file()
        }

        self.assertEqual(
            files_before,
            files_after,
        )

        # Confirm that all original files are unchanged.
        original_contents = (
            self.fixture.fixture.original_contents
        )

        final_contents = {
            path.name: path.read_bytes()
            for path in self.source.iterdir()
        }

        self.assertEqual(
            final_contents,
            original_contents,
        )


if __name__ == "__main__":
    unittest.main()
