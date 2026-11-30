"""Automated tests for media discovery."""

import os
import subprocess
import tempfile
import unittest
from pathlib import Path

from src.scanner import scan_media
from src.file_types import get_media_type


class MediaScannerTests(unittest.TestCase):

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)

    def tearDown(self):
        self.temp.cleanup()

    def create_file(self, name, size=10):
        path = self.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"0" * size)
        return path

    def test_image_discovery(self):
        self.create_file("Photo.JPG")
        self.create_file("LegacyPhoto.wbmp")
        self.create_file("NotMedia.txt")

        results = list(scan_media(self.root))

        self.assertEqual(len(results), 2)
        self.assertTrue(
            all(item["media_type"] == "image" for item in results)
        )

    def test_legacy_video_formats(self):
        formats = [
            "3gp", "3g2", "3gpp", "3gpp2",
            "avi", "wmv", "asf", "mpg", "rm"
        ]

        for extension in formats:
            self.create_file(f"OldVideo.{extension}")

        results = list(scan_media(self.root))

        self.assertEqual(len(results), len(formats))
        self.assertTrue(
            all(item["media_type"] == "video" for item in results)
        )

    def test_video_size_limit(self):
        self.create_file("SmallVideo.3gp", 100)
        self.create_file("LargeVideo.mp4", 2048)
        self.create_file("LargePhoto.jpg", 2048)
        self.create_file("BoundaryVideo.mov", 1024)

        skipped = []

        results = list(scan_media(
            self.root,
            max_video_bytes=1024,
            on_skip=lambda path, reason:
                skipped.append((path, reason))
        ))

        names = {item["filename"] for item in results}

        self.assertIn("SmallVideo.3gp", names)
        self.assertIn("LargePhoto.jpg", names)
        self.assertIn("BoundaryVideo.mov", names)
        self.assertNotIn("LargeVideo.mp4", names)
        self.assertEqual(len(skipped), 1)

    def test_directory_exclusion(self):
        self.create_file("Family/Photo.jpg")
        self.create_file("Production/Video.mp4")

        results = list(scan_media(
            self.root,
            excluded_directories=[self.root / "Production"]
        ))

        self.assertEqual(len(results), 1)
        self.assertEqual(results[0]["filename"], "Photo.jpg")

    @unittest.skipUnless(os.name == "nt", "Windows attributes")
    def test_hidden_and_system_files(self):

        hidden_directory = self.root / "HiddenFolder"
        hidden_directory.mkdir()

        hidden_photo = self.create_file(
            "HiddenFolder/HiddenPhoto.jpg"
        )

        self.create_file("HiddenFolder/NormalPhoto.jpg")
        system_video = self.create_file("SystemVideo.3gp")

        subprocess.run(
            ["attrib", "+h", str(hidden_directory)],
            check=True
        )

        subprocess.run(
            ["attrib", "+h", str(hidden_photo)],
            check=True
        )

        subprocess.run(
            ["attrib", "+h", "+s", str(system_video)],
            check=True
        )

        try:
            results = {
                item["filename"]: item
                for item in scan_media(self.root)
            }

            self.assertEqual(len(results), 3)
            self.assertTrue(results["HiddenPhoto.jpg"]["hidden"])
            self.assertTrue(results["SystemVideo.3gp"]["system"])
            self.assertIn("NormalPhoto.jpg", results)

        finally:
            subprocess.run(
                ["attrib", "-h", "-s", str(system_video)],
                check=True
            )
            subprocess.run(
                ["attrib", "-h", str(hidden_photo)],
                check=True
            )
            subprocess.run(
                ["attrib", "-h", str(hidden_directory)],
                check=True
            )

    def test_unlimited_video_size(self):
        self.create_file("LargeVideo.mp4", 4096)

        results = list(scan_media(
            self.root,
            max_video_bytes=None
        ))

        self.assertEqual(len(results), 1)

    def test_case_insensitive_extensions(self):
        self.assertEqual(get_media_type("PHOTO.JPG"), "image")
        self.assertEqual(get_media_type("VIDEO.3GP"), "video")
        self.assertIsNone(get_media_type("Document.pdf"))


if __name__ == "__main__":
    unittest.main()
