"""Integration tests for the persistent media inventory."""

import tempfile
import unittest
from pathlib import Path

from src.scanner import scan_media
from src.database import (
    open_database,
    start_scan,
    record_media,
    record_issue,
    finish_scan,
    get_scan_summary,
)


class InventoryTests(unittest.TestCase):

    def test_persistent_inventory(self):

        with tempfile.TemporaryDirectory() as temp:

            root = Path(temp)
            source = root / "source"
            source.mkdir()

            # Create synthetic media candidates.
            (source / "Photo.jpg").write_bytes(b"0" * 100)
            (source / "OldVideo.3gp").write_bytes(b"0" * 200)
            (source / "LargeVideo.mp4").write_bytes(b"0" * 2048)

            database_path = root / "inventory.db"
            connection = open_database(database_path)

            try:
                scan_id = start_scan(connection, source)

                for media in scan_media(
                    source,
                    max_video_bytes=1024,
                    on_skip=lambda path, reason: record_issue(
                        connection, scan_id, path, "skipped", reason
                    ),
                ):
                    record_media(connection, scan_id, media)

                    # Confirm repeated insertion cannot create
                    # duplicate path records within one scan.
                    record_media(connection, scan_id, media)

                finish_scan(connection, scan_id)

            finally:
                connection.close()

            # Reopen the database to verify data persistence.
            connection = open_database(database_path)

            try:
                summary = get_scan_summary(connection, scan_id)

                media = {
                    row["media_type"]: row
                    for row in summary["media"]
                }

                self.assertEqual(media["image"]["file_count"], 1)
                self.assertEqual(media["image"]["total_bytes"], 100)
                self.assertEqual(media["video"]["file_count"], 1)
                self.assertEqual(media["video"]["total_bytes"], 200)

                self.assertEqual(
                    summary["issues"][0]["issue_count"], 1
                )

                status = connection.execute(
                    "SELECT status FROM scan_runs WHERE id = ?",
                    (scan_id,),
                ).fetchone()["status"]

                self.assertEqual(status, "completed")

            finally:
                connection.close()


if __name__ == "__main__":
    unittest.main()
