"""Deterministic, copy-free media archive planning."""

import ntpath
import re

from collections import Counter, defaultdict
from dataclasses import dataclass, field
from datetime import date
from pathlib import PureWindowsPath
from typing import Optional


PLANNER_VERSION = "1"

# Provisional semantic classification settings.
MINIMUM_CATEGORY_SCORE = 0.20
MINIMUM_CATEGORY_MARGIN = 0.01


PHOTO_CATEGORIES = {
    "People and Portraits": "People and Family",
    "Family and Social Events": "People and Family",
    "Animals and Pets": "Animals and Pets",
    "Nature and Landscapes": "Nature and Landscapes",
    "Travel and Vacation": "Travel and Vacation",
    "Home and Property": "Home and Property",
    "Vehicles": "Vehicles",
    "Music and Instruments": "Music and Instruments",
    "Studio and Equipment": "Studio and Equipment",
    "Food and Drink": "Food and Drink",
    "Other": "Other Photographs",
}


GRAPHIC_CATEGORIES = {
    "Screenshots",
    "Graphics and Logos",
    "Artwork",
    "Textures and Assets",
}


RESERVED_NAMES = {
    "CON", "PRN", "AUX", "NUL",
    *[f"COM{i}" for i in range(1, 10)],
    *[f"LPT{i}" for i in range(1, 10)],
}


@dataclass(frozen=True)
class ArchiveCandidate:
    """Verified inventory information for one source file."""

    media_id: int
    path: str
    size_bytes: int

    sha256: Optional[str] = None

    source_state: str = "ready"
    metadata_type: str = "review"
    sensitive_category: Optional[str] = None

    capture_date: Optional[str] = None
    date_confidence: str = "none"

    rankings: tuple = field(default_factory=tuple)
    quality_flags: tuple = field(default_factory=tuple)

    visual_match: bool = False

    # Supplied only by a validated person grouping run.
    person_folder: Optional[str] = None


def safe_component(value, maximum_length=96):
    """Sanitize one Windows directory or filename component."""

    value = re.sub(
        r'[<>:"/\\|?*\x00-\x1f]',
        "_",
        str(value),
    )

    value = value.strip(" .")

    if not value:
        value = "Unnamed"

    if value.split(".")[0].upper() in RESERVED_NAMES:
        value = "_" + value

    value = value[:maximum_length].rstrip(" .")

    return value or "Unnamed"


def safe_filename(path):
    """Preserve the original extension where practical."""

    filename = ntpath.basename(str(path))

    stem, extension = ntpath.splitext(filename)

    extension = (
        "." + safe_component(extension[1:], 16)
        if extension else ""
    )

    stem = safe_component(
        stem,
        96 - len(extension),
    )

    return stem + extension


def date_directories(candidate):
    """Create chronological directories with date provenance."""

    if not candidate.capture_date:
        return ("Unknown Date",)

    try:
        captured = date.fromisoformat(
            candidate.capture_date
        )

    except ValueError:
        return ("Unknown Date",)

    year = f"{captured.year:04d}"
    month = f"{captured.month:02d}"

    if candidate.date_confidence == "low":
        return ("Estimated Date", year, month)

    if candidate.date_confidence not in ("high", "medium"):
        return ("Unknown Date",)

    return (year, month)


def choose_semantic_category(rankings):
    """Select a provisional category or request review."""

    if not rankings:
        return None

    ordered = sorted(
        rankings,
        key=lambda item: item["similarity"],
        reverse=True,
    )

    first = ordered[0]

    if first["similarity"] < MINIMUM_CATEGORY_SCORE:
        return None

    if len(ordered) > 1:

        margin = (
            first["similarity"]
            - ordered[1]["similarity"]
        )

        if margin < MINIMUM_CATEGORY_MARGIN:
            return None

    return first["category"]


def route_candidate(candidate):
    """Return routing priority and destination directories.

    Lower priority numbers represent more restrictive routes.
    """

    chronological = date_directories(candidate)

    if candidate.sensitive_category == "sensitive":

        return 0, (
            "05 - Sensitive Content",
            "Flagged Images",
            *chronological,
        )

    if candidate.sensitive_category == "review":

        return 1, (
            "05 - Sensitive Content",
            "Private Review",
            *chronological,
        )

    if candidate.metadata_type == "video":

        return 3, (
            "02 - Videos",
            *chronological,
        )

    # Missing, failed or uncertain image screening
    # must never be routed into general photographs.
    if (
        candidate.metadata_type != "image"
        or candidate.sensitive_category != "not_flagged"
    ):

        return 2, (
            "05 - Sensitive Content",
            "Unprocessed Media",
            *chronological,
        )

    if candidate.visual_match:

        return 4, (
            "06 - Potential Visual Duplicates",
            *chronological,
        )

    if candidate.person_folder:

        return 5, (
            "01 - Photographs",
            "People and Family",
            safe_component(candidate.person_folder),
            *chronological,
        )

    category = choose_semantic_category(
        candidate.rankings
    )

    if category in PHOTO_CATEGORIES:

        return 6, (
            "01 - Photographs",
            PHOTO_CATEGORIES[category],
            *chronological,
        )

    if category == "Documents and Scans":

        return 6, (
            "03 - Documents and Scans",
            *chronological,
        )

    if category in GRAPHIC_CATEGORIES:

        return 6, (
            "04 - Graphics and Screenshots",
            category,
            *chronological,
        )

    return 5, (
        "07 - Requires Review",
        "Uncertain Category",
        *chronological,
    )


def reserve_destination(
    directories,
    filename,
    digest,
    occupied,
):
    """Allocate a unique case-insensitive archive path."""

    destination = PureWindowsPath(
        *directories, filename
    )

    stem, extension = ntpath.splitext(filename)

    counter = 0

    while str(destination).casefold() in occupied:

        counter += 1

        suffix = f"__{digest[:12]}"

        if counter > 1:
            suffix += f"_{counter}"

        revised = (
            stem[:96 - len(extension) - len(suffix)]
            + suffix
            + extension
        )

        destination = PureWindowsPath(
            *directories, revised
        )

    occupied.add(str(destination).casefold())

    return str(destination)


def build_archive_plan(candidates):
    """Account for every candidate without accessing the files."""

    candidates = sorted(
        candidates,
        key=lambda item: (
            item.path.casefold(),
            item.media_id,
        ),
    )

    ids = [item.media_id for item in candidates]

    if len(ids) != len(set(ids)):
        raise ValueError("Duplicate media inventory ID")

    groups = defaultdict(list)
    entries = []
    occupied = set()

    def entry(candidate, action, destination=None, reason=None):

        return {
            "media_id": candidate.media_id,
            "source": candidate.path,
            "size_bytes": candidate.size_bytes,
            "sha256": candidate.sha256,
            "action": action,
            "destination": destination,
            "reason": reason,
            "quality_flags": list(candidate.quality_flags),
            "date_confidence": candidate.date_confidence,
            "video_content_unreviewed": (
                candidate.metadata_type == "video"
            ),
        }

    for candidate in candidates:

        if candidate.size_bytes < 0:
            raise ValueError("Invalid source size")

        if candidate.source_state == "excluded":

            entries.append(
                entry(
                    candidate,
                    "excluded",
                    reason="Directory exclusion",
                )
            )

        elif candidate.source_state != "ready":

            entries.append(
                entry(
                    candidate,
                    "pending",
                    reason="Source unavailable or outdated",
                )
            )

        elif candidate.metadata_type == "non_media":

            entries.append(
                entry(
                    candidate,
                    "excluded",
                    reason="Confirmed non-media",
                )
            )

        elif not re.fullmatch(
            r"[a-fA-F0-9]{64}",
            candidate.sha256 or "",
        ):

            entries.append(
                entry(
                    candidate,
                    "pending",
                    reason="Verified content hash required",
                )
            )

        else:

            groups[candidate.sha256.lower()].append(
                candidate
            )

    date_priority = {
        "high": 0,
        "medium": 1,
        "low": 2,
        "none": 3,
    }

    for digest, members in sorted(groups.items()):

        if len({item.size_bytes for item in members}) != 1:

            raise ValueError(
                "Inconsistent sizes for identical content hash"
            )

        # Restrictive routing takes precedence.
        # Within the same routing priority, prefer
        # better date information and stable ordering.
        representative = min(
            members,
            key=lambda item: (
                route_candidate(item)[0],
                date_priority.get(
                    item.date_confidence, 3
                ),
                item.path.casefold(),
                item.media_id,
            ),
        )

        _, directories = route_candidate(representative)

        destination = reserve_destination(
            directories,
            safe_filename(representative.path),
            digest,
            occupied,
        )

        for member in members:

            if member.media_id == representative.media_id:

                entries.append(
                    entry(
                        member,
                        "copy",
                        destination=destination,
                    )
                )

            else:

                entries.append(
                    entry(
                        member,
                        "exact_duplicate",
                        destination=destination,
                        reason="Identical SHA-256 content",
                    )
                )

    entries.sort(
        key=lambda item: item["media_id"]
    )

    counts = Counter(
        item["action"] for item in entries
    )

    return {
        "planner_version": PLANNER_VERSION,
        "entries": entries,
        "summary": {
            "total_candidates": len(candidates),
            "copy": counts["copy"],
            "exact_duplicate": counts["exact_duplicate"],
            "excluded": counts["excluded"],
            "pending": counts["pending"],
            "required_bytes": sum(
                item["size_bytes"]
                for item in entries
                if item["action"] == "copy"
            ),
            "duplicate_bytes_avoided": sum(
                item["size_bytes"]
                for item in entries
                if item["action"] == "exact_duplicate"
            ),
        },
    }
