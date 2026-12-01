"""Regression tests for successive archive workflow passes."""

import sqlite3
import tempfile
import unittest

from pathlib import Path
from unittest.mock import patch

from PIL import Image

from src.database_upgrade import allow_multiple_destinations

from src.archive_workflow import (
    run_archive_workflow,
    WORKFLOW_SCHEMA,
)

from src.migration_execution import MIGRATION_SCHEMA

from src.archive_planner import (
    ArchiveCandidate,
    build_archive_plan,
)

from src.incremental_archive import build_incremental_plan


class SuccessiveArchiveTests(unittest.TestCase):

    def setUp(self):

        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)

        self.root = Path(self.temp.name)

        self.source = self.root / "Source"
        self.source.mkdir()

        self.destination = self.root / "Archive"

        self.database = self.root / "inventory.sqlite3"

        self.original = self.source / "Original.png"

        Image.new(
            "RGB", (640, 480), "blue"
        ).save(self.original)

    def execute(self, maximum=50, **options):

        return run_archive_workflow(
            self.source,
            self.destination,
            database_path=self.database,
            max_video_mib=maximum,
            **options,
        )

    def test_legacy_database_upgrade(self):

        connection = sqlite3.connect(":memory:")
        self.addCleanup(connection.close)

        # Reconstruct the legacy unique-destination tables.
        for schema in (MIGRATION_SCHEMA, WORKFLOW_SCHEMA):

            legacy = schema.replace(
                "destination TEXT NOT NULL COLLATE NOCASE,",
                "destination TEXT NOT NULL COLLATE NOCASE UNIQUE,",
            )

            connection.executescript(legacy)

        connection.execute(
            """
            INSERT INTO migration_sessions (
                id, execution_version, destination,
                plan_json, binding_json
            )
            VALUES (7, '1', 'Example', '{}', '{}')
            """
        )

        connection.execute(
            """
            INSERT INTO archive_workflow_jobs (
                id, destination, settings_json
            )
            VALUES (9, 'Example', '{}')
            """
        )

        connection.commit()

        for table in (
            "migration_sessions",
            "archive_workflow_jobs",
        ):

            allow_multiple_destinations(
                connection, table
            )

        connection.execute(
            """
            INSERT INTO migration_sessions (
                execution_version, destination,
                plan_json, binding_json
            )
            VALUES ('1', 'Example', '{}', '{}')
            """
        )

        connection.execute(
            """
            INSERT INTO archive_workflow_jobs (
                destination, settings_json
            )
            VALUES ('Example', '{}')
            """
        )

        connection.commit()

        self.assertEqual(
            connection.execute(
                "SELECT id FROM migration_sessions ORDER BY id"
            ).fetchall(),
            [(7,), (8,)],
        )

        self.assertEqual(
            connection.execute(
                "SELECT id FROM archive_workflow_jobs ORDER BY id"
            ).fetchall(),
            [(9,), (10,)],
        )

    def test_successive_passes_preserve_reorganized_files(self):

        first = self.execute(50)

        self.assertEqual(first["status"], "passed")

        self.assertEqual(
            first["archive_summary"]["copy"], 1
        )

        archived = next(
            path
            for path in self.destination.rglob("*")
            if path.is_file() and path.name != "Photo Dates.csv"
        )

        reorganized = (
            self.destination / "MyReorganizedPhoto.png"
        )

        archived.rename(reorganized)

        second_source = self.source / "New.png"

        Image.new(
            "RGB", (640, 480), "green"
        ).save(second_source)

        # Different video size limit starts a new pass.
        second = self.execute(250)

        self.assertEqual(second["status"], "passed")

        self.assertNotEqual(
            first["job_id"], second["job_id"]
        )

        self.assertNotEqual(
            first["session_id"], second["session_id"]
        )

        summary = second["archive_summary"]

        self.assertEqual(summary["already_archived"], 1)
        self.assertEqual(summary["new_copies"], 1)

        self.assertEqual(
            reorganized.read_bytes(),
            self.original.read_bytes(),
        )

        self.assertEqual(
            len([
                path
                for path in self.destination.rglob("*")
                if path.is_file() and path.name != "Photo Dates.csv"
            ]),
            2,
        )

        # A deliberate new pass using identical settings
        # must not produce redundant physical copies.
        third = self.execute(250, new_pass=True)

        self.assertEqual(third["status"], "passed")

        self.assertEqual(
            third["archive_summary"]["new_copies"], 0
        )

        self.assertEqual(
            third["archive_summary"]["already_archived"], 2
        )

    def test_supersede_discovery_only_job(self):

        with patch(
            "src.archive_workflow.run_scan",
            side_effect=KeyboardInterrupt,
        ):

            with self.assertRaises(KeyboardInterrupt):

                self.execute(50)

        result = self.execute(250)

        self.assertEqual(result["status"], "passed")

        connection = sqlite3.connect(self.database)

        try:

            jobs = connection.execute(
                """
                SELECT stage
                FROM archive_workflow_jobs
                ORDER BY id
                """
            ).fetchall()

            self.assertEqual(
                jobs,
                [("superseded",), ("passed",)],
            )

        finally:
            connection.close()

    def test_historical_destination_reserved(self):

        candidate = ArchiveCandidate(
            media_id=1,
            path=str(self.original),
            size_bytes=self.original.stat().st_size,
            sha256="a" * 64,
            metadata_type="image",
            sensitive_category="not_flagged",
        )

        plan = build_archive_plan([candidate])

        historical = plan["entries"][0]["destination"]

        revised = build_incremental_plan(
            plan,
            self.destination,
            reserved_paths=[historical],
        )

        self.assertNotEqual(
            revised["entries"][0]["destination"],
            historical,
        )

        self.assertEqual(
            revised["summary"]["new_copies"], 1
        )

    def test_failed_audit_can_be_retried(self):

        from src.archive_audit import audit_archive

        def simulated_failed_audit(*args, **kwargs):

            report = audit_archive(*args, **kwargs)

            report["audit_status"] = "failed"
            report["archive_integrity_verified"] = False

            return report

        with patch(
            "src.archive_workflow.audit_archive",
            side_effect=simulated_failed_audit,
        ):

            first = self.execute()

        self.assertEqual(first["status"], "failed")

        # Retry verification without rerunning discovery
        # or recopying the already transferred files.
        with patch(
            "src.archive_workflow.run_scan",
            side_effect=AssertionError("Repeated discovery"),
        ), patch(
            "src.archive_workflow.execute_migration",
            side_effect=AssertionError("Repeated copying"),
        ):

            second = self.execute()

        self.assertEqual(second["status"], "passed")

        self.assertEqual(
            first["job_id"], second["job_id"]
        )


if __name__ == "__main__":
    unittest.main()
