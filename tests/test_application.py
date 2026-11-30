"""Integration tests for the application controller."""

import io
import tempfile
import unittest

from contextlib import redirect_stdout
from pathlib import Path

from main import run_scan
from src.database import open_database


class ApplicationTests(unittest.TestCase):

    def test_complete_scan(self):

        with tempfile.TemporaryDirectory() as temp:

            root = Path(temp)
            source = root / "source"
            source.mkdir()

            hidden = source / ".hidden_folder"
            hidden.mkdir()

            (hidden / "Photo.jpg").write_bytes(b"0" * 100)
            (source / "OldVideo.3gp").write_bytes(b"0" * 200)
            (source / "LargeVideo.mp4").write_bytes(b"0" * 2048)

            database_path = root / "inventory.sqlite3"

            with redirect_stdout(io.StringIO()):
                scan_id = run_scan(
                    database_path,
                    source,
                    max_video_bytes=1024,
                    exclusions=[],
                )

            connection = open_database(database_path)

            try:
                media_count = connection.execute(
                    "SELECT COUNT(*) FROM media_files "
                    "WHERE scan_id = ?",
                    (scan_id,),
                ).fetchone()[0]

                self.assertEqual(media_count, 2)

                directory = connection.execute(
                    """
                    SELECT path, dot_named
                    FROM discovered_directories
                    WHERE scan_id = ?
                    """,
                    (scan_id,),
                ).fetchone()

                self.assertIsNotNone(directory)
                self.assertEqual(directory["path"], str(hidden))
                self.assertEqual(directory["dot_named"], 1)

                skipped_count = connection.execute(
                    """
                    SELECT COUNT(*) FROM scan_issues
                    WHERE scan_id = ?
                    AND issue_type = 'skipped'
                    """,
                    (scan_id,),
                ).fetchone()[0]

                self.assertEqual(skipped_count, 1)

                status = connection.execute(
                    "SELECT status FROM scan_runs WHERE id = ?",
                    (scan_id,),
                ).fetchone()[0]

                self.assertEqual(status, "completed")

                # Confirm source files still exist unchanged.
                self.assertEqual(
                    (hidden / "Photo.jpg").read_bytes(),
                    b"0" * 100,
                )

            finally:
                connection.close()


if __name__ == "__main__":
    unittest.main()
