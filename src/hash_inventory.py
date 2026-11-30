"""Persistent and resumable exact duplicate analysis."""

import argparse
import json
import os
import stat
import time

from collections import Counter
from pathlib import Path

from src.database import open_database
from src.duplicates import (
    hash_file,
    file_signature,
    candidate_groups,
)


PROJECT_DIRECTORY = Path(__file__).resolve().parents[1]
DATABASE_PATH = PROJECT_DIRECTORY / "database" / "inventory.sqlite3"


HASH_SCHEMA = """
CREATE TABLE IF NOT EXISTS media_hashes (
    media_id INTEGER PRIMARY KEY,
    sha256 TEXT NOT NULL,
    signature TEXT NOT NULL,
    hashed_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    FOREIGN KEY (media_id) REFERENCES media_files(id)
);

CREATE TABLE IF NOT EXISTS hash_errors (
    media_id INTEGER PRIMARY KEY,
    reason TEXT NOT NULL,
    recorded_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    FOREIGN KEY (media_id) REFERENCES media_files(id)
);

CREATE INDEX IF NOT EXISTS idx_media_hash
ON media_hashes(sha256);
"""


def initialize_hash_storage(connection):
    """Create persistent hash storage tables."""

    connection.executescript(HASH_SCHEMA)


def inventory_signature(record):
    """Check whether a file still matches its inventory."""

    info = os.lstat(record["path"])
    attributes = getattr(info, "st_file_attributes", 0)

    if not stat.S_ISREG(info.st_mode) or attributes & 0x400:
        raise OSError("Not a regular, non-reparse file")

    if info.st_size != record["size_bytes"]:
        raise OSError("File size changed since inventory")

    if info.st_mtime != record["modified_timestamp"]:
        raise OSError("File modification time changed since inventory")

    # Include file identity, size and high-resolution timestamps.
    return json.dumps(
        (*file_signature(info), info.st_ctime_ns)
    )


def get_or_calculate_hash(connection, record):
    """Reuse an unchanged file's hash or calculate a new one."""

    signature = inventory_signature(record)

    existing = connection.execute(
        """
        SELECT sha256, signature
        FROM media_hashes
        WHERE media_id = ?
        """,
        (record["id"],),
    ).fetchone()

    if existing and existing["signature"] == signature:
        return existing["sha256"], True

    digest = hash_file(
        record["path"],
        expected_size=record["size_bytes"],
        expected_modified_timestamp=record["modified_timestamp"],
    )

    if inventory_signature(record) != signature:
        raise OSError("File changed during hashing")

    connection.execute(
        """
        INSERT INTO media_hashes (
            media_id, sha256, signature
        )
        VALUES (?, ?, ?)
        ON CONFLICT(media_id) DO UPDATE SET
            sha256 = excluded.sha256,
            signature = excluded.signature,
            hashed_at = CURRENT_TIMESTAMP
        """,
        (record["id"], digest, signature),
    )

    return digest, False


def run_duplicate_analysis(
    connection,
    scan_ids,
    excluded_directories=None,
    progress=None,
):
    """Analyze exact duplicates across completed inventories."""

    initialize_hash_storage(connection)

    scan_ids = tuple(dict.fromkeys(scan_ids))

    if not scan_ids:
        raise ValueError("At least one scan ID is required")

    for scan_id in scan_ids:

        run = connection.execute(
            "SELECT status FROM scan_runs WHERE id = ?",
            (scan_id,),
        ).fetchone()

        if run is None or run["status"] != "completed":
            raise ValueError(
                f"Scan {scan_id} does not exist or is incomplete"
            )

    exclusions = [
        Path(os.path.abspath(path))
        for path in (excluded_directories or [])
    ]

    results = {
        "candidate_files": 0,
        "new_hashes": 0,
        "cached_hashes": 0,
        "errors": 0,
        "duplicate_groups": 0,
        "redundant_files": 0,
        "redundant_bytes": 0,
    }

    pending = 0
    last_checkpoint = time.monotonic()

    try:

        for group in candidate_groups(connection, scan_ids):

            # Apply exclusions to existing inventories without
            # requiring another filesystem scan.
            eligible = []

            for record in group:
                path = Path(record["path"])

                if not any(
                    path == folder or folder in path.parents
                    for folder in exclusions
                ):
                    eligible.append(record)

            if len(eligible) < 2:
                continue

            matches = Counter()

            for record in eligible:

                results["candidate_files"] += 1

                try:

                    digest, reused = get_or_calculate_hash(
                        connection, record
                    )

                    matches[digest] += 1

                    if reused:
                        results["cached_hashes"] += 1
                    else:
                        results["new_hashes"] += 1

                    connection.execute(
                        "DELETE FROM hash_errors WHERE media_id = ?",
                        (record["id"],),
                    )

                except OSError as error:

                    results["errors"] += 1

                    # Do not retain a potentially outdated hash.
                    connection.execute(
                        "DELETE FROM media_hashes WHERE media_id = ?",
                        (record["id"],),
                    )

                    connection.execute(
                        """
                        INSERT INTO hash_errors (media_id, reason)
                        VALUES (?, ?)
                        ON CONFLICT(media_id) DO UPDATE SET
                            reason = excluded.reason,
                            recorded_at = CURRENT_TIMESTAMP
                        """,
                        (record["id"], str(error)),
                    )

                pending += 1

                # Preserve progress every 100 candidates
                # or five seconds, whichever occurs first.
                now = time.monotonic()

                if pending >= 100 or now - last_checkpoint >= 5:

                    connection.commit()

                    pending = 0
                    last_checkpoint = now

                    if progress is not None:
                        progress(results)

            # Calculate potential storage savings.
            for count in matches.values():

                if count > 1:
                    redundant = count - 1

                    results["duplicate_groups"] += 1
                    results["redundant_files"] += redundant
                    results["redundant_bytes"] += (
                        redundant * eligible[0]["size_bytes"]
                    )

    except KeyboardInterrupt:

        connection.commit()
        raise

    connection.commit()

    return results


def main():
    """Command-line interface for duplicate analysis."""

    parser = argparse.ArgumentParser(
        description="Persistent exact duplicate analysis"
    )

    parser.add_argument(
        "scan_ids",
        type=int,
        nargs="+",
    )

    parser.add_argument(
        "--exclude",
        action="append",
        default=[],
    )

    args = parser.parse_args()

    if not DATABASE_PATH.exists():
        parser.error("Inventory database does not exist")

    connection = open_database(DATABASE_PATH)

    def show_progress(results):

        print(
            f"Candidates: {results['candidate_files']:,} | "
            f"New hashes: {results['new_hashes']:,} | "
            f"Cached: {results['cached_hashes']:,} | "
            f"Errors: {results['errors']:,}",
            flush=True,
        )

    try:

        results = run_duplicate_analysis(
            connection,
            args.scan_ids,
            excluded_directories=args.exclude,
            progress=show_progress,
        )

        print("\n--- Exact Duplicate Analysis ---")

        for name, value in results.items():

            if name == "redundant_bytes":
                print(
                    f"Potential storage savings: "
                    f"{value / 1024**3:,.3f} GiB"
                )
            else:
                print(
                    f"{name.replace('_', ' ').title()}: {value:,}"
                )

    except KeyboardInterrupt:

        print("\nAnalysis interrupted. Saved hashes preserved.")
        raise SystemExit(130)

    finally:

        connection.close()


if __name__ == "__main__":
    main()
