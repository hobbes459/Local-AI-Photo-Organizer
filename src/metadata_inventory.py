"""Persistent and resumable metadata extraction."""

import argparse
import json
import os

from collections import Counter
from pathlib import Path

from src.database import open_database
from src.hash_inventory import inventory_signature

from src.metadata import (
    extract_metadata_batch,
    normalized_path,
    choose_capture_date,
    identify_media,
    find_exiftool,
    METADATA_VERSION,
    DEFAULT_BATCH_SIZE,
)


DATABASE_PATH = (
    Path(__file__).resolve().parents[1]
    / "database"
    / "inventory.sqlite3"
)


METADATA_SCHEMA = """
CREATE TABLE IF NOT EXISTS media_metadata (
    media_id INTEGER NOT NULL,
    version TEXT NOT NULL,
    source_signature TEXT,
    metadata_json TEXT NOT NULL,
    detected_type TEXT NOT NULL,
    capture_date TEXT,
    date_source TEXT NOT NULL,
    date_confidence TEXT NOT NULL,
    status TEXT NOT NULL,
    processed_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY (media_id, version),
    FOREIGN KEY (media_id) REFERENCES media_files(id)
);

CREATE INDEX IF NOT EXISTS idx_metadata_date
ON media_metadata(capture_date);

CREATE INDEX IF NOT EXISTS idx_metadata_type
ON media_metadata(detected_type);
"""


def initialize_metadata_storage(connection):
    """Create metadata storage tables."""

    connection.executescript(METADATA_SCHEMA)


def save_metadata(
    connection,
    record,
    signature,
    metadata,
    status,
):
    """Persist metadata and the selected capture date."""

    detected_type = identify_media(metadata)

    if status != "completed":
        detected_type = "review"

    date_result = choose_capture_date(
        metadata,
        record["filename"],
        record["modified_timestamp"],
    )

    connection.execute(
        """
        INSERT INTO media_metadata (
            media_id, version, source_signature,
            metadata_json, detected_type,
            capture_date, date_source,
            date_confidence, status
        )
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT(media_id, version) DO UPDATE SET
            source_signature = excluded.source_signature,
            metadata_json = excluded.metadata_json,
            detected_type = excluded.detected_type,
            capture_date = excluded.capture_date,
            date_source = excluded.date_source,
            date_confidence = excluded.date_confidence,
            status = excluded.status,
            processed_at = CURRENT_TIMESTAMP
        """,
        (
            record["id"],
            METADATA_VERSION,
            signature,
            json.dumps(metadata, ensure_ascii=False),
            detected_type,
            date_result["date"],
            date_result["source"],
            date_result["confidence"],
            status,
        ),
    )

    return detected_type


def run_metadata_analysis(
    connection,
    scan_ids,
    excluded_directories=None,
    limit=None,
    batch_size=DEFAULT_BATCH_SIZE,
    progress=None,
):
    """Extract metadata with checkpoints and result reuse."""

    scan_ids = tuple(dict.fromkeys(scan_ids))

    if not scan_ids:
        raise ValueError("At least one scan ID is required")

    if batch_size < 1:
        raise ValueError("Batch size must be positive")

    if limit is not None and limit < 1:
        raise ValueError("Limit must be positive")

    for scan_id in scan_ids:

        row = connection.execute(
            "SELECT status FROM scan_runs WHERE id = ?",
            (scan_id,),
        ).fetchone()

        if row is None or row["status"] != "completed":
            raise ValueError(f"Scan {scan_id} is incomplete")

    executable = find_exiftool()

    initialize_metadata_storage(connection)

    exclusions = [
        Path(os.path.abspath(path))
        for path in (excluded_directories or [])
    ]

    placeholders = ",".join("?" for _ in scan_ids)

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
        ORDER BY media_files.id
    """

    stats = Counter({
        "processed": 0,
        "reused": 0,
        "image": 0,
        "video": 0,
        "non_media": 0,
        "review": 0,
        "errors": 0,
    })

    batch = []

    def process_batch():

        if not batch:
            return

        # Extract all metadata in a single ExifTool call.
        results = extract_metadata_batch(
            [record["path"] for record, signature in batch],
            executable=executable,
        )

        for record, signature in batch:

            metadata = results.get(
                normalized_path(record["path"])
            )

            status = "completed"

            if metadata is None:

                metadata = {
                    "Error": "No metadata returned"
                }

                status = "failed"

            elif metadata.get("Error"):

                status = "failed"

            try:

                if inventory_signature(record) != signature:

                    raise OSError(
                        "File changed during extraction"
                    )

            except OSError as error:

                metadata = {"Error": str(error)}
                status = "failed"

            category = save_metadata(
                connection,
                record,
                signature,
                metadata,
                status,
            )

            stats["processed"] += 1
            stats[category] += 1

            if status == "failed":
                stats["errors"] += 1

        # Preserve completed work after each batch.
        connection.commit()

        batch.clear()

        if progress is not None:
            progress(dict(stats))

    try:

        for record in connection.execute(query, scan_ids):

            path = Path(record["path"])

            if any(
                path == folder or folder in path.parents
                for folder in exclusions
            ):
                continue

            if (
                limit is not None
                and stats["processed"] + len(batch) >= limit
            ):
                break

            try:

                signature = inventory_signature(record)

            except OSError as error:

                save_metadata(
                    connection,
                    record,
                    None,
                    {"Error": str(error)},
                    "failed",
                )

                stats["errors"] += 1
                stats["review"] += 1
                stats["processed"] += 1

                continue

            cached = connection.execute(
                """
                SELECT detected_type, status, source_signature
                FROM media_metadata
                WHERE media_id = ? AND version = ?
                """,
                (record["id"], METADATA_VERSION),
            ).fetchone()

            if (
                cached is not None
                and cached["status"] == "completed"
                and cached["source_signature"] == signature
            ):

                stats["reused"] += 1
                stats[cached["detected_type"]] += 1

                continue

            batch.append((record, signature))

            if len(batch) >= batch_size:
                process_batch()

        process_batch()

    except KeyboardInterrupt:

        connection.commit()
        raise

    except Exception:

        connection.rollback()
        raise

    connection.commit()

    return dict(stats)


def main():

    parser = argparse.ArgumentParser(
        description="Persistent media metadata extraction"
    )

    parser.add_argument("scan_ids", type=int, nargs="+")
    parser.add_argument("--exclude", action="append", default=[])
    parser.add_argument("--limit", type=int, default=None)

    args = parser.parse_args()

    if not DATABASE_PATH.exists():
        parser.error("Inventory database does not exist")

    connection = open_database(DATABASE_PATH)

    def show_progress(stats):

        print(
            f"Processed: {stats['processed']:,} | "
            f"Reused: {stats['reused']:,} | "
            f"Non-media: {stats['non_media']:,} | "
            f"Errors: {stats['errors']:,}",
            flush=True,
        )

    try:

        stats = run_metadata_analysis(
            connection,
            args.scan_ids,
            excluded_directories=args.exclude,
            limit=args.limit,
            progress=show_progress,
        )

        print("\n--- Metadata Summary ---")

        for name, value in stats.items():
            print(f"{name.title()}: {value:,}")

    except KeyboardInterrupt:

        print("\nInterrupted. Completed batches preserved.")
        raise SystemExit(130)

    finally:

        connection.close()


if __name__ == "__main__":
    main()
