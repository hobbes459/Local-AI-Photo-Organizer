"""Tests for combined multi-source archival."""

import tempfile
import unittest

from pathlib import Path
from unittest.mock import patch

from PIL import Image

from src.archive_workflow import (
    run_archive_workflow,
    build_settings,
)

from main import run_scan


class MultipleSourceTests(unittest.TestCase):

    def test_multiple_sources_and_discovery_recovery(self):

        with tempfile.TemporaryDirectory() as directory:

            root = Path(directory)

            first = root / "SourceA"
            second = root / "SourceB"

            first.mkdir()
            second.mkdir()

            destination = root / "Archive"
            database = root / "inventory.sqlite3"

            original = first / "Original.png"

            Image.new(
                "RGB", (640, 480), "blue"
            ).save(original)

            (second / "Backup.png").write_bytes(
                original.read_bytes()
            )

            Image.new(
                "RGB", (640, 480), "green"
            ).save(second / "Unique.png")

            originals = {
                path: path.read_bytes()
                for source in (first, second)
                for path in source.iterdir()
            }

            def execute():

                return run_archive_workflow(
                    [first, second],
                    destination,
                    database_path=database,
                )

            calls = []

            def interrupt_second_scan(*args, **kwargs):

                calls.append(Path(args[1]))

                if len(calls) == 2:
                    raise KeyboardInterrupt()

                return run_scan(*args, **kwargs)

            # Complete the first source, then interrupt
            # before scanning the second source.
            with patch(
                "src.archive_workflow.run_scan",
                side_effect=interrupt_second_scan,
            ):

                with self.assertRaises(KeyboardInterrupt):
                    execute()

            self.assertFalse(destination.exists())

            # Resume without repeating the completed scan.
            with patch(
                "src.archive_workflow.run_scan",
                wraps=run_scan,
            ) as scanner:

                result = execute()

            scanner.assert_called_once()

            self.assertEqual(
                Path(scanner.call_args.args[1]),
                second,
            )

            self.assertEqual(result["status"], "passed")

            self.assertEqual(
                len(result["scan_ids"]), 2
            )

            summary = result["archive_summary"]

            self.assertEqual(
                summary["total_candidates"], 3
            )

            self.assertEqual(summary["copy"], 2)

            self.assertEqual(
                summary["exact_duplicate"], 1
            )

            self.assertEqual(
                len([
                    path
                    for path in destination.rglob("*")
                    if path.is_file() and path.name != "Photo Dates.csv"
                ]),
                2,
            )

            for path, original_contents in originals.items():

                self.assertEqual(
                    path.read_bytes(),
                    original_contents,
                )

    def test_nested_sources_rejected(self):

        with tempfile.TemporaryDirectory() as directory:

            root = Path(directory)
            source = root / "Source"
            nested = source / "Nested"

            nested.mkdir(parents=True)

            with self.assertRaisesRegex(
                ValueError, "overlap"
            ):

                build_settings(
                    [source, nested],
                    root / "Archive",
                    1024,
                    [],
                )


if __name__ == "__main__":
    unittest.main()
