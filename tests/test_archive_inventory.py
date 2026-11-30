"""Integration tests for inventory-based archive planning."""

import json
import unittest

import test_processing_pipeline as fixtures

from src.processing_pipeline import run_processing_pipeline

from src.archive_inventory import (
    plan_from_inventory,
    write_manifest,
)


class ArchiveInventoryTests(unittest.TestCase):

    def setUp(self):

        self.fixture = fixtures.ProcessingPipelineTests(
            "test_integrated_processing_pipeline"
        )

        self.addCleanup(self.fixture.doCleanups)
        self.fixture.setUp()

        self.connection = self.fixture.connection
        self.scan_id = self.fixture.scan_id
        self.source = self.fixture.source

    def process(self, exclusions=None):

        return run_processing_pipeline(
            self.connection,
            [self.scan_id],
            excluded_directories=exclusions,
        )

    def plan(self, report, exclusions=None):

        return plan_from_inventory(
            self.connection,
            [self.scan_id],
            visual_run_id=report["stages"][
                "visual_duplicates"
            ]["run_id"],
            person_run_id=report["stages"][
                "person_groups"
            ]["run_id"],
            excluded_directories=exclusions,
        )

    def test_complete_archive_plan(self):

        report = self.process()
        plan = self.plan(report)

        summary = plan["summary"]

        self.assertEqual(
            summary["total_candidates"], 4
        )

        self.assertEqual(summary["copy"], 2)
        self.assertEqual(summary["exact_duplicate"], 1)
        self.assertEqual(summary["excluded"], 1)
        self.assertEqual(summary["pending"], 0)

        entries = {
            item["source"].split("\\")[-1]: item
            for item in plan["entries"]
        }

        # The incorrectly named image must not be
        # routed into the general video collection.
        misnamed = entries["Misnamed.mp4"]

        self.assertTrue(
            misnamed["destination"].startswith(
                "05 - Sensitive Content"
            )
        )

        self.assertEqual(
            entries["Source.ts"]["action"],
            "excluded",
        )

        self.assertEqual(
            entries["Original.png"]["destination"],
            entries["Backup.png"]["destination"],
        )

        # No original file has been modified.
        contents = {
            path.name: path.read_bytes()
            for path in self.source.iterdir()
        }

        self.assertEqual(
            contents,
            self.fixture.original_contents,
        )

    def test_stale_source_is_pending(self):

        report = self.process()

        (self.source / "Original.png").write_bytes(
            b"Changed after analysis"
        )

        plan = self.plan(report)

        self.assertEqual(
            plan["summary"]["pending"], 1
        )

        self.assertEqual(
            plan["summary"]["exact_duplicate"], 0
        )

        self.assertEqual(
            plan["summary"]["copy"], 2
        )

    def test_consistent_exclusions_required(self):

        exclusions = [self.source]

        report = self.process(exclusions)

        plan = self.plan(
            report, exclusions
        )

        self.assertEqual(
            plan["summary"]["excluded"], 4
        )

        self.assertEqual(
            plan["summary"]["required_bytes"], 0
        )

        with self.assertRaises(ValueError):

            self.plan(report)

    def test_manifest_persistence(self):

        report = self.process()
        plan = self.plan(report)

        destination = (
            self.fixture.root / "manifest.json"
        )

        write_manifest(plan, destination)

        saved = json.loads(
            destination.read_text(encoding="utf-8")
        )

        self.assertEqual(saved, plan)

        # Existing manifests cannot be overwritten.
        with self.assertRaises(FileExistsError):

            write_manifest(plan, destination)


if __name__ == "__main__":
    unittest.main()
