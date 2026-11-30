"""Exact duplicate detection using SHA-256."""

import hashlib
import os
import stat

from collections import defaultdict
from itertools import groupby


# Read files in manageable blocks instead of loading
# entire photographs or videos into RAM.
HASH_BLOCK_SIZE = 1024 * 1024


def file_signature(info):
    """Return filesystem properties used to detect changes."""

    return (
        info.st_dev,
        info.st_ino,
        info.st_size,
        info.st_mtime_ns,
    )


def hash_file(
    path,
    expected_size=None,
    expected_modified_timestamp=None,
):
    """Calculate a SHA-256 hash without modifying the file.

    Reject files that have changed since inventory or
    that appear to change during the hashing operation.
    """

    before = os.lstat(path)

    attributes = getattr(before, "st_file_attributes", 0)

    if not stat.S_ISREG(before.st_mode) or attributes & 0x400:
        raise OSError("Not a regular, non-reparse file")

    if (
        expected_size is not None
        and before.st_size != expected_size
    ):
        raise OSError("File size changed since inventory")

    if (
        expected_modified_timestamp is not None
        and before.st_mtime != expected_modified_timestamp
    ):
        raise OSError("File modification time changed since inventory")

    digest = hashlib.sha256()

    with open(path, "rb") as source:

        opened = os.fstat(source.fileno())

        if file_signature(opened) != file_signature(before):
            raise OSError("File changed before hashing")

        while True:
            block = source.read(HASH_BLOCK_SIZE)

            if not block:
                break

            digest.update(block)

        after = os.fstat(source.fileno())

        if file_signature(after) != file_signature(before):
            raise OSError("File changed during hashing")

    if file_signature(os.lstat(path)) != file_signature(before):
        raise OSError("File changed after hashing")

    return digest.hexdigest()


def candidate_groups(connection, scan_ids):
    """Yield groups of inventoried files with matching sizes.

    Multiple scans can be compared across different drives.
    Unique file sizes do not require duplicate hashing.
    """

    scan_ids = tuple(dict.fromkeys(scan_ids))

    if not scan_ids:
        raise ValueError("At least one scan ID is required")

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
        ORDER BY size_bytes, media_files.id
    """

    rows = connection.execute(query, scan_ids)

    for size, records in groupby(
        rows,
        key=lambda row: row["size_bytes"]
    ):
        group = [dict(record) for record in records]

        if len(group) > 1:
            yield group


def group_exact_duplicates(records, on_error=None):
    """Hash same-size candidates and return duplicate groups."""

    matches = defaultdict(list)

    for record in records:

        try:
            digest = hash_file(
                record["path"],
                expected_size=record["size_bytes"],
                expected_modified_timestamp=record[
                    "modified_timestamp"
                ],
            )

        except OSError as error:

            if on_error is None:
                raise

            on_error(record["path"], str(error))
            continue

        matches[digest].append(record)

    return {
        digest: files
        for digest, files in matches.items()
        if len(files) > 1
    }
