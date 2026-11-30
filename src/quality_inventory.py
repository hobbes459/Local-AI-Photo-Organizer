"""Persistent and resumable image quality assessment."""

import argparse
import json
import os
import time

from pathlib import Path

import cv2

from src.database import open_database
from src.hash_inventory import inventory_signature
from src.image_decoder import ImageDecodeError
from src.visual_inventory import candidate_records

from src.metadata_inventory import (
    initialize_metadata_storage,
)

from src.sensitive_inventory import (
    initialize_sensitive_storage,
    make_policy_key,
)

from src.sensitive_classifier import (
    DEFAULT_SENSITIVE_THRESHOLD,
    DEFAULT_REVIEW_THRESHOLD,
)

from src.image_quality import (
    assess_image,
    QUALITY_VERSION,
)


DATABASE_PATH = (
    Path(__file__).resolve().parents[1]
    / "database"
    / "inventory.sqlite3"
)


QUALITY_SCHEMA = """
CREATE TABLE IF NOT EXISTS quality_measurements (
    sha256 TEXT NOT NULL,
    version TEXT NOT NULL,
    measurements_json TEXT NOT NULL,
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY (sha256, version)
);

CREATE TABLE IF NOT EXISTS quality_results (
    media_id INTEGER NOT NULL,
    policy_key TEXT NOT NULL,
    version TEXT NOT NULL,
    sha256 TEXT,
    source_signature TEXT,
    status TEXT NOT NULL,
    reason TEXT,
    processed_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY (media_id, policy_key, version),
    FOREIGN KEY (media_id) REFERENCES media_files(id)
);
"""


def initialize_quality_storage(connection):

    initialize_metadata_storage(connection)
    initialize_sensitive_storage(connection)

    connection.executescript(QUALITY_SCHEMA)


def save_quality_result(
    connection,
    record,
    policy,
    signature,
    status,
    reason=None,
):

    digest = (
        record["content_hash"]
        if status == "completed"
        else None
    )

    connection.execute(
        """
        INSERT INTO quality_results (
            media_id, policy_key, version,
            sha256, source_signature, status, reason
        )
        VALUES (?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT(
            media_id, policy_key, version
        ) DO UPDATE SET
            sha256 = excluded.sha256,
            source_signature = excluded.source_signature,
            status = excluded.status,
            reason = excluded.reason,
            processed_at = CURRENT_TIMESTAMP
        """,
        (
            record["id"],
            policy,
            QUALITY_VERSION,
            digest,
            signature,
            status,
            reason,
        ),
    )


def run_quality_analysis(
    connection,
    scan_ids,
    excluded_directories=None,
    sensitive_threshold=DEFAULT_SENSITIVE_THRESHOLD,
    review_threshold=DEFAULT_REVIEW_THRESHOLD,
    limit=None,
    progress=None,
):
    """Assess eligible images and reuse saved measurements."""

    scan_ids = tuple(dict.fromkeys(scan_ids))

    if not scan_ids:
        raise ValueError("At least one scan ID is required")

    if limit is not None and limit < 1:
        raise ValueError("Limit must be positive")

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

    initialize_quality_storage(connection)

    exclusions = [
        Path(os.path.abspath(path))
        for path in (excluded_directories or [])
    ]

    stats = {
        "eligible": 0,
        "gated_out": 0,
        "new_measurements": 0,
        "reused": 0,
        "assessed": 0,
        "quality_flags": 0,
        "review": 0,
    }

    pending = 0
    last_checkpoint = time.monotonic()

    try:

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

            if (
                limit is not None
                and stats["eligible"] >= limit
            ):
                break

            stats["eligible"] += 1

            signature = None
            status = "completed"
            reason = None

            try:

                signature = inventory_signature(record)

                if (
                    signature != record["metadata_signature"]
                    or signature != record["sensitive_signature"]
                ):
                    raise OSError("Outdated prerequisite analysis")

                digest = record["content_hash"]

                cached = connection.execute(
                    """
                    SELECT measurements_json
                    FROM quality_measurements
                    WHERE sha256 = ? AND version = ?
                    """,
                    (digest, QUALITY_VERSION),
                ).fetchone()

                if cached is not None:

                    measurements = json.loads(
                        cached["measurements_json"]
                    )

                    stats["reused"] += 1

                else:

                    measurements = assess_image(path)

                    if inventory_signature(record) != signature:
                        raise OSError("Source changed during analysis")

                    connection.execute(
                        """
                        INSERT INTO quality_measurements (
                            sha256, version, measurements_json
                        )
                        VALUES (?, ?, ?)
                        """,
                        (
                            digest,
                            QUALITY_VERSION,
                            json.dumps(
                                measurements,
                                allow_nan=False,
                            ),
                        ),
                    )

                    stats["new_measurements"] += 1

                if inventory_signature(record) != signature:
                    raise OSError("Source changed")

                stats["assessed"] += 1

                if measurements["flags"]:
                    stats["quality_flags"] += 1

            except (
                OSError,
                ValueError,
                ImageDecodeError,
                cv2.error,
            ) as error:

                status = "review"
                reason = str(error)

                stats["review"] += 1

            save_quality_result(
                connection,
                record,
                policy,
                signature,
                status,
                reason,
            )

            pending += 1
            now = time.monotonic()

            if pending >= 100 or now - last_checkpoint >= 5:

                connection.commit()
                pending = 0
                last_checkpoint = now

                if progress is not None:
                    progress(dict(stats))

    except KeyboardInterrupt:

        connection.commit()
        raise

    except Exception:

        connection.rollback()
        raise

    connection.commit()

    return stats


def main():

    parser = argparse.ArgumentParser(
        description="Persistent image quality assessment"
    )

    parser.add_argument("scan_ids", type=int, nargs="+")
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

    try:

        stats = run_quality_analysis(
            connection,
            args.scan_ids,
            excluded_directories=args.exclude,
            sensitive_threshold=args.sensitive_threshold,
            review_threshold=args.review_threshold,
            limit=args.limit,
            progress=lambda stats: print(stats, flush=True),
        )

        print("\n--- Image Quality Summary ---")

        for name, value in stats.items():

            print(
                f"{name.replace('_', ' ').title()}: {value:,}"
            )

    except KeyboardInterrupt:

        print("\nInterrupted. Saved measurements retained.")
        raise SystemExit(130)

    finally:

        connection.close()


if __name__ == "__main__":
    main()
