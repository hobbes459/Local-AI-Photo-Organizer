"""Connect current SQLite analysis results to archive planning."""

import json
import os
import re

from collections import defaultdict
from dataclasses import replace
from pathlib import Path

from src.archive_planner import (
    ArchiveCandidate,
    build_archive_plan,
)

from src.duplicates import hash_file
from src.hash_inventory import inventory_signature

from src.metadata import METADATA_VERSION

from src.sensitive_classifier import (
    DEFAULT_SENSITIVE_THRESHOLD,
    DEFAULT_REVIEW_THRESHOLD,
)

from src.sensitive_inventory import make_policy_key

from src.semantic_classifier import MODEL_VERSION
from src.semantic_inventory import (
    load_categories,
    make_category_key,
)

from src.image_quality import QUALITY_VERSION

from src.visual_duplicates import FINGERPRINT_VERSION

from src.face_inventory import make_analysis_key

from src.face_analysis import (
    DEFAULT_DETECTION_THRESHOLD,
    DEFAULT_MAX_IMAGE_SIDE,
)


def path_key(path):
    """Normalize directory paths for comparison."""

    return os.path.normcase(
        os.path.abspath(path)
    )


def valid_digest(value):
    """Check for a valid SHA-256 representation."""

    return bool(
        isinstance(value, str)
        and re.fullmatch(r"[a-fA-F0-9]{64}", value)
    )


def validate_grouping_runs(
    connection,
    scan_ids,
    visual_run_id,
    person_run_id,
    policy,
    analysis_key,
    exclusions,
):
    """Reject analysis runs produced under incompatible settings."""

    visual = connection.execute(
        "SELECT * FROM visual_runs WHERE id = ?",
        (visual_run_id,),
    ).fetchone()

    people = connection.execute(
        "SELECT * FROM person_group_runs WHERE id = ?",
        (person_run_id,),
    ).fetchone()

    if visual is None or visual["status"] != "completed":
        raise ValueError("Completed visual analysis required")

    if people is None:
        raise ValueError("Completed person grouping required")

    visual_settings = json.loads(visual["settings"])
    person_settings = json.loads(people["settings"])

    for settings in (visual_settings, person_settings):

        if set(settings["scan_ids"]) != set(scan_ids):
            raise ValueError("Analysis scan selection mismatch")

        if {
            path_key(path)
            for path in settings["exclusions"]
        } != {
            path_key(path)
            for path in exclusions
        }:
            raise ValueError("Analysis directory exclusion mismatch")

    if (
        visual_settings["policy_key"] != policy
        or people["policy_key"] != policy
        or people["analysis_key"] != analysis_key
        or visual_settings["fingerprint_version"]
            != FINGERPRINT_VERSION
        or visual_settings.get("limit") is not None
    ):
        raise ValueError("Incompatible analysis settings")


def inventory_records(connection, scan_ids, policy):
    """Retrieve the latest inventory record for each source path."""

    placeholders = ",".join("?" for _ in scan_ids)

    query = f"""
        WITH latest_records AS (
            SELECT MAX(id) AS id
            FROM media_files
            WHERE scan_id IN ({placeholders})
            GROUP BY path COLLATE NOCASE
        )
        SELECT
            m.*,
            md.detected_type,
            md.status AS metadata_status,
            md.source_signature AS metadata_signature,
            md.capture_date,
            md.date_source,
            md.date_confidence,
            s.category AS sensitive_category,
            s.source_signature AS sensitive_signature,
            s.sha256 AS content_hash
        FROM media_files AS m
        JOIN latest_records AS latest
            ON latest.id = m.id
        LEFT JOIN media_metadata AS md
            ON md.media_id = m.id
            AND md.version = ?
        LEFT JOIN sensitive_results AS s
            ON s.media_id = m.id
            AND s.policy_key = ?
        ORDER BY m.id
    """

    yield from connection.execute(
        query,
        (*scan_ids, METADATA_VERSION, policy),
    )


def load_rankings(
    connection, media_id, digest,
    signature, policy, category_key,
):
    """Return current semantic rankings, if available."""

    row = connection.execute(
        """
        SELECT rankings_json
        FROM semantic_results
        WHERE media_id = ?
        AND sha256 = ?
        AND source_signature = ?
        AND policy_key = ?
        AND model_version = ?
        AND category_key = ?
        AND status = 'completed'
        """,
        (
            media_id, digest, signature,
            policy, MODEL_VERSION, category_key,
        ),
    ).fetchone()

    return (
        tuple(json.loads(row["rankings_json"]))
        if row is not None else ()
    )


def load_quality_flags(
    connection, media_id, digest,
    signature, policy,
):
    """Return current advisory image quality flags."""

    row = connection.execute(
        """
        SELECT q.measurements_json
        FROM quality_results AS r
        JOIN quality_measurements AS q
            ON q.sha256 = r.sha256
            AND q.version = r.version
        WHERE r.media_id = ?
        AND r.sha256 = ?
        AND r.source_signature = ?
        AND r.policy_key = ?
        AND r.version = ?
        AND r.status = 'completed'
        """,
        (
            media_id, digest, signature,
            policy, QUALITY_VERSION,
        ),
    ).fetchone()

    if row is None:
        return ()

    return tuple(
        json.loads(row["measurements_json"])["flags"]
    )


def current_visual_matches(
    connection, run_id, eligible,
):
    """Retain matches only between currently eligible images."""

    fingerprints = defaultdict(set)

    for row in connection.execute(
        """
        SELECT media_id, sha256, fingerprint
        FROM visual_members
        WHERE run_id = ?
        AND status = 'fingerprinted'
        """,
        (run_id,),
    ):

        candidate = eligible.get(row["media_id"])

        if (
            candidate is not None
            and candidate.sha256 == row["sha256"]
        ):
            fingerprints[row["fingerprint"]].add(
                candidate.sha256
            )

    matched = set()

    # Identical perceptual fingerprints from different
    # binary files are potential visual duplicates.
    for digests in fingerprints.values():

        if len(digests) > 1:
            matched.update(digests)

    for row in connection.execute(
        """
        SELECT first_fingerprint, second_fingerprint
        FROM visual_matches
        WHERE run_id = ?
        """,
        (run_id,),
    ):

        first = fingerprints.get(
            row["first_fingerprint"]
        )

        second = fingerprints.get(
            row["second_fingerprint"]
        )

        if first and second:
            matched.update(first)
            matched.update(second)

    return matched


def current_person_folders(
    connection, run_id, eligible,
    signatures, policy, analysis_key,
    min_other_photos, person_numbers,
):
    """Suggest person directories using current grouping evidence."""

    active = {}

    for row in connection.execute(
        """
        SELECT *
        FROM person_group_sources
        WHERE run_id = ?
        """,
        (run_id,),
    ):

        media_id = row["media_id"]
        candidate = eligible.get(media_id)

        if (
            candidate is None
            or candidate.sha256 != row["sha256"]
            or signatures[media_id]
                != row["source_signature"]
        ):
            continue

        result = connection.execute(
            """
            SELECT face_count
            FROM face_results
            WHERE media_id = ?
            AND policy_key = ?
            AND analysis_key = ?
            AND sha256 = ?
            AND source_signature = ?
            AND status = 'completed'
            """,
            (
                media_id, policy, analysis_key,
                candidate.sha256, signatures[media_id],
            ),
        ).fetchone()

        if result is not None:

            active[candidate.sha256] = result["face_count"]

    groups = defaultdict(set)

    for row in connection.execute(
        """
        SELECT *
        FROM person_group_members
        WHERE run_id = ?
        AND status IN ('new_group', 'matched')
        """,
        (run_id,),
    ):

        if (
            row["sha256"] not in active
            or row["anchor_sha256"] not in active
        ):
            continue

        anchor = (
            row["anchor_sha256"],
            row["anchor_face_index"],
        )

        groups[anchor].add((
            row["sha256"],
            row["face_index"],
        ))

    folders = defaultdict(list)
    for digest, count in active.items():
        if count > 1:
            folders[digest].append("Group Photos")

    next_number = max(person_numbers.values(), default=0) + 1
    for anchor, members in sorted(groups.items()):
        distinct_photos = {digest for digest, _ in members}
        if anchor not in members or len(distinct_photos) <= min_other_photos:
            continue

        key = f"{anchor[0]}-{anchor[1]}"
        if key not in person_numbers:
            person_numbers[key] = next_number
            next_number += 1

        for digest in distinct_photos:
            folders[digest].append(f"Person {person_numbers[key]}")

    return folders


def plan_from_inventory(
    connection,
    scan_ids,
    visual_run_id,
    person_run_id,
    excluded_directories=None,
    min_other_photos=1,
    person_numbers=None,
):
    """Build a copy-free manifest from current inventory results."""

    if type(min_other_photos) is not int or not 1 <= min_other_photos <= 100:
        raise ValueError("Minimum other photos must be a whole number from 1 to 100")
    person_numbers = dict(person_numbers or {})

    scan_ids = tuple(dict.fromkeys(scan_ids))

    if not scan_ids:
        raise ValueError("At least one scan ID is required")

    for scan_id in scan_ids:

        row = connection.execute(
            "SELECT status FROM scan_runs WHERE id = ?",
            (scan_id,),
        ).fetchone()

        if row is None or row["status"] != "completed":
            raise ValueError(f"Incomplete scan: {scan_id}")

    exclusions = [
        Path(os.path.abspath(path))
        for path in (excluded_directories or [])
    ]

    policy = make_policy_key(
        DEFAULT_SENSITIVE_THRESHOLD,
        DEFAULT_REVIEW_THRESHOLD,
    )

    analysis_key = make_analysis_key(
        DEFAULT_DETECTION_THRESHOLD,
        DEFAULT_MAX_IMAGE_SIDE,
    )

    category_key = make_category_key(
        load_categories()
    )

    validate_grouping_runs(
        connection, scan_ids,
        visual_run_id, person_run_id,
        policy, analysis_key, exclusions,
    )

    candidates = []
    signatures = {}
    eligible = {}

    for record in inventory_records(
        connection, scan_ids, policy
    ):

        media_id = record["id"]
        path = Path(record["path"])

        candidate = ArchiveCandidate(
            media_id=media_id,
            path=str(path),
            size_bytes=record["size_bytes"],
        )

        signatures[media_id] = None

        if any(
            path == folder or folder in path.parents
            for folder in exclusions
        ):

            candidates.append(
                replace(candidate, source_state="excluded")
            )
            continue

        try:

            signature = inventory_signature(record)

            if (
                record["metadata_signature"] != signature
                or record["metadata_status"]
                    not in ("completed", "failed")
            ):
                raise OSError("Current metadata required")

            signatures[media_id] = signature

            media_type = (
                record["detected_type"]
                if record["metadata_status"] == "completed"
                else "review"
            )

            candidate = replace(
                candidate,
                metadata_type=media_type,
                capture_date=record["capture_date"],
                date_source=record["date_source"],
                date_confidence=(
                    record["date_confidence"] or "none"
                ),
            )

            # Confirmed non-media does not need hashing.
            if media_type == "non_media":

                candidates.append(candidate)
                continue

            screening_current = (
                record["sensitive_signature"] == signature
            )

            screening = (
                record["sensitive_category"]
                if screening_current else None
            )

            digest = (
                record["content_hash"]
                if screening_current else None
            )

            # Reuse current image hashes. Hash other files
            # when necessary, including videos.
            if not valid_digest(digest):

                if screening == "not_flagged":
                    screening = None

                digest = hash_file(
                    path,
                    expected_size=record["size_bytes"],
                    expected_modified_timestamp=record[
                        "modified_timestamp"
                    ],
                )

            if not valid_digest(digest):
                raise OSError("Invalid content hash")

            digest = digest.lower()

            if inventory_signature(record) != signature:
                raise OSError("Source changed during planning")

            candidate = replace(
                candidate,
                sha256=digest,
                sensitive_category=screening,
            )

            if (
                media_type == "image"
                and screening == "not_flagged"
            ):

                candidate = replace(
                    candidate,
                    rankings=load_rankings(
                        connection, media_id, digest,
                        signature, policy, category_key,
                    ),
                    quality_flags=load_quality_flags(
                        connection, media_id, digest,
                        signature, policy,
                    ),
                )

                eligible[media_id] = candidate

        except (OSError, ValueError):

            signatures[media_id] = None

            candidate = replace(
                candidate,
                source_state="unavailable",
                sha256=None,
            )

        candidates.append(candidate)

    visual_matches = current_visual_matches(
        connection, visual_run_id, eligible
    )

    person_folders = current_person_folders(
        connection, person_run_id, eligible,
        signatures, policy, analysis_key,
        min_other_photos, person_numbers,
    )

    final_candidates = []

    for candidate in candidates:

        if candidate.media_id in eligible:

            candidate = replace(
                candidate,
                visual_match=(
                    candidate.sha256 in visual_matches
                ),
                person_folders=tuple(person_folders.get(candidate.sha256, ())),
            )

        final_candidates.append(candidate)

    plan = build_archive_plan(final_candidates)

    plan["scan_ids"] = list(scan_ids)
    plan["visual_run_id"] = visual_run_id
    plan["person_run_id"] = person_run_id
    plan["person_numbers"] = person_numbers
    plan["policy_key"] = policy
    plan["analysis_key"] = analysis_key
    plan["category_key"] = category_key

    plan["excluded_directories"] = [
        str(path) for path in exclusions
    ]

    for entry in plan["entries"]:

        entry["source_signature"] = signatures[
            entry["media_id"]
        ]

    return plan


def write_manifest(plan, destination):
    """Write a private planning report without overwriting one."""

    destination = Path(destination)

    serialized = json.dumps(
        plan,
        indent=2,
        ensure_ascii=False,
        allow_nan=False,
    )

    with destination.open(
        "x", encoding="utf-8"
    ) as output:

        output.write(serialized)

    return destination
