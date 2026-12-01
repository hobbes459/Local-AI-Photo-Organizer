"""Deterministic, copy-free media archive planning."""

import ntpath
import re

from collections import Counter, defaultdict
from dataclasses import dataclass, field
from pathlib import PureWindowsPath
from typing import Optional


PLANNER_VERSION = "3"

# Provisional semantic classification settings.
MINIMUM_CATEGORY_SCORE = 0.20
MINIMUM_CATEGORY_MARGIN = 0.01
MINIMUM_ADDITIONAL_CATEGORY_SCORE = 0.26
MAXIMUM_ADDITIONAL_CATEGORY_GAP = 0.05
PHOTO_DIRECTORY = "01 - Photographs"


PHOTO_CATEGORIES = {
    "People and Portraits": "People and Family",
    "Family and Social Events": "People and Family",
    "Animals and Pets": "Animals and Pets",
    "Nature and Landscapes": "Nature and Landscapes",
    "Travel and Vacation": "Travel and Vacation",
    "Home and Property": "Home and Property",
    "Vehicles": "Vehicles",
    "Hobbies and Activities": "Hobbies and Activities",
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
    date_source: Optional[str] = None

    rankings: tuple = field(default_factory=tuple)
    quality_flags: tuple = field(default_factory=tuple)

    visual_match: bool = False

    # Supplied only by a validated person grouping run.
    person_folders: tuple = field(default_factory=tuple)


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

    if candidate.sensitive_category == "sensitive":

        return 0, (
            "05 - Sensitive Content",
            "Flagged Images",
        )

    if candidate.sensitive_category == "review":

        return 1, (
            "05 - Sensitive Content",
            "Private Review",
        )

    if candidate.metadata_type == "video":

        return 3, (
            "02 - Videos",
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
        )

    if candidate.visual_match:

        return 4, (
            "06 - Potential Visual Duplicates",
        )

    category = choose_semantic_category(candidate.rankings)

    if category == "Animals and Pets":
        return 6, ("01 - Photographs", "Animals and Pets")

    if candidate.person_folders:

        return 5, (
            "01 - Photographs",
            "People and Family",
            safe_component(candidate.person_folders[0]),
        )

    if category in PHOTO_CATEGORIES:

        return 6, (
            "01 - Photographs",
            PHOTO_CATEGORIES[category],
        )

    if category == "Documents and Scans":

        return 6, (
            "03 - Documents and Scans",
        )

    if category in GRAPHIC_CATEGORIES:

        return 6, (
            "04 - Graphics and Screenshots",
            category,
        )

    return 5, (
        "07 - Requires Review",
        "Uncertain Category",
    )


def photo_placements(candidate, primary):
    """Return the preferred route and any independently supported photo routes."""
    if primary[0] not in (PHOTO_DIRECTORY, "06 - Potential Visual Duplicates", "07 - Requires Review"):
        return (primary,)

    groups = [
        (PHOTO_DIRECTORY, "People and Family", safe_component(folder))
        for folder in candidate.person_folders
    ]
    if "Group Photos" in candidate.person_folders:
        groups.append((PHOTO_DIRECTORY, "People and Family"))

    # Cosine similarity is not a probability. Require stronger evidence for
    # additional labels and disregard labels well behind the leading score.
    top_score = max((rank["similarity"] for rank in candidate.rankings), default=0)
    selected = choose_semantic_category(candidate.rankings)
    other_score = next(
        (rank["similarity"] for rank in candidate.rankings if rank["category"] == "Other"),
        -1,
    )
    categories = []
    for rank in sorted(candidate.rankings, key=lambda item: -item["similarity"]):
        category = rank["category"]
        if category not in PHOTO_CATEGORIES or category == "Other":
            continue
        score = rank["similarity"]
        if category == selected or (
            score >= MINIMUM_ADDITIONAL_CATEGORY_SCORE
            and score >= top_score - MAXIMUM_ADDITIONAL_CATEGORY_GAP
            and score >= other_score + MINIMUM_CATEGORY_MARGIN
        ):
            categories.append((PHOTO_DIRECTORY, PHOTO_CATEGORIES[category]))

    routes = [primary, *groups, *categories]
    if (groups or categories) and (
        primary[0] == "07 - Requires Review" or primary == (PHOTO_DIRECTORY, "Other Photographs")
    ):
        routes = groups + categories
    return tuple(dict.fromkeys(routes))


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
            "capture_date": candidate.capture_date,
            "date_source": candidate.date_source,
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

        routes = photo_placements(representative, directories)
        filename = safe_filename(representative.path)
        destination = reserve_destination(routes[0], filename, digest, occupied)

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

        for route in routes[1:]:
            extra = entry(
                representative, "copy",
                destination=reserve_destination(route, filename, digest, occupied),
            )
            extra["additional_placement"] = True
            entries.append(extra)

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
            "additional_photo_placements": sum(
                item.get("additional_placement", False) for item in entries
            ),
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
