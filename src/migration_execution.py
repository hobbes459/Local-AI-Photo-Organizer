"""Persistent execution of approved archive migration manifests."""

import json

from pathlib import Path

from src.database_upgrade import allow_multiple_destinations
from src.hash_inventory import inventory_signature
from src.duplicates import hash_file

from src.destination_preflight import (
    absolute_path,
    reject_reparse_points,
    validate_destination,
    validate_relative_destination,
)

from src.migration_session import (
    create_migration_binding,
    verify_migration_binding,
    volume_identity,
    normalized_path,
    MigrationSessionError,
)

from src.transfer_inventory import (
    initialize_transfer_storage,
    transfer_media,
)


EXECUTION_VERSION = "1"


MIGRATION_SCHEMA = """
CREATE TABLE IF NOT EXISTS migration_sessions (
    id INTEGER PRIMARY KEY,
    execution_version TEXT NOT NULL,
    destination TEXT NOT NULL COLLATE NOCASE,
    plan_json TEXT NOT NULL,
    binding_json TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'prepared',
    last_error TEXT,
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
"""


def initialize_migration_storage(connection):
    """Initialize persistent migration session storage."""

    initialize_transfer_storage(connection)

    connection.executescript(MIGRATION_SCHEMA)

    allow_multiple_destinations(
        connection, "migration_sessions"
    )


def prepare_migration(
    connection,
    plan,
    destination_root,
    source_roots,
):
    """Save a validated migration plan without copying files."""

    source_roots = tuple(source_roots)

    binding = create_migration_binding(
        plan,
        destination_root,
        source_roots,
    )

    initialize_migration_storage(connection)

    with connection:

        cursor = connection.execute(
            """
            INSERT INTO migration_sessions (
                execution_version,
                destination,
                plan_json,
                binding_json
            )
            VALUES (?, ?, ?, ?)
            """,
            (
                EXECUTION_VERSION,
                binding["destination"],
                json.dumps(
                    plan,
                    ensure_ascii=False,
                    allow_nan=False,
                ),
                json.dumps(binding),
            ),
        )

        session_id = cursor.lastrowid

    return session_id


def load_migration(connection, session_id):
    """Retrieve the original saved plan and destination binding."""

    row = connection.execute(
        """
        SELECT *
        FROM migration_sessions
        WHERE id = ?
        """,
        (session_id,),
    ).fetchone()

    if row is None:
        raise MigrationSessionError(
            "Migration session not found"
        )

    if row["execution_version"] != EXECUTION_VERSION:
        raise MigrationSessionError(
            "Incompatible migration execution version"
        )

    plan = json.loads(row["plan_json"])
    binding = json.loads(row["binding_json"])

    if row["destination"] != binding["destination"]:
        raise MigrationSessionError(
            "Stored destination mismatch"
        )

    return row, plan, binding


def update_migration_status(
    connection,
    session_id,
    status,
    error=None,
):
    """Persist the current migration state."""

    connection.execute(
        """
        UPDATE migration_sessions
        SET status = ?,
            last_error = ?,
            updated_at = CURRENT_TIMESTAMP
        WHERE id = ?
        """,
        (status, error, session_id),
    )

    connection.commit()


def verify_destination_volume(destination, binding):
    """Reject an unexpected destination volume."""

    reject_reparse_points(destination)

    if volume_identity(destination) != binding[
        "destination_volume"
    ]:

        raise MigrationSessionError(
            "Destination volume changed"
        )


def verify_source_record(connection, entry):
    """Confirm the source still matches the approved inventory."""

    record = connection.execute(
        """
        SELECT *
        FROM media_files
        WHERE id = ?
        """,
        (entry["media_id"],),
    ).fetchone()

    if record is None:
        raise MigrationSessionError(
            "Source inventory record missing"
        )

    if normalized_path(record["path"]) != normalized_path(
        entry["source"]
    ):
        raise MigrationSessionError(
            "Source path changed"
        )

    if record["size_bytes"] != entry["size_bytes"]:
        raise MigrationSessionError(
            "Source inventory size changed"
        )

    reject_reparse_points(
        absolute_path(record["path"])
    )

    signature = inventory_signature(record)

    if (
        not entry.get("source_signature")
        or signature != entry["source_signature"]
    ):
        raise MigrationSessionError(
            "Source changed after archive planning"
        )

    return record


def execute_migration(
    connection,
    session_id,
    progress=None,
):
    """Execute or resume a previously prepared migration.

    The caller must obtain explicit owner approval before
    invoking this function on production media.

    Only one migration process may operate on a destination.
    """

    row, plan, binding = load_migration(
        connection, session_id
    )

    destination = absolute_path(
        binding["destination"]
    )

    source_roots = binding["source_roots"]

    # Verify the saved plan once before execution.
    # Avoid recalculating its complete hash for every file.
    verify_migration_binding(
        binding,
        plan,
        destination,
        source_roots,
    )

    if row["status"] == "prepared":

        # Repeat capacity and empty-directory checks
        # immediately before the first execution.
        validate_destination(
            plan,
            destination,
            source_roots,
        )

    elif row["status"] not in (
        "running",
        "interrupted",
        "failed",
        "transferred",
    ):

        raise MigrationSessionError(
            "Invalid migration session state"
        )

    stats = {
        "session_id": session_id,
        "planned_copies": plan["summary"]["copy"],
        "new_copies": 0,
        "reused_copies": 0,
        "verified_copies": 0,
        "exact_duplicates": plan["summary"][
            "exact_duplicate"
        ],
        "excluded": plan["summary"]["excluded"],
        "pending": plan["summary"]["pending"],
    }

    update_migration_status(
        connection,
        session_id,
        "running",
    )

    try:

        for entry in plan["entries"]:

            if entry["action"] != "copy":
                continue

            verify_destination_volume(
                destination,
                binding,
            )

            record = verify_source_record(
                connection, entry
            )

            relative = validate_relative_destination(
                entry["destination"]
            )

            target = destination.joinpath(
                *relative.parts
            )

            # Prevent following existing junctions or
            # symbolic links outside the archive.
            reject_reparse_points(target)

            target.parent.mkdir(
                parents=True,
                exist_ok=True,
            )

            reject_reparse_points(target)

            verify_destination_volume(
                destination,
                binding,
            )

            if entry.get("already_archived") is True:

                if "incremental" not in plan:

                    raise MigrationSessionError(
                        "Unexpected existing archive reference"
                    )

                if not target.is_file():

                    raise MigrationSessionError(
                        "Previously archived file is missing"
                    )

                source_digest = hash_file(
                    record["path"],
                    expected_size=entry["size_bytes"],
                    expected_modified_timestamp=record[
                        "modified_timestamp"
                    ],
                )

                target_digest = hash_file(
                    target,
                    expected_size=entry["size_bytes"],
                )

                if (
                    source_digest.lower()
                        != entry["sha256"].lower()
                    or target_digest.lower()
                        != entry["sha256"].lower()
                ):

                    raise MigrationSessionError(
                        "Previously archived content changed"
                    )

                result = {
                    "verified": True,
                    "sha256": entry["sha256"],
                    "destination_path": str(target),
                    "reused": True,
                }

            else:

                result = transfer_media(
                    connection,
                    record,
                    target,
                    expected_sha256=entry["sha256"],
                )

            if (
                not result.get("verified")
                or result["sha256"] != entry["sha256"]
                or normalized_path(
                    result["destination_path"]
                ) != normalized_path(target)
            ):

                raise MigrationSessionError(
                    "Unexpected verified transfer result"
                )

            verify_destination_volume(
                destination,
                binding,
            )

            if result.get("reused"):

                stats["reused_copies"] += 1

            else:

                stats["new_copies"] += 1

            stats["verified_copies"] += 1

            if progress is not None:
                progress(dict(stats))

        if (
            stats["verified_copies"]
            != stats["planned_copies"]
        ):

            raise MigrationSessionError(
                "Incomplete transfer count"
            )

        update_migration_status(
            connection,
            session_id,
            "transferred",
        )

    except KeyboardInterrupt:

        update_migration_status(
            connection,
            session_id,
            "interrupted",
        )

        raise

    except Exception as error:

        update_migration_status(
            connection,
            session_id,
            "failed",
            error=str(error),
        )

        raise

    return stats
