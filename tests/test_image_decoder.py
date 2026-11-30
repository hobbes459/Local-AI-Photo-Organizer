"""Tests for the shared image decoding module."""

import tempfile
import unittest

from pathlib import Path

import numpy as np

from PIL import Image

from src.image_decoder import (
    decode_image,
    ImageDecodeError,
    SUPPORTED_EXTENSIONS,
)


class ImageDecoderTests(unittest.TestCase):

    def test_standard_image(self):

        with tempfile.TemporaryDirectory() as temp:

            path = Path(temp) / "Photo.png"

            Image.new(
                "RGB", (80, 60), "red"
            ).save(path)

            pixels = decode_image(path)

            self.assertEqual(pixels.shape, (60, 80, 3))
            self.assertEqual(pixels.dtype, np.uint8)
            self.assertEqual(
                pixels[0, 0].tolist(),
                [255, 0, 0],
            )

    def test_heic_image(self):

        with tempfile.TemporaryDirectory() as temp:

            path = Path(temp) / "Photo.heic"

            Image.new(
                "RGB", (80, 60), "blue"
            ).save(path, format="HEIF")

            original = path.read_bytes()

            pixels = decode_image(path)

            self.assertEqual(pixels.shape, (60, 80, 3))
            self.assertEqual(path.read_bytes(), original)

    def test_raw_format_support(self):

        for extension in (
            ".nef", ".cr2", ".arw", ".dng"
        ):
            self.assertIn(
                extension, SUPPORTED_EXTENSIONS
            )

    def test_invalid_raw_file(self):

        with tempfile.TemporaryDirectory() as temp:

            path = Path(temp) / "Invalid.nef"
            path.write_bytes(b"Invalid RAW photograph")

            with self.assertRaises(ImageDecodeError):
                decode_image(path)

    def test_unsupported_format(self):

        with self.assertRaises(ImageDecodeError):
            decode_image("Photo.ico")


if __name__ == "__main__":
    unittest.main()
