"""Write the root date index for organized media files."""

import csv
import tempfile
from pathlib import Path, PureWindowsPath

from src.destination_preflight import reject_reparse_points, validate_relative_destination


DATE_INDEX_NAME = "Photo Dates.csv"
FIELDS = ("archive_path", "capture_date", "date_source", "date_confidence")
DATE_PRIORITY = {"high": 0, "medium": 1, "low": 2, "none": 3, "": 3}


def is_archive_dates(path):
    if path.name.casefold() != DATE_INDEX_NAME.casefold():
        return False
    try:
        with path.open(encoding="utf-8-sig", newline="") as stream:
            return tuple(next(csv.reader(stream), ())) == FIELDS
    except (UnicodeError, csv.Error):
        return False


def write_archive_dates(destination, entries):
    """Publish one date row per archived file, preserving earlier passes."""
    destination = Path(destination)
    target = destination / DATE_INDEX_NAME
    reject_reparse_points(target)
    rows = {}
    if target.exists():
        if not is_archive_dates(target):
            raise ValueError(f"Existing file is not an organizer date index: {target}")
        with target.open(encoding="utf-8-sig", newline="") as stream:
            for row in csv.DictReader(stream):
                relative = validate_relative_destination(row["archive_path"])
                if destination.joinpath(*relative.parts).is_file():
                    rows[row["archive_path"].casefold()] = row

    for entry in entries:
        if entry["action"] != "copy":
            continue
        path = str(PureWindowsPath(entry["destination"]))
        key = path.casefold()
        old = rows.get(key)
        confidence = entry.get("date_confidence") or "none"
        if old and old["capture_date"] and (
            not entry.get("capture_date")
            or DATE_PRIORITY.get(old["date_confidence"], 3)
            < DATE_PRIORITY.get(confidence, 3)
        ):
            continue
        rows[key] = {
            "archive_path": path,
            "capture_date": entry.get("capture_date"),
            "date_source": entry.get("date_source"),
            "date_confidence": confidence,
        }

    # Write outside the audited tree, on the same volume for atomic replacement.
    destination.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(
        dir=destination.parent, prefix=".photo-dates-", suffix=".tmp",
        mode="w", encoding="utf-8-sig", newline="", delete=False,
    ) as stream:
        staged = Path(stream.name)
        try:
            writer = csv.DictWriter(stream, fieldnames=FIELDS)
            writer.writeheader()
            writer.writerows(rows[key] for key in sorted(rows))
            stream.close()
            staged.replace(target)
        finally:
            staged.unlink(missing_ok=True)
