"""Local Photo Organizer - Alpha v0.1."""

import argparse
import json
import os
import time
from pathlib import Path

from src.scanner import scan_media
from src.database import (
    open_database,
    start_scan,
    record_media,
    record_issue,
    record_directory,
    finish_scan,
    get_scan_summary,
)


VERSION = "Alpha v0.1"

PROJECT_DIRECTORY = Path(__file__).resolve().parent
DATABASE_PATH = PROJECT_DIRECTORY / "database" / "inventory.sqlite3"


def print_summary(connection, scan_id):
    """Display inventory totals without exposing private filenames."""

    run = connection.execute(
        "SELECT status FROM scan_runs WHERE id = ?",
        (scan_id,),
    ).fetchone()

    if run is None:
        raise ValueError("Scan ID does not exist")

    summary = get_scan_summary(connection, scan_id)

    print("\n--- Scan Summary ---")
    print(f"Scan ID: {scan_id}")
    print(f"Status: {run['status']}")

    total_files = 0
    total_bytes = 0

    for item in summary["media"]:
        count = item["file_count"]
        size = item["total_bytes"]

        total_files += count
        total_bytes += size

        print(f"\n{item['media_type'].title()} files: {count:,}")
        print(f"Storage: {size / 1024**3:,.3f} GiB")

    directory_count = connection.execute(
        """
        SELECT COUNT(*)
        FROM discovered_directories
        WHERE scan_id = ?
        """,
        (scan_id,),
    ).fetchone()[0]

    print(f"\nTotal media files: {total_files:,}")
    print(f"Total storage: {total_bytes / 1024**3:,.3f} GiB")
    print(f"Hidden/system/dot directories: {directory_count:,}")

    for issue in summary["issues"]:
        print(
            f"{issue['issue_type'].title()}: "
            f"{issue['issue_count']:,}"
        )

    print("\nOriginal media files were not modified.")


def run_scan(
    database_path,
    root,
    max_video_bytes,
    exclusions,
    progress=None,
):
    """Coordinate discovery and persistent recordkeeping."""

    root = Path(os.path.abspath(root))

    if not root.is_dir():
        raise ValueError("Source directory does not exist")

    connection = open_database(database_path)

    try:
        scan_id = start_scan(
            connection,
            root,
            json.dumps({
                "max_video_bytes": max_video_bytes,
                "excluded_directories": [
                    str(path) for path in exclusions
                ],
            }),
        )

        media_count = 0
        directory_count = 0
        error_count = 0
        skipped_count = 0
        pending_records = 0
        last_checkpoint = time.monotonic()

        def checkpoint():
            """Periodically preserve progress in the database."""

            nonlocal last_checkpoint, pending_records

            now = time.monotonic()

            if (
                pending_records >= 250
                or now - last_checkpoint >= 5
            ):
                connection.commit()
                pending_records = 0
                last_checkpoint = now

                if progress is not None:

                    progress({
                        "directories": directory_count,
                        "media": media_count,
                        "skipped": skipped_count,
                        "errors": error_count,
                    })

                print(
                    f"Directories: {directory_count:,} | "
                    f"Media: {media_count:,} | "
                    f"Skipped: {skipped_count:,} | "
                    f"Errors: {error_count:,}",
                    flush=True,
                )

        def handle_error(path, reason):
            nonlocal error_count, pending_records

            record_issue(
                connection, scan_id, path, "error", reason
            )

            error_count += 1
            pending_records += 1
            checkpoint()

        def handle_skip(path, reason):
            nonlocal skipped_count, pending_records

            record_issue(
                connection, scan_id, path, "skipped", reason
            )

            skipped_count += 1
            pending_records += 1
            checkpoint()

        def handle_directory(path, attributes):
            nonlocal directory_count, pending_records

            record_directory(
                connection, scan_id, path, attributes
            )

            directory_count += 1
            pending_records += 1
            checkpoint()

        print(f"Starting read-only media scan: {scan_id}")
        print("Press Ctrl+C to interrupt the scan.\n")

        try:
            for media in scan_media(
                root,
                max_video_bytes=max_video_bytes,
                excluded_directories=exclusions,
                on_error=handle_error,
                on_skip=handle_skip,
                on_directory=handle_directory,
            ):
                record_media(connection, scan_id, media)
                media_count += 1
                pending_records += 1
                checkpoint()

            finish_scan(connection, scan_id, "completed")

        except KeyboardInterrupt:
            finish_scan(connection, scan_id, "interrupted")
            print("\nScan interrupted. Inventory preserved.")

        except Exception:
            finish_scan(connection, scan_id, "failed")
            raise

        print_summary(connection, scan_id)

        return scan_id

    finally:
        connection.close()


def main():
    """Provide the command-line interface."""

    parser = argparse.ArgumentParser(
        description=f"Local Photo Organizer - {VERSION}"
    )

    commands = parser.add_subparsers(
        dest="command",
        required=True,
    )

    scan = commands.add_parser(
        "scan",
        help="Perform a read-only media inventory",
    )

    scan.add_argument("root")
    scan.add_argument(
        "--max-video-mib",
        type=int,
        default=1024,
        help="Maximum video size in MiB; 0 means unlimited",
    )
    scan.add_argument(
        "--exclude",
        action="append",
        default=[],
        help="Exclude a directory; may be repeated",
    )

    summary = commands.add_parser(
        "summary",
        help="Display a previous scan summary",
    )
    summary.add_argument("scan_id", type=int)

    hidden = commands.add_parser(
        "hidden",
        help="List hidden and system directory discoveries",
    )
    hidden.add_argument("scan_id", type=int)

    args = parser.parse_args()

    if args.command == "scan":

        if args.max_video_mib < 0:
            parser.error("Video size limit cannot be negative")

        limit = (
            None if args.max_video_mib == 0
            else args.max_video_mib * 1024**2
        )

        exclusions = list(args.exclude)

        root = Path(os.path.abspath(args.root))

        # Avoid scanning our own development environment
        # when performing a complete drive scan.
        if root in PROJECT_DIRECTORY.parents:
            exclusions.append(str(PROJECT_DIRECTORY))

        run_scan(
            DATABASE_PATH,
            root,
            limit,
            exclusions,
        )

        return

    if not DATABASE_PATH.exists():
        parser.error("No inventory database exists yet")

    connection = open_database(DATABASE_PATH)

    try:
        if args.command == "summary":
            print_summary(connection, args.scan_id)

        elif args.command == "hidden":

            rows = connection.execute(
                """
                SELECT path, hidden, system, dot_named
                FROM discovered_directories
                WHERE scan_id = ?
                ORDER BY path
                """,
                (args.scan_id,),
            ).fetchall()

            print(f"Directory discoveries: {len(rows):,}\n")

            for row in rows:
                flags = []

                if row["hidden"]:
                    flags.append("Hidden")
                if row["system"]:
                    flags.append("System")
                if row["dot_named"]:
                    flags.append("Dot-named")

                print(f"[{', '.join(flags)}] {row['path']}")

    finally:
        connection.close()


if __name__ == "__main__":
    main()
