"""Persistent local sensitive-content analysis."""

import argparse
import json
import os
import time

from pathlib import Path

from src.database import open_database
from src.metadata import METADATA_VERSION

from src.hash_inventory import (
    initialize_hash_storage,
    inventory_signature,
    get_or_calculate_hash,
)

from src.sensitive_classifier import (
    SensitiveContentClassifier,
    DEFAULT_SENSITIVE_THRESHOLD,
    DEFAULT_REVIEW_THRESHOLD,
    SUPPORTED_EXTENSIONS,
    MODEL_VERSION,
    POLICY_VERSION,
)


DATABASE_PATH = (
    Path(__file__).resolve().parents[1]
    / "database"
    / "inventory.sqlite3"
)


RESULT_SCHEMA = """
CREATE TABLE IF NOT EXISTS sensitive_results (
    media_id INTEGER NOT NULL,
    policy_key TEXT NOT NULL,
    sha256 TEXT,
    source_signature TEXT,
    category TEXT NOT NULL,
    score REAL,
    reason TEXT,
    processed_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY (media_id, policy_key),
    FOREIGN KEY (media_id) REFERENCES media_files(id)
);

CREATE INDEX IF NOT EXISTS idx_sensitive_hash
ON sensitive_results(sha256, policy_key);

CREATE INDEX IF NOT EXISTS idx_sensitive_category
ON sensitive_results(category);
"""


def initialize_sensitive_storage(connection):
    """Create persistent classification storage."""

    initialize_hash_storage(connection)
    connection.executescript(RESULT_SCHEMA)


def make_policy_key(sensitive_threshold, review_threshold):
    """Identify the model and classification settings."""

    if not 0 <= review_threshold <= sensitive_threshold <= 1:
        raise ValueError("Invalid classification thresholds")

    return json.dumps({
        "model": MODEL_VERSION,
        "policy": POLICY_VERSION,
        "sensitive_threshold": sensitive_threshold,
        "review_threshold": review_threshold,
    }, sort_keys=True)


def save_result(
    connection,
    media_id,
    policy_key,
    digest,
    signature,
    result,
):
    """Persist a classification result for an inventory record."""

    connection.execute(
        """
        INSERT INTO sensitive_results (
            media_id, policy_key, sha256,
            source_signature, category, score, reason
        )
        VALUES (?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT(media_id, policy_key) DO UPDATE SET
            sha256 = excluded.sha256,
            source_signature = excluded.source_signature,
            category = excluded.category,
            score = excluded.score,
            reason = excluded.reason,
            processed_at = CURRENT_TIMESTAMP
        """,
        (
            media_id,
            policy_key,
            digest,
            signature,
            result["category"],
            result.get("score"),
            result.get("reason"),
        ),
    )


def image_records(
    connection, scan_ids, require_metadata=False
):
    """Retrieve the newest image record for each source path."""

    placeholders = ",".join("?" for _ in scan_ids)

    media_filter = (
        "1 = 1" if require_metadata
        else "media_type = 'image'"
    )

    query = f"""
        WITH latest_records AS (
            SELECT MAX(id) AS id
            FROM media_files
            WHERE scan_id IN ({placeholders})
            GROUP BY path COLLATE NOCASE
        )
        SELECT media_files.*
        FROM media_files
        JOIN latest_records
            ON media_files.id = latest_records.id
        WHERE {media_filter}
        ORDER BY media_files.id
    """

    yield from connection.execute(query, scan_ids)


def run_sensitive_analysis(
    connection,
    scan_ids,
    sensitive_threshold=DEFAULT_SENSITIVE_THRESHOLD,
    review_threshold=DEFAULT_REVIEW_THRESHOLD,
    excluded_directories=None,
    limit=None,
    progress=None,
    classifier_factory=SensitiveContentClassifier,
    require_metadata=False,
):
    """Classify images locally with persistent result reuse."""

    scan_ids = tuple(dict.fromkeys(scan_ids))

    if not scan_ids:
        raise ValueError("At least one scan ID is required")

    if limit is not None and limit < 1:
        raise ValueError("Image limit must be positive")

    policy_key = make_policy_key(
        sensitive_threshold,
        review_threshold,
    )

    for scan_id in scan_ids:

        row = connection.execute(
            "SELECT status FROM scan_runs WHERE id = ?",
            (scan_id,),
        ).fetchone()

        if row is None or row["status"] != "completed":
            raise ValueError(f"Scan {scan_id} is incomplete")

    initialize_sensitive_storage(connection)

    exclusions = [
        Path(os.path.abspath(path))
        for path in (excluded_directories or [])
    ]

    stats = {
        "processed": 0,
        "inference_calls": 0,
        "reused": 0,
        "not_flagged": 0,
        "sensitive": 0,
        "review": 0,
        "unprocessed": 0,
    }

    classifier = None
    pending = 0
    last_checkpoint = time.monotonic()

    try:

        for record in image_records(
            connection, scan_ids, require_metadata
        ):

            path = Path(record["path"])

            if any(
                path == folder or folder in path.parents
                for folder in exclusions
            ):
                continue

            metadata_row = None

            if require_metadata:

                metadata_row = connection.execute(
                    """
                    SELECT detected_type, status,
                           source_signature
                    FROM media_metadata
                    WHERE media_id = ? AND version = ?
                    """,
                    (record["id"], METADATA_VERSION),
                ).fetchone()

                if (
                    metadata_row is None
                    or metadata_row["status"] != "completed"
                    or metadata_row["detected_type"] != "image"
                ):
                    continue

            if limit is not None and stats["processed"] >= limit:
                break

            digest = None
            signature = None

            try:

                # Confirm the file still matches its inventory.
                signature = inventory_signature(record)

                if (
                    require_metadata
                    and metadata_row["source_signature"] != signature
                ):
                    raise OSError("Outdated metadata analysis")

                if path.suffix.lower() not in SUPPORTED_EXTENSIONS:

                    result = {
                        "category": "unprocessed",
                        "score": None,
                        "reason": "Unsupported image extension",
                    }

                else:

                    digest, _ = get_or_calculate_hash(
                        connection, record
                    )

                    # Reuse successful results for identical files
                    # processed under the same classification policy.
                    cached = connection.execute(
                        """
                        SELECT category, score, reason
                        FROM sensitive_results
                        WHERE sha256 = ?
                        AND policy_key = ?
                        AND category != 'unprocessed'
                        LIMIT 1
                        """,
                        (digest, policy_key),
                    ).fetchone()

                    if cached is not None:

                        result = dict(cached)
                        stats["reused"] += 1

                    else:

                        # Load the model only when inference
                        # is actually required.
                        if classifier is None:

                            classifier = classifier_factory(
                                sensitive_threshold=sensitive_threshold,
                                review_threshold=review_threshold,
                            )

                        stats["inference_calls"] += 1

                        result = classifier.classify_file(path)

                    # Never retain a result if the source changed
                    # during hashing or classification.
                    if inventory_signature(record) != signature:
                        raise OSError(
                            "Source changed during classification"
                        )

            except OSError as error:

                digest = None
                signature = None

                result = {
                    "category": "unprocessed",
                    "score": None,
                    "reason": str(error),
                }

            if result["category"] not in (
                "not_flagged", "sensitive",
                "review", "unprocessed"
            ):
                raise ValueError("Invalid classification result")

            save_result(
                connection,
                record["id"],
                policy_key,
                digest,
                signature,
                result,
            )

            stats["processed"] += 1
            stats[result["category"]] += 1
            pending += 1

            now = time.monotonic()

            if pending >= 100 or now - last_checkpoint >= 5:

                connection.commit()

                pending = 0
                last_checkpoint = now

                if progress is not None:
                    progress(stats)

    except KeyboardInterrupt:

        connection.commit()
        raise

    except Exception:

        # Preserve earlier checkpoints but do not commit
        # an unexpectedly failed processing batch.
        connection.rollback()
        raise

    connection.commit()

    return stats


def main():
    """Command-line interface for local image analysis."""

    parser = argparse.ArgumentParser(
        description="Persistent sensitive-content classification"
    )

    parser.add_argument("scan_ids", type=int, nargs="+")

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

    parser.add_argument(
        "--exclude",
        action="append",
        default=[],
    )

    parser.add_argument(
        "--limit",
        type=int,
        default=None,
        help="Limit analysis to a specified number of images",
    )

    args = parser.parse_args()

    if not DATABASE_PATH.exists():
        parser.error("Inventory database does not exist")

    connection = open_database(DATABASE_PATH)

    def show_progress(stats):

        print(
            f"Processed: {stats['processed']:,} | "
            f"Inference calls: {stats['inference_calls']:,} | "
            f"Reused: {stats['reused']:,} | "
            f"Unprocessed: {stats['unprocessed']:,}",
            flush=True,
        )

    try:

        stats = run_sensitive_analysis(
            connection,
            args.scan_ids,
            sensitive_threshold=args.sensitive_threshold,
            review_threshold=args.review_threshold,
            excluded_directories=args.exclude,
            limit=args.limit,
            progress=show_progress,
        )

        print("\n--- Local Classification Summary ---")

        for name, value in stats.items():

            print(
                f"{name.replace('_', ' ').title()}: {value:,}"
            )

    except KeyboardInterrupt:

        print("\nAnalysis interrupted. Completed results saved.")
        raise SystemExit(130)

    finally:

        connection.close()


if __name__ == "__main__":
    main()
