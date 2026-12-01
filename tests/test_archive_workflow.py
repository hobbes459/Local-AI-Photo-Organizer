"""Tests for the automatic media archival workflow."""

import csv
import sqlite3
import tempfile
import unittest

from pathlib import Path
from unittest.mock import patch

from PIL import Image

from src.archive_workflow import (
    run_archive_workflow,
    build_settings,
    workflow_lock,
)


class ArchiveWorkflowTests(unittest.TestCase):

    def test_complete_workflow_and_resume(self):

        with tempfile.TemporaryDirectory() as directory:

            root = Path(directory)

            source = root / "Source"
            source.mkdir()

            destination = root / "Archive"
            database = root / "workflow.sqlite3"

            original = source / "Original.png"

            Image.new(
                "RGB", (640, 480), "blue"
            ).save(original)

            (source / "Backup.png").write_bytes(
                original.read_bytes()
            )

            (source / "Source.ts").write_text(
                "export const example = 123;",
                encoding="utf-8",
            )

            originals = {
                path.name: path.read_bytes()
                for path in source.iterdir()
            }

            def execute():

                return run_archive_workflow(
                    source,
                    destination,
                    database_path=database,
                )

            # Interrupt after planning and preparation,
            # but before physical copying begins.
            with patch(
                "src.archive_workflow.execute_migration",
                side_effect=KeyboardInterrupt,
            ):

                with self.assertRaises(KeyboardInterrupt):
                    execute()

            # Confirm that the saved discovery and
            # planning stages are reused.
            with patch(
                "src.archive_workflow.run_scan",
                side_effect=AssertionError("Repeated scan"),
            ), patch(
                "src.archive_workflow.run_processing_pipeline",
                side_effect=AssertionError("Repeated analysis"),
            ):

                result = execute()

            self.assertEqual(result["status"], "passed")

            summary = result["archive_summary"]

            self.assertEqual(summary["copy"], 1)
            self.assertEqual(summary["exact_duplicate"], 1)
            self.assertEqual(summary["excluded"], 1)

            self.assertEqual(
                result["audit"]["summary"]["verified_copies"],
                1,
            )

            # Repeating a completed workflow returns
            # its saved completion report.
            repeated = execute()

            self.assertEqual(result, repeated)

            files = [
                path for path in destination.rglob("*")
                if path.is_file()
            ]

            date_index = destination / "Photo Dates.csv"
            self.assertEqual(len(files), 2)
            with date_index.open(encoding="utf-8-sig", newline="") as stream:
                rows = list(csv.DictReader(stream))
            self.assertEqual(len(rows), 1)
            self.assertEqual(destination / rows[0]["archive_path"], next(
                path for path in files if path != date_index
            ))
            self.assertTrue(rows[0]["capture_date"])

            self.assertEqual(
                {
                    path.name: path.read_bytes()
                    for path in source.iterdir()
                },
                originals,
            )

            connection = sqlite3.connect(database)

            try:

                count = connection.execute(
                    "SELECT COUNT(*) FROM scan_runs"
                ).fetchone()[0]

                self.assertEqual(count, 1)

            finally:

                connection.close()

    def test_overlapping_destination_rejected(self):

        with tempfile.TemporaryDirectory() as directory:

            source = Path(directory)

            with self.assertRaises(ValueError):

                build_settings(
                    source,
                    source / "Archive",
                    1024,
                    [],
                )

    def test_nonempty_archive_protected(self):

        with tempfile.TemporaryDirectory() as directory:

            root = Path(directory)

            source = root / "Source"
            source.mkdir()

            destination = root / "Archive"
            destination.mkdir()

            existing = destination / "Preserve.txt"

            existing.write_text("Preserve this file")

            with self.assertRaisesRegex(
                RuntimeError, "must be empty"
            ):

                run_archive_workflow(
                    source,
                    destination,
                    database_path=root / "inventory.sqlite3",
                )

            self.assertEqual(
                existing.read_text(),
                "Preserve this file",
            )

    def test_lock_released_after_interruption(self):

        with tempfile.TemporaryDirectory() as directory:

            with self.assertRaises(KeyboardInterrupt):

                with workflow_lock(directory):

                    raise KeyboardInterrupt()

            with workflow_lock(directory):

                pass


if __name__ == "__main__":
    unittest.main()
