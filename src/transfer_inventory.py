"""Persistent, recoverable and independently verified transfers."""

import os

from pathlib import Path

from src.duplicates import hash_file
from src.file_transfer import verified_copy


TRANSFER_SCHEMA = """
CREATE TABLE IF NOT EXISTS media_transfers (
    id INTEGER PRIMARY KEY,
    media_id INTEGER NOT NULL,
    destination_path TEXT NOT NULL COLLATE NOCASE UNIQUE,
    sha256 TEXT,
    status TEXT NOT NULL DEFAULT 'pending',
    error_message TEXT,
    updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    FOREIGN KEY (media_id) REFERENCES media_files(id)
);

CREATE INDEX IF NOT EXISTS idx_transfer_media
ON media_transfers(media_id);

CREATE INDEX IF NOT EXISTS idx_transfer_status
ON media_transfers(status);
"""


def initialize_transfer_storage(connection):
    """Create persistent transfer tracking tables."""

    connection.executescript(TRANSFER_SCHEMA)


def update_transfer(
    connection,
    transfer_id,
    status,
    digest=None,
    error=None,
):
    """Persist the current transfer state."""

    connection.execute(
        """
        UPDATE media_transfers
        SET status = ?,
            sha256 = COALESCE(?, sha256),
            error_message = ?,
            updated_at = CURRENT_TIMESTAMP
        WHERE id = ?
        """,
        (status, digest, error, transfer_id),
    )

    connection.commit()


def transfer_media(
    connection,
    record,
    destination_path,
    expected_sha256=None,
):
    """Copy an inventoried file to a predetermined destination.

    Persist the intended destination before copying.
    Recover previously completed copies without duplication.
    Never overwrite existing destination files.
    """

    initialize_transfer_storage(connection)

    source = Path(record["path"])

    requested = Path(destination_path).absolute()

    parent = requested.parent.resolve(strict=True)
    target = parent / requested.name

    if not parent.is_dir():
        raise ValueError("Destination parent is not a directory")

    if source.parent.resolve() == parent:
        raise ValueError(
            "Source and destination directories are identical"
        )

    existing = connection.execute(
        """
        SELECT *
        FROM media_transfers
        WHERE destination_path = ?
        """,
        (str(target),),
    ).fetchone()

    if existing is not None:

        if existing["media_id"] != record["id"]:
            raise FileExistsError(
                "Destination assigned to another media record"
            )

        transfer_id = existing["id"]

        if (
            expected_sha256 is not None
            and existing["sha256"] is not None
            and expected_sha256 != existing["sha256"]
        ):
            raise OSError(
                "Expected hash conflicts with transfer history"
            )

        expected_sha256 = (
            expected_sha256 or existing["sha256"]
        )

    else:

        # Never adopt an unrelated existing destination file.
        if os.path.lexists(target):
            raise FileExistsError(
                "Untracked destination file already exists"
            )

        cursor = connection.execute(
            """
            INSERT INTO media_transfers (
                media_id, destination_path, sha256, status
            )
            VALUES (?, ?, ?, 'pending')
            """,
            (
                record["id"],
                str(target),
                expected_sha256,
            ),
        )

        transfer_id = cursor.lastrowid

        # Save the transfer plan before touching the destination.
        connection.commit()

    update_transfer(
        connection,
        transfer_id,
        "pending",
        expected_sha256,
    )

    try:

        if os.path.lexists(target):

            # An existing tracked destination may be a copy
            # completed immediately before an interruption.
            source_hash = hash_file(
                source,
                expected_size=record["size_bytes"],
                expected_modified_timestamp=record[
                    "modified_timestamp"
                ],
            )

            if (
                expected_sha256 is not None
                and source_hash != expected_sha256
            ):
                raise OSError(
                    "Original file hash no longer matches"
                )

            destination_hash = hash_file(
                target,
                expected_size=record["size_bytes"],
            )

            if source_hash != destination_hash:
                raise OSError(
                    "Existing destination hash mismatch"
                )

            result = {
                "source_path": str(source),
                "destination_path": str(target),
                "size_bytes": record["size_bytes"],
                "sha256": source_hash,
                "verified": True,
                "reused": True,
            }

        else:

            # Perform a new independently verified transfer.
            result = verified_copy(
                source,
                parent,
                expected_size=record["size_bytes"],
                expected_modified_timestamp=record[
                    "modified_timestamp"
                ],
                expected_sha256=expected_sha256,
                destination_filename=target.name,
            )

            result["reused"] = False

        update_transfer(
            connection,
            transfer_id,
            "verified",
            result["sha256"],
        )

        return result

    except Exception as error:

        update_transfer(
            connection,
            transfer_id,
            "failed",
            error=str(error),
        )

        raise
