"""Independent read-only verification of a migrated archive."""

import os
import time

from pathlib import PureWindowsPath

from src.duplicates import hash_file
from src.archive_dates import is_archive_dates

from src.destination_preflight import (
    absolute_path,
    reject_reparse_points,
    validate_relative_destination,
)

from src.migration_session import (
    verify_migration_binding,
    MigrationSessionError,
)

from src.migration_execution import (
    load_migration,
    verify_destination_volume,
    verify_source_record,
)


AUDIT_VERSION = "1"


def audit_archive(
    connection,
    session_id,
    progress=None,
):
    """Verify archive contents against the saved manifest.

    Read-only operation. Does not alter migration records,
    original files or destination files.
    """

    started = time.perf_counter()

    session, plan, binding = load_migration(
        connection, session_id
    )

    destination = absolute_path(
        binding["destination"]
    )

    verify_migration_binding(
        binding,
        plan,
        destination,
        binding["source_roots"],
    )

    stats = {
        "planned_copies": 0,
        "verified_copies": 0,
        "missing_copies": 0,
        "size_mismatches": 0,
        "hash_mismatches": 0,
        "unreadable_copies": 0,
        "exact_duplicates": 0,
        "verified_duplicate_references": 0,
        "unverified_duplicate_references": 0,
        "unexpected_files": 0,
        "unsafe_paths": 0,
        "changed_or_unavailable_sources": 0,
        "excluded": 0,
        "pending": 0,
        "verified_bytes": 0,
        "baseline_files": 0,
        "verified_baseline_files": 0,
        "baseline_failures": 0,
        "privacy_conflicts": 0,
    }

    issues = []

    expected = {}
    duplicate_entries = []
    active_entries = []
    verified = {}

    def issue(kind, path, reason):

        issues.append({
            "type": kind,
            "path": str(path),
            "reason": reason,
        })

    incremental = plan.get("incremental")

    baseline = {}

    if incremental is not None:

        stats["privacy_conflicts"] = len(
            incremental["privacy_conflicts"]
        )

        for item in incremental["baseline"]["files"]:

            relative = validate_relative_destination(
                item["destination"]
            )

            key = str(relative).casefold()

            baseline[key] = (relative, item)

        stats["baseline_files"] = len(baseline)

    # Establish the complete expected archive inventory.
    for entry in plan["entries"]:

        action = entry["action"]

        if action == "excluded":

            stats["excluded"] += 1
            continue

        if action == "pending":

            stats["pending"] += 1
            continue

        if action not in ("copy", "exact_duplicate"):

            raise MigrationSessionError(
                "Unknown manifest action"
            )

        relative = validate_relative_destination(
            entry["destination"]
        )

        key = str(relative).casefold()

        active_entries.append(entry)

        if action == "copy":

            if key in expected:

                raise MigrationSessionError(
                    "Conflicting archive destinations"
                )

            expected[key] = (relative, entry)
            stats["planned_copies"] += 1

        else:

            duplicate_entries.append((key, entry))
            stats["exact_duplicates"] += 1

    # Independently hash every expected physical file.
    for index, (key, item) in enumerate(
        expected.items(), start=1
    ):

        relative, entry = item

        target = destination.joinpath(
            *relative.parts
        )

        verify_destination_volume(
            destination, binding
        )

        try:

            reject_reparse_points(target)

            if not target.is_file():

                stats["missing_copies"] += 1

                issue(
                    "missing",
                    target,
                    "Expected archive file unavailable",
                )

                continue

            if target.stat().st_size != entry["size_bytes"]:

                stats["size_mismatches"] += 1

                issue(
                    "size_mismatch",
                    target,
                    "Archive file size differs from manifest",
                )

                continue

            digest = hash_file(
                target,
                expected_size=entry["size_bytes"],
            )

            if digest.lower() != entry["sha256"].lower():

                stats["hash_mismatches"] += 1

                issue(
                    "hash_mismatch",
                    target,
                    "Archive SHA-256 differs from manifest",
                )

                continue

            verified[key] = (
                digest.lower(),
                entry["size_bytes"],
            )

            stats["verified_copies"] += 1
            stats["verified_bytes"] += entry["size_bytes"]

        except (OSError, ValueError) as error:

            stats["unreadable_copies"] += 1

            issue(
                "unreadable",
                target,
                str(error),
            )

        finally:

            if progress is not None:

                progress(
                    index,
                    len(expected),
                    dict(stats),
                )

    # Verify pre-existing archive contents.
    for key, (relative, item) in baseline.items():

        verify_destination_volume(
            destination, binding
        )

        target = destination.joinpath(*relative.parts)

        identity = (
            item["sha256"].lower(),
            item["size_bytes"],
        )

        try:

            reject_reparse_points(target)

            # Reuse hashes calculated during this audit.
            if key in verified:

                if verified[key] != identity:

                    raise OSError(
                        "Existing archive identity mismatch"
                    )

            else:

                digest = hash_file(
                    target,
                    expected_size=item["size_bytes"],
                )

                if digest.lower() != identity[0]:

                    raise OSError(
                        "Existing archive content changed"
                    )

            stats["verified_baseline_files"] += 1

        except (OSError, ValueError) as error:

            stats["baseline_failures"] += 1

            issue(
                "baseline_failure",
                target,
                str(error),
            )

        if progress is not None:

            progress(
                len(expected),
                len(expected),
                dict(stats),
            )

    # Exact duplicates must reference an independently
    # verified physical archive file.
    for key, entry in duplicate_entries:

        identity = (
            entry["sha256"].lower(),
            entry["size_bytes"],
        )

        if verified.get(key) == identity:

            stats["verified_duplicate_references"] += 1

        else:

            stats["unverified_duplicate_references"] += 1

            issue(
                "unverified_duplicate",
                entry["destination"],
                "Duplicate lacks a verified archive copy",
            )

    # Check whether the original inventory records
    # still match their approved source signatures.
    # Do not unnecessarily rehash all original files.
    for entry in active_entries:

        try:

            verify_source_record(
                connection, entry
            )

        except (OSError, ValueError) as error:

            stats[
                "changed_or_unavailable_sources"
            ] += 1

            issue(
                "source_changed_or_unavailable",
                entry["source"],
                str(error),
            )

    # Identify unexpected physical files without
    # following symbolic links or junctions.
    def walk_error(error):

        stats["unsafe_paths"] += 1

        issue(
            "directory_access_error",
            error.filename or destination,
            str(error),
        )

    if destination.is_dir():

        for root, directories, files in os.walk(
            destination,
            followlinks=False,
            onerror=walk_error,
        ):

            from pathlib import Path

            root = Path(root)

            for name in directories[:]:

                directory = root / name

                try:

                    reject_reparse_points(directory)

                except (OSError, ValueError) as error:

                    directories.remove(name)

                    stats["unsafe_paths"] += 1

                    issue(
                        "unsafe_directory",
                        directory,
                        str(error),
                    )

            for name in files:

                path = root / name

                try:

                    reject_reparse_points(path)

                except (OSError, ValueError) as error:

                    stats["unsafe_paths"] += 1

                    issue(
                        "unsafe_file",
                        path,
                        str(error),
                    )

                    continue

                relative = PureWindowsPath(
                    *path.relative_to(destination).parts
                )

                if len(relative.parts) == 1 and is_archive_dates(path):
                    continue

                if (
                    str(relative).casefold() not in expected
                    and str(relative).casefold() not in baseline
                ):

                    stats["unexpected_files"] += 1

                    issue(
                        "unexpected_file",
                        path,
                        "File not listed in migration manifest",
                    )

    verify_destination_volume(
        destination, binding
    )

    integrity_failures = sum(
        stats[name]
        for name in (
            "missing_copies",
            "size_mismatches",
            "hash_mismatches",
            "unreadable_copies",
            "unverified_duplicate_references",
            "unexpected_files",
            "unsafe_paths",
            "baseline_failures",
        )
    )

    if integrity_failures:

        status = "failed"

    elif (
        stats["pending"]
        or stats["privacy_conflicts"]
        or stats["changed_or_unavailable_sources"]
        or session["status"] != "transferred"
    ):

        status = "incomplete"

    else:

        status = "passed"

    return {
        "audit_version": AUDIT_VERSION,
        "session_id": session_id,
        "migration_status": session["status"],
        "audit_status": status,
        "archive_integrity_verified": (
            integrity_failures == 0
        ),
        "summary": stats,
        "issues": issues,
        "elapsed_seconds": round(
            time.perf_counter() - started, 3
        ),
    }
