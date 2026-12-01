"""Tests for media metadata extraction and organization."""

import os
import subprocess
import tempfile
import unittest

from pathlib import Path
from unittest.mock import patch

from PIL import Image

from src.metadata import (
    choose_capture_date,
    chronological_directory,
    identify_media,
    extract_metadata_batch,
    normalized_path,
)

from src.metadata_inventory import run_metadata_analysis

from src.database import (
    open_database,
    start_scan,
    record_media,
    finish_scan,
)

from src.scanner import scan_media


class MetadataTests(unittest.TestCase):

    def test_original_capture_date_priority(self):

        result = choose_capture_date(
            {
                "DateTimeOriginal": "2008:07:15 14:30:00",
                "CreateDate": "2024:01:01 12:00:00",
            },
            "IMG_20251101.jpg",
        )

        self.assertEqual(result["date"], "2008-07-15")
        self.assertEqual(result["source"], "DateTimeOriginal")

    def test_filename_date(self):

        result = choose_capture_date(
            {},
            "IMG_20120516_143022.jpg",
        )

        self.assertEqual(result["date"], "2012-05-16")
        self.assertEqual(result["confidence"], "low")

    def test_invalid_date(self):

        result = choose_capture_date(
            {"DateTimeOriginal": "0000:00:00 00:00:00"},
            "Photo.jpg",
        )

        self.assertIsNone(result["date"])

    def test_chronological_directory(self):

        result = choose_capture_date(
            {"DateTimeOriginal": "2008:07:15 14:30:00"},
            "Photo.jpg",
        )

        self.assertEqual(
            chronological_directory(result),
            Path("2008") / "07",
        )

    def test_media_identification(self):

        self.assertEqual(
            identify_media({"MIMEType": "image/jpeg"}),
            "image",
        )

        self.assertEqual(
            identify_media({"MIMEType": "video/quicktime"}),
            "video",
        )

        self.assertEqual(
            identify_media({"MIMEType": "text/plain"}),
            "non_media",
        )

    def test_unrecognized_media(self):

        self.assertEqual(
            identify_media({"Error": "Unknown file type"}),
            "review",
        )

        self.assertEqual(
            identify_media({}),
            "review",
        )

    def test_real_batched_metadata_extraction(self):

        with tempfile.TemporaryDirectory() as temp:

            root = Path(temp)

            # Include a Unicode filename and spaces.
            first = root / ("Photo " + chr(233) + ".jpg")
            second = root / "Second Photo.png"

            exif = Image.Exif()
            exif[36867] = "2008:07:15 14:30:00"

            Image.new(
                "RGB", (640, 480), "blue"
            ).save(first, exif=exif)

            Image.new(
                "RGB", (320, 240), "red"
            ).save(second)

            original = first.read_bytes()

            with patch("src.metadata.subprocess.run", wraps=subprocess.run) as launch:
                results = extract_metadata_batch([first, second])
            if os.name == "nt":
                self.assertTrue(
                    launch.call_args.kwargs.get("creationflags", 0)
                    & subprocess.CREATE_NO_WINDOW
                )

            self.assertEqual(len(results), 2)

            metadata = results[normalized_path(first)]

            self.assertEqual(
                metadata["DateTimeOriginal"],
                "2008:07:15 14:30:00",
            )

            self.assertEqual(metadata["ImageWidth"], 640)

            self.assertEqual(first.read_bytes(), original)

    def test_persistent_metadata_reuse(self):

        with tempfile.TemporaryDirectory() as temp:

            root = Path(temp)
            source = root / "source"
            source.mkdir()

            Image.new(
                "RGB", (100, 100), "green"
            ).save(source / "Photo.jpg")

            database_path = root / "inventory.sqlite3"

            connection = open_database(database_path)

            try:

                scan_id = start_scan(connection, source)

                for record in scan_media(source):

                    record_media(
                        connection, scan_id, record
                    )

                finish_scan(connection, scan_id)

                first = run_metadata_analysis(
                    connection,
                    [scan_id],
                )

                self.assertEqual(first["processed"], 1)
                self.assertEqual(first["image"], 1)

            finally:

                connection.close()

            connection = open_database(database_path)

            try:

                with patch(
                    "src.metadata_inventory.extract_metadata_batch",
                    side_effect=AssertionError(
                        "Unexpected repeated extraction"
                    ),
                ):

                    second = run_metadata_analysis(
                        connection,
                        [scan_id],
                    )

                self.assertEqual(second["processed"], 0)
                self.assertEqual(second["reused"], 1)

            finally:

                connection.close()


if __name__ == "__main__":
    unittest.main()
