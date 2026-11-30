"""Persistent visual fingerprints and similarity analysis."""

import argparse
import json
import os
import time

from pathlib import Path

from src.database import open_database
from src.hash_inventory import inventory_signature
from src.image_decoder import ImageDecodeError
from src.metadata import METADATA_VERSION

from src.sensitive_classifier import (
    DEFAULT_SENSITIVE_THRESHOLD,
    DEFAULT_REVIEW_THRESHOLD,
)

from src.sensitive_inventory import (
    initialize_sensitive_storage,
    make_policy_key,
)

from src.metadata_inventory import (
    initialize_metadata_storage,
)

from src.visual_duplicates import (
    fingerprint_file,
    find_similar_hashes,
    FINGERPRINT_VERSION,
    DEFAULT_MAX_DISTANCE,
    LowDetailImageError,
)


DATABASE_PATH = (
    Path(__file__).resolve().parents[1]
    / "database"
    / "inventory.sqlite3"
)


VISUAL_SCHEMA = """
CREATE TABLE IF NOT EXISTS visual_fingerprints (
    sha256 TEXT NOT NULL,
    version TEXT NOT NULL,
    fingerprint INTEGER NOT NULL,
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY (sha256, version)
);

CREATE TABLE IF NOT EXISTS visual_runs (
    id INTEGER PRIMARY KEY,
    settings TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'running',
    started_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    finished_at TEXT
);

CREATE TABLE IF NOT EXISTS visual_members (
    run_id INTEGER NOT NULL,
    media_id INTEGER NOT NULL,
    sha256 TEXT,
    fingerprint INTEGER,
    status TEXT NOT NULL,
    reason TEXT,
    PRIMARY KEY (run_id, media_id),
    FOREIGN KEY (run_id) REFERENCES visual_runs(id),
    FOREIGN KEY (media_id) REFERENCES media_files(id)
);

CREATE TABLE IF NOT EXISTS visual_matches (
    run_id INTEGER NOT NULL,
    first_fingerprint INTEGER NOT NULL,
    second_fingerprint INTEGER NOT NULL,
    distance INTEGER NOT NULL,
    PRIMARY KEY (
        run_id, first_fingerprint, second_fingerprint
    ),
    FOREIGN KEY (run_id) REFERENCES visual_runs(id)
);

CREATE INDEX IF NOT EXISTS idx_visual_members_hash
ON visual_members(run_id, fingerprint);
"""


def initialize_visual_storage(connection):
    """Create persistent visual analysis tables."""

    initialize_sensitive_storage(connection)
    initialize_metadata_storage(connection)

    connection.executescript(VISUAL_SCHEMA)


def candidate_records(connection, scan_ids, policy_key):
    """Retrieve images and their prerequisite analysis results."""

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
            s.category AS sensitive_category,
            s.source_signature AS sensitive_signature,
            s.sha256 AS content_hash
        FROM media_files AS m
        JOIN latest_records AS latest
            ON m.id = latest.id
        LEFT JOIN media_metadata AS md
            ON md.media_id = m.id
            AND md.version = ?
        LEFT JOIN sensitive_results AS s
            ON s.media_id = m.id
            AND s.policy_key = ?
        WHERE (
            m.media_type = 'image'
            OR md.detected_type = 'image'
        )
        ORDER BY m.id
    """

    parameters = (
        *scan_ids,
        METADATA_VERSION,
        policy_key,
    )

    yield from connection.execute(query, parameters)


def get_visual_fingerprint(connection, record, signature):
    """Reuse or calculate a content-based visual fingerprint."""

    digest = record["content_hash"]

    cached = connection.execute(
        """
        SELECT fingerprint
        FROM visual_fingerprints
        WHERE sha256 = ? AND version = ?
        """,
        (digest, FINGERPRINT_VERSION),
    ).fetchone()

    if cached is not None:

        if inventory_signature(record) != signature:
            raise OSError("Source changed during analysis")

        return cached["fingerprint"], True

    fingerprint = fingerprint_file(record["path"])

    if inventory_signature(record) != signature:
        raise OSError("Source changed during fingerprinting")

    connection.execute(
        """
        INSERT INTO visual_fingerprints (
            sha256, version, fingerprint
        )
        VALUES (?, ?, ?)
        """,
        (digest, FINGERPRINT_VERSION, fingerprint),
    )

    return fingerprint, False


def run_visual_analysis(
    connection,
    scan_ids,
    max_distance=DEFAULT_MAX_DISTANCE,
    sensitive_threshold=DEFAULT_SENSITIVE_THRESHOLD,
    review_threshold=DEFAULT_REVIEW_THRESHOLD,
    excluded_directories=None,
    limit=None,
    progress=None,
):
    """Generate persistent visual matches for eligible images."""

    scan_ids = tuple(dict.fromkeys(scan_ids))

    if not scan_ids:
        raise ValueError("At least one scan ID is required")

    if not 0 <= max_distance <= 8:
        raise ValueError("Distance must be between 0 and 8")

    if limit is not None and limit < 1:
        raise ValueError("Limit must be positive")

    policy_key = make_policy_key(
        sensitive_threshold, review_threshold
    )

    for scan_id in scan_ids:

        row = connection.execute(
            "SELECT status FROM scan_runs WHERE id = ?",
            (scan_id,),
        ).fetchone()

        if row is None or row["status"] != "completed":
            raise ValueError(f"Scan {scan_id} is incomplete")

    initialize_visual_storage(connection)

    exclusions = [
        Path(os.path.abspath(path))
        for path in (excluded_directories or [])
    ]

    settings = json.dumps({
        "scan_ids": scan_ids,
        "max_distance": max_distance,
        "policy_key": policy_key,
        "fingerprint_version": FINGERPRINT_VERSION,
        "exclusions": [str(path) for path in exclusions],
        "limit": limit,
    })

    cursor = connection.execute(
        "INSERT INTO visual_runs (settings) VALUES (?)",
        (settings,),
    )

    run_id = cursor.lastrowid
    connection.commit()

    stats = {
        "run_id": run_id,
        "eligible": 0,
        "gated_out": 0,
        "new_fingerprints": 0,
        "reused": 0,
        "review": 0,
        "equal_fingerprint_groups": 0,
        "similar_fingerprint_pairs": 0,
    }

    pending = 0
    last_checkpoint = time.monotonic()

    def checkpoint():

        nonlocal pending, last_checkpoint

        now = time.monotonic()

        if pending >= 100 or now - last_checkpoint >= 5:

            connection.commit()
            pending = 0
            last_checkpoint = now

            if progress is not None:
                progress(dict(stats))

    def finish(status):

        connection.execute(
            """
            UPDATE visual_runs
            SET status = ?, finished_at = CURRENT_TIMESTAMP
            WHERE id = ?
            """,
            (status, run_id),
        )

        connection.commit()

    try:

        for record in candidate_records(
            connection, scan_ids, policy_key
        ):

            path = Path(record["path"])

            if any(
                path == folder or folder in path.parents
                for folder in exclusions
            ):
                continue

            # Require successful media identification and
            # sensitive-content screening before analysis.
            if (
                record["detected_type"] != "image"
                or record["metadata_status"] != "completed"
                or record["sensitive_category"] != "not_flagged"
                or not record["content_hash"]
            ):

                stats["gated_out"] += 1
                continue

            if limit is not None and stats["eligible"] >= limit:
                break

            stats["eligible"] += 1

            fingerprint = None
            status = "fingerprinted"
            reason = None

            try:

                signature = inventory_signature(record)

                if (
                    signature != record["metadata_signature"]
                    or signature != record["sensitive_signature"]
                ):
                    raise OSError(
                        "Prerequisite analysis is outdated"
                    )

                fingerprint, reused = get_visual_fingerprint(
                    connection, record, signature
                )

                if reused:
                    stats["reused"] += 1
                else:
                    stats["new_fingerprints"] += 1

            except (
                OSError,
                ImageDecodeError,
                LowDetailImageError,
            ) as error:

                status = "review"
                reason = str(error)
                stats["review"] += 1

            connection.execute(
                """
                INSERT INTO visual_members (
                    run_id, media_id, sha256,
                    fingerprint, status, reason
                )
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (
                    run_id,
                    record["id"],
                    record["content_hash"],
                    fingerprint,
                    status,
                    reason,
                ),
            )

            pending += 1
            checkpoint()

        connection.commit()

        # Matching fingerprints from different binary files
        # represent potential visual duplicates.
        stats["equal_fingerprint_groups"] = connection.execute(
            """
            SELECT COUNT(*) FROM (
                SELECT fingerprint
                FROM visual_members
                WHERE run_id = ?
                AND status = 'fingerprinted'
                GROUP BY fingerprint
                HAVING COUNT(DISTINCT sha256) > 1
            )
            """,
            (run_id,),
        ).fetchone()[0]

        fingerprints = [
            row[0]
            for row in connection.execute(
                """
                SELECT DISTINCT fingerprint
                FROM visual_members
                WHERE run_id = ?
                AND status = 'fingerprinted'
                """,
                (run_id,),
            )
        ]

        # Store similarity relationships without automatically
        # merging an entire chain of related photographs.
        for first, second, distance in find_similar_hashes(
            fingerprints, max_distance=max_distance
        ):

            connection.execute(
                """
                INSERT INTO visual_matches (
                    run_id, first_fingerprint,
                    second_fingerprint, distance
                )
                VALUES (?, ?, ?, ?)
                """,
                (run_id, first, second, distance),
            )

            stats["similar_fingerprint_pairs"] += 1

            pending += 1
            checkpoint()

        finish("completed")

    except KeyboardInterrupt:

        finish("interrupted")
        raise

    except Exception:

        connection.rollback()
        finish("failed")
        raise

    return stats


def main():
    """Command-line interface for visual similarity analysis."""

    parser = argparse.ArgumentParser(
        description="Persistent visual duplicate analysis"
    )

    parser.add_argument("scan_ids", type=int, nargs="+")
    parser.add_argument(
        "--max-distance",
        type=int,
        default=DEFAULT_MAX_DISTANCE,
    )
    parser.add_argument("--exclude", action="append", default=[])
    parser.add_argument("--limit", type=int, default=None)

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

    def show_progress(stats):

        print(
            f"Eligible: {stats['eligible']:,} | "
            f"New: {stats['new_fingerprints']:,} | "
            f"Reused: {stats['reused']:,} | "
            f"Review: {stats['review']:,} | "
            f"Matches: {stats['similar_fingerprint_pairs']:,}",
            flush=True,
        )

    try:

        results = run_visual_analysis(
            connection,
            args.scan_ids,
            max_distance=args.max_distance,
            sensitive_threshold=args.sensitive_threshold,
            review_threshold=args.review_threshold,
            excluded_directories=args.exclude,
            limit=args.limit,
            progress=show_progress,
        )

        print("\n--- Visual Analysis Summary ---")

        for name, value in results.items():

            print(
                f"{name.replace('_', ' ').title()}: {value:,}"
            )

    except KeyboardInterrupt:

        print("\nInterrupted. Saved fingerprints retained.")
        raise SystemExit(130)

    finally:

        connection.close()


if __name__ == "__main__":
    main()
