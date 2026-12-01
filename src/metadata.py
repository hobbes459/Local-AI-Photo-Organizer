"""Read-only metadata extraction and media identification."""

import json
import os
import re
import subprocess

from datetime import datetime, timezone
from pathlib import Path


PROJECT_DIRECTORY = Path(__file__).resolve().parents[1]

METADATA_VERSION = "1"
DEFAULT_BATCH_SIZE = 32

METADATA_TAGS = (
    "FileType",
    "FileTypeExtension",
    "MIMEType",
    "DateTimeOriginal",
    "CreateDate",
    "CreationDate",
    "Make",
    "Model",
    "Software",
    "ImageWidth",
    "ImageHeight",
    "Orientation",
    "GPSLatitude",
    "GPSLongitude",
    "ExposureTime",
    "FNumber",
    "ISO",
    "FocalLength",
    "Duration",
    "VideoFrameRate",
    "VideoCodec",
    "Warning",
    "Error",
)


def find_exiftool():
    """Locate our standalone ExifTool installation."""

    directory = PROJECT_DIRECTORY / "tools" / "exiftool"

    executable = next(
        directory.rglob("exiftool.exe"),
        None,
    )

    if executable is None:
        raise FileNotFoundError("ExifTool is not installed")

    return executable.resolve()


def normalized_path(path):
    """Normalize paths for matching ExifTool results."""

    return os.path.normcase(
        os.path.abspath(path)
    )


def extract_metadata_batch(paths, executable=None):
    """Extract metadata from multiple files in one process."""

    paths = [
        Path(os.path.abspath(path))
        for path in paths
    ]

    if not paths:
        return {}

    if executable is None:
        executable = find_exiftool()

    arguments = [
        "-json",
        "-n",
        *[f"-{tag}" for tag in METADATA_TAGS],
        *[path.as_posix() for path in paths],
    ]

    # ExifTool accepts one UTF-8 argument per line.
    # This avoids Windows command-line filename encoding
    # and command-length limitations.
    process = subprocess.run(
        [
            str(executable),
            "-charset",
            "filename=UTF8",
            "-@",
            "-",
        ],
        input=("\n".join(arguments) + "\n").encode("utf-8"),
        capture_output=True,
        # Keep console helpers invisible when launched from the desktop GUI.
        creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0,
        timeout=120,
    )

    # Individual files can fail while other files in the
    # batch still return usable metadata.
    if not process.stdout:
        raise RuntimeError("ExifTool returned no metadata")

    records = json.loads(
        process.stdout.decode("utf-8-sig")
    )

    results = {}

    for record in records:

        source = record.pop("SourceFile", None)

        if source:
            results[normalized_path(source)] = record

    return results


def valid_date(year, month, day):
    """Validate a potentially useful photographic date."""

    try:

        date = datetime(
            int(year),
            int(month),
            int(day),
        ).date()

    except (ValueError, TypeError):

        return None

    if not 1900 <= date.year <= datetime.now().year + 1:
        return None

    return date.isoformat()


def parse_embedded_date(value):
    """Extract a calendar date from embedded metadata."""

    if not value:
        return None

    match = re.match(
        r"^(\d{4})[:-](\d{2})[:-](\d{2})",
        str(value),
    )

    if match is None:
        return None

    return valid_date(*match.groups())


def parse_filename_date(filename):
    """Recognize common date-bearing camera filenames."""

    match = re.search(
        r"(?<!\d)(\d{4})[-_]?(\d{2})[-_]?(\d{2})(?!\d)",
        Path(filename).stem,
    )

    if match is None:
        return None

    return valid_date(*match.groups())


def choose_capture_date(metadata, filename, modified_timestamp=None):
    """Select a date and retain its source and confidence."""

    embedded_sources = (
        ("DateTimeOriginal", "high"),
        ("CreationDate", "medium"),
        ("CreateDate", "medium"),
    )

    for tag, confidence in embedded_sources:

        date = parse_embedded_date(
            metadata.get(tag)
        )

        if date:

            return {
                "date": date,
                "source": tag,
                "confidence": confidence,
            }

    date = parse_filename_date(filename)

    if date:

        return {
            "date": date,
            "source": "filename",
            "confidence": "low",
        }

    if modified_timestamp is not None:

        try:

            date = datetime.fromtimestamp(
                modified_timestamp,
                tz=timezone.utc,
            ).date()

            if 1900 <= date.year <= datetime.now().year + 1:

                return {
                    "date": date.isoformat(),
                    "source": "filesystem_modified_utc",
                    "confidence": "low",
                }

        except (ValueError, OverflowError, OSError):

            pass

    return {
        "date": None,
        "source": "unknown",
        "confidence": "none",
    }


def identify_media(metadata):
    """Determine media type from detected file contents."""

    if metadata.get("Error"):

        return "review"

    mime = str(
        metadata.get("MIMEType", "")
    ).lower()

    if mime.startswith("image/"):

        return "image"

    if mime.startswith("video/"):

        return "video"

    # Clearly identified text or source-code files are
    # not photographic or video media.
    if mime.startswith("text/") or mime in (
        "application/javascript",
        "application/typescript",
        "application/json",
    ):

        return "non_media"

    # Unknown or ambiguous formats must not be discarded.
    return "review"


def chronological_directory(date_result):
    """Return a proposed year/month archive directory."""

    date = date_result["date"]

    if not date:
        return Path("Unknown Date")

    year, month, day = date.split("-")

    return Path(year) / month
