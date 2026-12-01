"""Integration tests for incremental archive execution."""

import tempfile
import unittest

from pathlib import Path, PureWindowsPath

from PIL import Image

from main import run_scan

from src.database import open_database
from src.processing_pipeline import run_processing_pipeline
from src.archive_inventory import plan_from_inventory
from src.archive_planner import ArchiveCandidate, build_archive_plan

from src.incremental_archive import build_incremental_plan

from src.migration_execution import (
    prepare_migration,
    execute_migration,
)

from src.archive_audit import audit_archive
from src.destination_preflight import PreflightError


class IncrementalExecutionTests(unittest.TestCase):

    def setUp(self):

        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)

        self.root = Path(self.temp.name)

        self.source = self.root / "Source"
        self.source.mkdir()

        self.destination = self.root / "Archive"
        self.destination.mkdir()

        self.database = self.root / "inventory.sqlite3"

        Image.new(
            "RGB", (640, 480), "blue"
        ).save(self.source / "Original.png")

        Image.new(
            "RGB", (640, 480), "green"
        ).save(self.source / "New.png")

        self.previous = (
            self.destination / "Reorganized.png"
        )

        self.previous.write_bytes(
            (self.source / "Original.png").read_bytes()
        )

        self.unrelated = (
            self.destination / "Existing.txt"
        )

        self.unrelated.write_bytes(
            b"Preserve existing contents"
        )

        self.scan_id = run_scan(
            self.database,
            self.source,
            None,
            [],
        )

        self.connection = open_database(self.database)
        self.addCleanup(self.connection.close)

        report = run_processing_pipeline(
            self.connection,
            [self.scan_id],
        )

        plan = plan_from_inventory(
            self.connection,
            [self.scan_id],
            visual_run_id=report["stages"][
                "visual_duplicates"
            ]["run_id"],
            person_run_id=report["stages"][
                "person_groups"
            ]["run_id"],
        )

        self.plan = build_incremental_plan(
            plan,
            self.destination,
        )

        self.originals = {
            path.name: path.read_bytes()
            for path in self.source.iterdir()
        }

    def prepare(self):

        return prepare_migration(
            self.connection,
            self.plan,
            self.destination,
            [self.source],
        )

    def test_incremental_archive_execution(self):

        summary = self.plan["summary"]

        self.assertEqual(summary["already_archived"], 1)
        self.assertEqual(summary["new_copies"], 1)

        session = self.prepare()

        result = execute_migration(
            self.connection,
            session,
        )

        self.assertEqual(result["new_copies"], 1)
        self.assertEqual(result["reused_copies"], 1)
        self.assertEqual(result["verified_copies"], 2)

        audit = audit_archive(
            self.connection,
            session,
        )

        self.assertEqual(audit["audit_status"], "passed")

        self.assertEqual(
            audit["summary"]["verified_baseline_files"],
            2,
        )

        self.assertEqual(
            len([
                path for path in self.destination.rglob("*")
                if path.is_file()
            ]),
            3,
        )

        self.assertEqual(
            self.unrelated.read_bytes(),
            b"Preserve existing contents",
        )

        self.assertEqual(
            self.previous.read_bytes(),
            self.originals["Original.png"],
        )

        self.assertEqual(
            {
                path.name: path.read_bytes()
                for path in self.source.iterdir()
            },
            self.originals,
        )

    def test_confident_placements_are_independent_and_reused_by_folder(self):
        original = next(
            item for item in self.plan["entries"]
            if Path(item["source"]).name == "Original.png"
        )
        plan = build_archive_plan([ArchiveCandidate(
            media_id=original["media_id"], path=original["source"],
            size_bytes=original["size_bytes"], sha256=original["sha256"],
            metadata_type="image", sensitive_category="not_flagged",
            visual_match=True, person_folders=("Person 1",),
            rankings=({"category": "Animals and Pets", "similarity": 0.30},),
        )])
        for entry in plan["entries"]:
            entry["source_signature"] = original["source_signature"]

        pet = self.destination / "01 - Photographs" / "Animals and Pets" / "Existing.png"
        pet.parent.mkdir(parents=True)
        pet.write_bytes(self.originals["Original.png"])
        incremental = build_incremental_plan(plan, self.destination)
        self.assertEqual(incremental["summary"]["already_archived"], 1)
        self.assertEqual(incremental["summary"]["new_copies"], 2)
        session = prepare_migration(self.connection, incremental, self.destination, [self.source])
        execute_migration(self.connection, session)
        self.assertEqual(audit_archive(self.connection, session)["audit_status"], "passed")
        targets = [self.destination.joinpath(*PureWindowsPath(entry["destination"]).parts)
                   for entry in incremental["entries"]]
        self.assertEqual(len({path.stat().st_ino for path in targets}), 3)
        second = build_incremental_plan(plan, self.destination)
        self.assertEqual(second["summary"]["new_copies"], 0)
        pet.write_bytes(b"Independently edited")
        self.assertTrue(all(
            path.read_bytes() == self.originals["Original.png"]
            for path in targets if path != pet
        ))

    def test_changed_existing_archive_rejected(self):

        self.unrelated.write_bytes(
            b"Changed after archive planning"
        )

        with self.assertRaises(PreflightError):

            self.prepare()

    def test_existing_archive_corruption_detected(self):

        session = self.prepare()

        execute_migration(
            self.connection,
            session,
        )

        self.unrelated.write_bytes(
            b"Damaged existing content"
        )

        audit = audit_archive(
            self.connection,
            session,
        )

        self.assertEqual(
            audit["audit_status"],
            "failed",
        )

        self.assertEqual(
            audit["summary"]["baseline_failures"],
            1,
        )


if __name__ == "__main__":
    unittest.main()
