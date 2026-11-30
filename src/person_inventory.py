"""Persistent suggested person groups and owner-confirmed labels."""

import argparse
import json
import os

from pathlib import Path

from src.database import open_database
from src.hash_inventory import inventory_signature
from src.visual_inventory import candidate_records

from src.face_inventory import (
    initialize_face_storage,
    make_analysis_key,
)

from src.face_analysis import (
    DEFAULT_DETECTION_THRESHOLD,
    DEFAULT_MAX_IMAGE_SIDE,
)

from src.sensitive_classifier import (
    DEFAULT_SENSITIVE_THRESHOLD,
    DEFAULT_REVIEW_THRESHOLD,
)

from src.sensitive_inventory import make_policy_key

from src.face_grouping import (
    FaceCandidate,
    group_faces,
    GROUPING_VERSION,
    DEFAULT_MATCH_THRESHOLD,
    DEFAULT_AMBIGUITY_MARGIN,
)


DATABASE_PATH = (
    Path(__file__).resolve().parents[1]
    / "database"
    / "inventory.sqlite3"
)


PERSON_SCHEMA = """
CREATE TABLE IF NOT EXISTS person_group_runs (
    id INTEGER PRIMARY KEY,
    analysis_key TEXT NOT NULL,
    policy_key TEXT NOT NULL,
    settings TEXT NOT NULL,
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS person_group_members (
    run_id INTEGER NOT NULL,
    sha256 TEXT NOT NULL,
    face_index INTEGER NOT NULL,
    anchor_sha256 TEXT,
    anchor_face_index INTEGER,
    status TEXT NOT NULL,
    similarity REAL,
    competing_similarity REAL,
    reason TEXT,
    PRIMARY KEY (run_id, sha256, face_index),
    FOREIGN KEY (run_id) REFERENCES person_group_runs(id)
);

CREATE TABLE IF NOT EXISTS person_group_sources (
    run_id INTEGER NOT NULL,
    media_id INTEGER NOT NULL,
    sha256 TEXT NOT NULL,
    source_signature TEXT NOT NULL,
    PRIMARY KEY (run_id, media_id),
    FOREIGN KEY (run_id) REFERENCES person_group_runs(id),
    FOREIGN KEY (media_id) REFERENCES media_files(id)
);

CREATE TABLE IF NOT EXISTS person_labels (
    analysis_key TEXT NOT NULL,
    sha256 TEXT NOT NULL,
    face_index INTEGER NOT NULL,
    person_name TEXT NOT NULL,
    updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY (analysis_key, sha256, face_index)
);

CREATE INDEX IF NOT EXISTS idx_person_group_anchor
ON person_group_members(
    run_id, anchor_sha256, anchor_face_index
);

CREATE INDEX IF NOT EXISTS idx_person_label_name
ON person_labels(person_name);
"""


def initialize_person_storage(connection):
    """Create persistent person grouping tables."""

    initialize_face_storage(connection)
    connection.executescript(PERSON_SCHEMA)


def collect_candidates(
    connection,
    scan_ids,
    policy,
    analysis_key,
    exclusions,
):
    """Collect currently eligible, unique facial feature sets."""

    candidates = []
    sources = []
    seen = set()

    stats = {
        "eligible_images": 0,
        "unique_images": 0,
        "gated_out": 0,
        "stale_or_unavailable": 0,
        "faces": 0,
    }

    for record in candidate_records(
        connection, scan_ids, policy
    ):

        path = Path(record["path"])

        if any(
            path == folder or folder in path.parents
            for folder in exclusions
        ):
            continue

        if (
            record["detected_type"] != "image"
            or record["metadata_status"] != "completed"
            or record["sensitive_category"] != "not_flagged"
            or not record["content_hash"]
        ):

            stats["gated_out"] += 1
            continue

        result = connection.execute(
            """
            SELECT *
            FROM face_results
            WHERE media_id = ?
            AND policy_key = ?
            AND analysis_key = ?
            AND status = 'completed'
            """,
            (record["id"], policy, analysis_key),
        ).fetchone()

        if result is None:

            stats["gated_out"] += 1
            continue

        try:

            signature = inventory_signature(record)

            if (
                signature != record["metadata_signature"]
                or signature != record["sensitive_signature"]
                or signature != result["source_signature"]
                or result["sha256"] != record["content_hash"]
            ):
                raise OSError("Outdated facial analysis")

        except OSError:

            stats["stale_or_unavailable"] += 1
            continue

        digest = result["sha256"]

        stats["eligible_images"] += 1

        sources.append((
            record["id"],
            digest,
            signature,
        ))

        # Exact duplicate photographs contribute only
        # one set of facial embeddings to grouping.
        if digest in seen:
            continue

        row = connection.execute(
            """
            SELECT face_count, faces_json
            FROM face_sets
            WHERE sha256 = ?
            AND analysis_key = ?
            """,
            (digest, analysis_key),
        ).fetchone()

        if row is None:
            raise RuntimeError("Missing facial feature set")

        faces = json.loads(row["faces_json"])

        if (
            len(faces) != row["face_count"]
            or len(faces) != result["face_count"]
        ):
            raise RuntimeError("Invalid facial feature count")

        for index, face in enumerate(faces):

            candidates.append(
                FaceCandidate(
                    sha256=digest,
                    face_index=index,
                    embedding=face["embedding"],
                )
            )

        seen.add(digest)

        stats["unique_images"] += 1
        stats["faces"] += len(faces)

    return candidates, sources, stats


def run_person_grouping(
    connection,
    scan_ids,
    match_threshold=DEFAULT_MATCH_THRESHOLD,
    ambiguity_margin=DEFAULT_AMBIGUITY_MARGIN,
    detection_threshold=DEFAULT_DETECTION_THRESHOLD,
    max_image_side=DEFAULT_MAX_IMAGE_SIDE,
    sensitive_threshold=DEFAULT_SENSITIVE_THRESHOLD,
    review_threshold=DEFAULT_REVIEW_THRESHOLD,
    excluded_directories=None,
):
    """Generate and persist a complete suggested grouping run."""

    scan_ids = tuple(dict.fromkeys(scan_ids))

    if not scan_ids:
        raise ValueError("At least one scan ID is required")

    for scan_id in scan_ids:

        row = connection.execute(
            "SELECT status FROM scan_runs WHERE id = ?",
            (scan_id,),
        ).fetchone()

        if row is None or row["status"] != "completed":
            raise ValueError(f"Scan {scan_id} is incomplete")

    policy = make_policy_key(
        sensitive_threshold, review_threshold
    )

    analysis_key = make_analysis_key(
        detection_threshold, max_image_side
    )

    initialize_person_storage(connection)

    exclusions = [
        Path(os.path.abspath(path))
        for path in (excluded_directories or [])
    ]

    candidates, sources, stats = collect_candidates(
        connection,
        scan_ids,
        policy,
        analysis_key,
        exclusions,
    )

    assignments = group_faces(
        candidates,
        match_threshold=match_threshold,
        ambiguity_margin=ambiguity_margin,
    )

    settings = json.dumps({
        "scan_ids": scan_ids,
        "grouping_version": GROUPING_VERSION,
        "match_threshold": match_threshold,
        "ambiguity_margin": ambiguity_margin,
        "exclusions": [str(path) for path in exclusions],
    })

    # Store the completed grouping run atomically.
    # Interrupted writes are rolled back.
    with connection:

        cursor = connection.execute(
            """
            INSERT INTO person_group_runs (
                analysis_key, policy_key, settings
            )
            VALUES (?, ?, ?)
            """,
            (analysis_key, policy, settings),
        )

        run_id = cursor.lastrowid

        connection.executemany(
            """
            INSERT INTO person_group_sources (
                run_id, media_id,
                sha256, source_signature
            )
            VALUES (?, ?, ?, ?)
            """,
            [
                (run_id, *source)
                for source in sources
            ],
        )

        for assignment in assignments:

            anchor = assignment.anchor_key

            connection.execute(
                """
                INSERT INTO person_group_members (
                    run_id, sha256, face_index,
                    anchor_sha256, anchor_face_index,
                    status, similarity,
                    competing_similarity, reason
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    run_id,
                    assignment.face_key[0],
                    assignment.face_key[1],
                    anchor[0] if anchor else None,
                    anchor[1] if anchor else None,
                    assignment.status,
                    assignment.similarity,
                    assignment.competing_similarity,
                    assignment.reason,
                ),
            )

    stats.update({
        "run_id": run_id,
        "groups": sum(
            item.status == "new_group"
            for item in assignments
        ),
        "matched_faces": sum(
            item.status == "matched"
            for item in assignments
        ),
        "review": sum(
            item.status == "review"
            for item in assignments
        ),
    })

    return stats


def assign_group_label(
    connection,
    run_id,
    anchor_sha256,
    anchor_face_index,
    person_name,
):
    """Save an explicitly reviewed group under an owner label.

    Existing conflicting labels are never overwritten.
    Call only after the owner has reviewed the group.
    """

    person_name = person_name.strip()

    if not person_name:
        raise ValueError("Person name cannot be empty")

    run = connection.execute(
        """
        SELECT analysis_key
        FROM person_group_runs
        WHERE id = ?
        """,
        (run_id,),
    ).fetchone()

    if run is None:
        raise ValueError("Grouping run not found")

    members = connection.execute(
        """
        SELECT sha256, face_index
        FROM person_group_members
        WHERE run_id = ?
        AND anchor_sha256 = ?
        AND anchor_face_index = ?
        AND status IN ('new_group', 'matched')
        """,
        (
            run_id,
            anchor_sha256,
            anchor_face_index,
        ),
    ).fetchall()

    if not members:
        raise ValueError("Person group not found")

    analysis_key = run["analysis_key"]

    # Check all labels before writing any of them.
    with connection:

        for member in members:

            existing = connection.execute(
                """
                SELECT person_name
                FROM person_labels
                WHERE analysis_key = ?
                AND sha256 = ?
                AND face_index = ?
                """,
                (
                    analysis_key,
                    member["sha256"],
                    member["face_index"],
                ),
            ).fetchone()

            if (
                existing is not None
                and existing["person_name"] != person_name
            ):
                raise ValueError(
                    "Existing person label conflicts"
                )

        for member in members:

            connection.execute(
                """
                INSERT INTO person_labels (
                    analysis_key, sha256,
                    face_index, person_name
                )
                VALUES (?, ?, ?, ?)
                ON CONFLICT(
                    analysis_key, sha256, face_index
                ) DO NOTHING
                """,
                (
                    analysis_key,
                    member["sha256"],
                    member["face_index"],
                    person_name,
                ),
            )

    return len(members)


def main():

    parser = argparse.ArgumentParser(
        description="Persistent suggested person groups"
    )

    parser.add_argument("scan_ids", type=int, nargs="+")
    parser.add_argument("--exclude", action="append", default=[])

    parser.add_argument(
        "--match-threshold",
        type=float,
        default=DEFAULT_MATCH_THRESHOLD,
    )

    parser.add_argument(
        "--ambiguity-margin",
        type=float,
        default=DEFAULT_AMBIGUITY_MARGIN,
    )

    parser.add_argument(
        "--detection-threshold",
        type=float,
        default=DEFAULT_DETECTION_THRESHOLD,
    )

    parser.add_argument(
        "--max-image-side",
        type=int,
        default=DEFAULT_MAX_IMAGE_SIDE,
    )

    parser.add_argument(
        "--sensitive-threshold",
        type=float,
        default=DEFAULT_SENSITIVE_THRESHOLD,
    )

    parser.add_argument(
        "--review-threshold",
        type=float,
        default=DEFAULT_REVIEW_THRESHOLD,
    )

    args = parser.parse_args()

    if not DATABASE_PATH.exists():
        parser.error("Inventory database does not exist")

    connection = open_database(DATABASE_PATH)

    try:

        stats = run_person_grouping(
            connection,
            args.scan_ids,
            match_threshold=args.match_threshold,
            ambiguity_margin=args.ambiguity_margin,
            detection_threshold=args.detection_threshold,
            max_image_side=args.max_image_side,
            sensitive_threshold=args.sensitive_threshold,
            review_threshold=args.review_threshold,
            excluded_directories=args.exclude,
        )

        print("\n--- Person Grouping Summary ---")

        for name, value in stats.items():

            print(
                f"{name.replace('_', ' ').title()}: {value:,}"
            )

    finally:

        connection.close()


if __name__ == "__main__":
    main()
