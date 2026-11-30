"""Integration tests for the complete analysis pipeline."""

import shutil
import tempfile
import unittest

from pathlib import Path

from PIL import Image

from src.database import (
    open_database,
    start_scan,
    record_media,
    finish_scan,
)

from src.scanner import scan_media

from src.processing_pipeline import (
    run_processing_pipeline,
)


class ProcessingPipelineTests(unittest.TestCase):

    def setUp(self):

        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)

        self.root = Path(self.temp.name)

        self.source = self.root / "source"
        self.source.mkdir()

        original = self.source / "Original.png"

        Image.new(
            "RGB", (640, 480), "blue"
        ).save(original)

        shutil.copy2(
            original,
            self.source / "Backup.png",
        )

        # A source-code file with a video-like extension.
        (self.source / "Source.ts").write_text(
            "export const example = 123;\n",
            encoding="utf-8",
        )

        # An actual PNG with an incorrect video extension.
        Image.new(
            "RGB", (640, 480), "green"
        ).save(
            self.source / "Misnamed.mp4",
            format="PNG",
        )

        self.original_contents = {
            path.name: path.read_bytes()
            for path in self.source.iterdir()
        }

        self.connection = open_database(
            self.root / "inventory.sqlite3"
        )

        self.addCleanup(self.connection.close)

        self.scan_id = start_scan(
            self.connection, self.source
        )

        for record in scan_media(self.source):

            record_media(
                self.connection,
                self.scan_id,
                record,
            )

        finish_scan(
            self.connection, self.scan_id
        )

    def test_integrated_processing_pipeline(self):

        report = run_processing_pipeline(
            self.connection,
            [self.scan_id],
        )

        stages = report["stages"]

        self.assertEqual(len(stages), 7)

        # Actual content identification overrides
        # the initial file extension classification.
        metadata = stages["metadata"]

        self.assertEqual(metadata["processed"], 4)
        self.assertEqual(metadata["image"], 3)
        self.assertEqual(metadata["non_media"], 1)

        # The incorrectly named image remains unprocessed
        # rather than entering general visual analysis.
        sensitive = stages["sensitive"]

        self.assertEqual(sensitive["processed"], 3)
        self.assertEqual(sensitive["not_flagged"], 2)
        self.assertEqual(sensitive["unprocessed"], 1)
        self.assertEqual(sensitive["inference_calls"], 1)

        semantic = stages["semantic"]

        self.assertEqual(semantic["ranked"], 2)
        self.assertEqual(semantic["new_embeddings"], 1)
        self.assertEqual(semantic["reused_rankings"], 1)

        faces = stages["faces"]

        self.assertEqual(faces["images_without_faces"], 2)
        self.assertEqual(faces["new_analyses"], 1)
        self.assertEqual(faces["reused"], 1)

        quality = stages["quality"]

        self.assertEqual(quality["assessed"], 2)
        self.assertEqual(quality["new_measurements"], 1)
        self.assertEqual(quality["reused"], 1)

        self.assertEqual(
            stages["person_groups"]["faces"], 0
        )

        # Uniform images should be retained even when
        # unsuitable for perceptual fingerprinting.
        self.assertEqual(
            stages["visual_duplicates"]["review"], 2
        )

        # Verify all original contents remain unchanged.
        final_contents = {
            path.name: path.read_bytes()
            for path in self.source.iterdir()
        }

        self.assertEqual(
            final_contents,
            self.original_contents,
        )

    def test_pipeline_directory_exclusion(self):

        report = run_processing_pipeline(
            self.connection,
            [self.scan_id],
            excluded_directories=[self.source],
        )

        stages = report["stages"]

        self.assertEqual(
            stages["metadata"]["processed"], 0
        )

        self.assertEqual(
            stages["sensitive"]["processed"], 0
        )

        self.assertEqual(
            stages["semantic"]["new_embeddings"], 0
        )

    def test_invalid_scan_rejected(self):

        with self.assertRaises(ValueError):

            run_processing_pipeline(
                self.connection,
                [999999],
            )


if __name__ == "__main__":
    unittest.main()
