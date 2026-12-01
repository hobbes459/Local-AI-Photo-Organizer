"""Automatic discovery-to-archive workflow."""

import json
import os
import shutil

from contextlib import contextmanager
from pathlib import Path

from main import run_scan
from src.database import open_database, get_scan_summary
from src.database_upgrade import allow_multiple_destinations
from src.incremental_archive import build_incremental_plan

from src.processing_pipeline import run_processing_pipeline
from src.archive_inventory import plan_from_inventory
from src.archive_audit import audit_archive
from src.archive_dates import write_archive_dates

from src.destination_preflight import (
    absolute_path,
    paths_overlap,
    reject_reparse_points,
    validate_relative_destination,
    volume_information,
    MINIMUM_FREE_RESERVE,
    FAT32_MAX_FILE_SIZE,
    SUPPORTED_FILESYSTEMS,
)

from src.migration_session import (
    normalized_path,
    manifest_fingerprint,
    volume_identity,
    verify_migration_binding,
)

from src.migration_execution import (
    initialize_migration_storage,
    prepare_migration,
    execute_migration,
    load_migration,
)


PROJECT_DIRECTORY = Path(__file__).resolve().parents[1]

DATABASE_PATH = (
    PROJECT_DIRECTORY / "database" / "inventory.sqlite3"
)

WORKFLOW_VERSION = "1"

WORKFLOW_SCHEMA = """
CREATE TABLE IF NOT EXISTS archive_workflow_jobs (
    id INTEGER PRIMARY KEY,
    destination TEXT NOT NULL COLLATE NOCASE,
    settings_json TEXT NOT NULL,
    stage TEXT NOT NULL DEFAULT 'discovery',
    scan_id INTEGER,
    plan_json TEXT,
    session_id INTEGER,
    result_json TEXT,
    last_error TEXT,
    updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
"""


@contextmanager
def workflow_lock(directory):
    """Prevent simultaneous operations on one inventory."""

    import msvcrt

    path = Path(directory) / "workflow.lock"

    reject_reparse_points(path)

    with path.open("a+b") as handle:

        if handle.seek(0, os.SEEK_END) == 0:
            handle.write(b"\0")
            handle.flush()

        handle.seek(0)

        try:
            msvcrt.locking(
                handle.fileno(), msvcrt.LK_NBLCK, 1
            )

        except OSError as error:
            raise RuntimeError(
                "Another archive operation is active"
            ) from error

        try:
            yield

        finally:
            handle.seek(0)
            msvcrt.locking(
                handle.fileno(), msvcrt.LK_UNLCK, 1
            )


def save_job(connection, job_id, **fields):
    """Persist a workflow checkpoint."""

    permitted = {
        "stage",
        "scan_id",
        "scan_ids_json",
        "plan_json",
        "session_id",
        "result_json",
        "last_error",
    }

    if not fields or not set(fields).issubset(permitted):
        raise ValueError("Invalid workflow update")

    assignments = ", ".join(
        f"{name} = ?" for name in fields
    )

    connection.execute(
        f"""
        UPDATE archive_workflow_jobs
        SET {assignments},
            updated_at = CURRENT_TIMESTAMP
        WHERE id = ?
        """,
        (*fields.values(), job_id),
    )

    connection.commit()


def build_settings(
    source,
    destination,
    max_video_mib,
    exclusions,
    min_other_photos=1,
):
    """Validate one or more sources and bind their volumes."""

    if isinstance(source, (str, os.PathLike)):
        source = [source]

    roots = sorted({
        normalized_path(value)
        for value in source
    })

    if not roots:
        raise ValueError("At least one source is required")

    sources = [absolute_path(root) for root in roots]

    destination = absolute_path(destination)

    if not destination.parent.is_dir():
        raise ValueError("Destination parent unavailable")

    reject_reparse_points(destination)

    if paths_overlap(destination, PROJECT_DIRECTORY):
        raise ValueError(
            "Archive cannot use the application directory"
        )

    if type(min_other_photos) is not int or not 1 <= min_other_photos <= 100:
        raise ValueError("Minimum other photos must be a whole number from 1 to 100")

    if max_video_mib < 0:
        raise ValueError("Invalid maximum video size")

    excluded = sorted({
        normalized_path(value)
        for value in (
            *exclusions,
            PROJECT_DIRECTORY,
            destination,
        )
    })

    source_volumes = {}

    for index, root in enumerate(sources):

        if not root.is_dir():
            raise ValueError("Source directory unavailable")

        reject_reparse_points(root)

        if paths_overlap(root, destination):
            raise ValueError(
                "Source and destination overlap"
            )

        if (
            root == PROJECT_DIRECTORY
            or PROJECT_DIRECTORY in root.parents
        ):
            raise ValueError(
                "Cannot archive the application directory"
            )

        for other in sources[index + 1:]:

            if paths_overlap(root, other):
                raise ValueError(
                    "Selected source directories overlap"
                )

        for value in excluded:

            folder = Path(value)

            if folder == root or folder in root.parents:
                raise ValueError(
                    "An exclusion contains an entire source"
                )

        source_volumes[str(root)] = volume_identity(root)

    # Preserve the existing single-source settings format.
    settings = {
        "version": WORKFLOW_VERSION,
        "source": str(sources[0]),
        "destination": normalized_path(destination),
        "source_volume": source_volumes[str(sources[0])],
        "destination_volume": volume_identity(destination),
        "max_video_mib": max_video_mib,
        "exclusions": excluded,
    }

    if min_other_photos != 1:
        settings["min_other_photos"] = min_other_photos

    if len(sources) > 1:

        settings["sources"] = [
            str(root) for root in sources
        ]

        settings["source_volumes"] = source_volumes

    return settings


def verify_volumes(settings):
    """Verify every selected source and destination volume."""

    volumes = settings.get(
        "source_volumes",
        {settings["source"]: settings["source_volume"]},
    )

    for value, expected in volumes.items():

        path = Path(value)

        reject_reparse_points(path)

        if not path.is_dir():
            raise RuntimeError("Source unavailable")

        if volume_identity(path) != expected:
            raise RuntimeError("Source volume changed")

    destination = Path(settings["destination"])

    reject_reparse_points(destination)

    if volume_identity(destination) != settings[
        "destination_volume"
    ]:
        raise RuntimeError("Destination volume changed")


def check_remaining_capacity(plan, destination):
    """Check storage before starting or resuming copying."""

    destination = Path(destination)

    volume = volume_information(destination.parent)

    filesystem = volume["filesystem"]
    unit = volume["allocation_unit"]

    if filesystem not in SUPPORTED_FILESYSTEMS or unit <= 0:
        raise RuntimeError("Unsupported destination volume")

    required = 0

    for entry in plan["entries"]:

        if entry["action"] != "copy":
            continue

        relative = validate_relative_destination(
            entry["destination"]
        )

        target = destination.joinpath(*relative.parts)

        reject_reparse_points(target)

        size = entry["size_bytes"]

        if os.path.lexists(target):

            if (
                not target.is_file()
                or target.stat().st_size != size
            ):

                raise RuntimeError(
                    "Existing archive file conflict"
                )

            # Existing transfer engine independently
            # validates ownership and content hashes.
            continue

        if (
            filesystem == "FAT32"
            and size > FAT32_MAX_FILE_SIZE
        ):
            raise RuntimeError("FAT32 file size exceeded")

        required += ((size + unit - 1) // unit) * unit

    reserve = max(
        MINIMUM_FREE_RESERVE,
        required // 100,
    )

    available = shutil.disk_usage(
        destination.parent
    ).free

    if available < required + reserve:
        raise RuntimeError(
            "Insufficient remaining destination capacity"
        )


def run_archive_workflow(
    source,
    destination,
    database_path=DATABASE_PATH,
    max_video_mib=1024,
    exclusions=(),
    progress=None,
    new_pass=False,
    min_other_photos=1,
):
    """Automatically discover, analyze, copy and audit media.

    Calling this function authorizes copying.
    Original media is never deleted or moved.
    """

    settings = build_settings(
        source, destination, max_video_mib, exclusions, min_other_photos
    )

    database_path = Path(database_path).resolve()

    sources = [
        Path(value)
        for value in settings.get(
            "sources", [settings["source"]]
        )
    ]
    destination = Path(settings["destination"])

    if (
        database_path == destination
        or destination in database_path.parents
    ):
        raise ValueError(
            "Inventory cannot reside inside the archive"
        )

    def notify(stage, details=None):

        if progress is not None:
            progress(stage, details or {})

    with workflow_lock(database_path.parent):

        connection = open_database(database_path)

        try:

            connection.executescript(WORKFLOW_SCHEMA)

            allow_multiple_destinations(
                connection, "archive_workflow_jobs"
            )

            columns = {
                row[1]
                for row in connection.execute(
                    "PRAGMA table_info(archive_workflow_jobs)"
                )
            }

            if "scan_ids_json" not in columns:

                connection.execute(
                    """
                    ALTER TABLE archive_workflow_jobs
                    ADD COLUMN scan_ids_json TEXT
                    """
                )

                connection.commit()

            initialize_migration_storage(connection)

            job = connection.execute(
                """
                SELECT *
                FROM archive_workflow_jobs
                WHERE destination = ?
                AND stage != 'superseded'
                ORDER BY id DESC
                LIMIT 1
                """,
                (settings["destination"],),
            ).fetchone()

            previous = connection.execute(
                """
                SELECT *
                FROM archive_workflow_jobs
                WHERE destination = ?
                AND result_json IS NOT NULL
                ORDER BY id DESC
                LIMIT 1
                """,
                (settings["destination"],),
            ).fetchone()

            def completed_safely(row):

                if row is None or row["result_json"] is None:
                    return False

                report = json.loads(row["result_json"])

                return (
                    report["status"] in ("passed", "incomplete")
                    and report["audit"][
                        "archive_integrity_verified"
                    ]
                )

            create_new = job is None
            supersede = None

            if job is not None:

                saved_settings = json.loads(
                    job["settings_json"]
                )

                same_settings = saved_settings == settings

                if job["result_json"] is not None:

                    if completed_safely(job):

                        if same_settings and not new_pass:

                            verify_volumes(settings)

                            return json.loads(job["result_json"])

                        create_new = True

                    elif same_settings:

                        save_job(
                            connection, job["id"],
                            result_json=None,
                            stage="audit",
                        )

                    else:

                        raise RuntimeError(
                            "Resolve the previous failed audit first"
                        )

                elif not same_settings:

                    if (
                        job["session_id"] is None
                        and job["plan_json"] is None
                    ):

                        supersede = job["id"]
                        create_new = True

                    else:

                        raise RuntimeError(
                            "Resume unfinished migration "
                            "with its original settings"
                        )

            if create_new:

                incremental = completed_safely(previous)

                if incremental:

                    earlier_settings = json.loads(
                        previous["settings_json"]
                    )

                    if earlier_settings["destination_volume"] != settings[
                        "destination_volume"
                    ]:

                        raise RuntimeError(
                            "Previous archive volume differs"
                        )

                if destination.exists():

                    if not destination.is_dir():

                        raise RuntimeError(
                            "Destination is not a directory"
                        )

                    if (
                        not incremental
                        and next(destination.iterdir(), None)
                            is not None
                    ):

                        raise RuntimeError(
                            "New archive directory must be empty"
                        )

                with connection:

                    if supersede is not None:

                        connection.execute(
                            """
                            UPDATE archive_workflow_jobs
                            SET stage = 'superseded',
                                updated_at = CURRENT_TIMESTAMP
                            WHERE id = ?
                            """,
                            (supersede,),
                        )

                    cursor = connection.execute(
                        """
                        INSERT INTO archive_workflow_jobs (
                            destination, settings_json
                        )
                        VALUES (?, ?)
                        """,
                        (
                            settings["destination"],
                            json.dumps(settings),
                        ),
                    )

                    job_id = cursor.lastrowid

            else:

                job_id = job["id"]

            def current_job():

                return connection.execute(
                    """
                    SELECT *
                    FROM archive_workflow_jobs
                    WHERE id = ?
                    """,
                    (job_id,),
                ).fetchone()

            try:

                verify_volumes(settings)

                job = current_job()

                # Stage 1: discover every selected source.
                scan_ids = json.loads(
                    job["scan_ids_json"] or "[]"
                )

                # Preserve compatibility with existing jobs.
                if not scan_ids and job["scan_id"] is not None:
                    scan_ids = [job["scan_id"]]

                if len(scan_ids) > len(sources):
                    raise RuntimeError(
                        "Invalid source discovery checkpoints"
                    )

                for saved_id in scan_ids:

                    saved_scan = connection.execute(
                        """
                        SELECT status FROM scan_runs
                        WHERE id = ?
                        """,
                        (saved_id,),
                    ).fetchone()

                    if (
                        saved_scan is None
                        or saved_scan["status"] != "completed"
                    ):
                        raise RuntimeError(
                            "Saved source scan is incomplete"
                        )

                for index in range(len(scan_ids), len(sources)):

                    verify_volumes(settings)

                    save_job(
                        connection, job_id,
                        stage="discovery",
                        last_error=None,
                    )

                    notify("discovery", {
                        "source_number": index + 1,
                        "source_count": len(sources),
                    })

                    video_limit = (
                        None if max_video_mib == 0
                        else max_video_mib * 1024**2
                    )

                    completed_id = run_scan(
                        database_path,
                        sources[index],
                        video_limit,
                        settings["exclusions"],
                        progress=lambda stats:
                            notify("discovery", {
                                "source_number": index + 1,
                                "source_count": len(sources),
                                **stats,
                            }),
                    )

                    row = connection.execute(
                        """
                        SELECT status FROM scan_runs
                        WHERE id = ?
                        """,
                        (completed_id,),
                    ).fetchone()

                    if row is None:
                        raise RuntimeError("Scan record missing")

                    if row["status"] == "interrupted":
                        raise KeyboardInterrupt()

                    if row["status"] != "completed":
                        raise RuntimeError("Scan incomplete")

                    verify_volumes(settings)

                    scan_ids.append(completed_id)

                    save_job(
                        connection, job_id,
                        scan_id=scan_ids[0],
                        scan_ids_json=json.dumps(scan_ids),
                    )

                scan_id = scan_ids[0]

                job = current_job()

                # Stages 2 and 3: analysis and internal planning.
                if job["plan_json"] is None:

                    save_job(
                        connection, job_id,
                        stage="analysis",
                        last_error=None,
                    )

                    notify("analysis")

                    analysis = run_processing_pipeline(
                        connection,
                        scan_ids,
                        excluded_directories=settings[
                            "exclusions"
                        ],
                        progress=lambda name, state, stats:
                            notify(name, {
                                "state": state,
                                **stats,
                            }),
                    )

                    verify_volumes(settings)

                    save_job(
                        connection, job_id,
                        stage="planning",
                    )

                    notify("planning")

                    earlier = connection.execute(
                        """
                        SELECT *
                        FROM archive_workflow_jobs
                        WHERE destination = ?
                        AND id < ?
                        AND result_json IS NOT NULL
                        ORDER BY id DESC
                        LIMIT 1
                        """,
                        (settings["destination"], job_id),
                    ).fetchone()

                    person_numbers = (
                        json.loads(earlier["plan_json"]).get("person_numbers")
                        if completed_safely(earlier) and earlier["plan_json"]
                        else None
                    )

                    plan = plan_from_inventory(
                        connection,
                        scan_ids,
                        visual_run_id=analysis["stages"][
                            "visual_duplicates"
                        ]["run_id"],
                        person_run_id=analysis["stages"][
                            "person_groups"
                        ]["run_id"],
                        min_other_photos=min_other_photos,
                        person_numbers=person_numbers,
                        excluded_directories=settings[
                            "exclusions"
                        ],
                    )

                    plan["workflow_job_id"] = job_id

                    if completed_safely(earlier):

                        notify("incremental_inventory")

                        reserved_paths = []

                        for transfer in connection.execute(
                            "SELECT destination_path FROM media_transfers"
                        ):

                            try:

                                relative = Path(
                                    transfer["destination_path"]
                                ).relative_to(destination)

                            except ValueError:

                                continue

                            reserved_paths.append(str(relative))

                        plan = build_incremental_plan(
                            plan,
                            destination,
                            progress=lambda stats:
                                notify("incremental_inventory", stats),
                            reserved_paths=reserved_paths,
                        )

                    save_job(
                        connection, job_id,
                        plan_json=json.dumps(
                            plan,
                            ensure_ascii=False,
                            allow_nan=False,
                        ),
                    )

                else:
                    plan = json.loads(job["plan_json"])

                verify_volumes(settings)

                job = current_job()

                # Stage 4: automatic migration preparation.
                session_id = job["session_id"]

                if session_id is None:

                    save_job(
                        connection, job_id,
                        stage="preflight",
                    )

                    notify("preflight", plan["summary"])

                    # Recover a session committed immediately
                    # before an unexpected interruption.
                    existing = connection.execute(
                        """
                        SELECT id
                        FROM migration_sessions
                        WHERE destination = ?
                        AND plan_json = ?
                        ORDER BY id DESC
                        LIMIT 1
                        """,
                        (
                            settings["destination"],
                            json.dumps(
                                plan,
                                ensure_ascii=False,
                                allow_nan=False,
                            ),
                        ),
                    ).fetchone()

                    if existing is not None:

                        session_id = existing["id"]

                        _, saved_plan, binding = load_migration(
                            connection, session_id
                        )

                        if (
                            manifest_fingerprint(saved_plan)
                            != manifest_fingerprint(plan)
                        ):
                            raise RuntimeError(
                                "Existing migration plan differs"
                            )

                        verify_migration_binding(
                            binding,
                            plan,
                            destination,
                            sources,
                        )

                    else:

                        session_id = prepare_migration(
                            connection,
                            plan,
                            destination,
                            sources,
                        )

                    save_job(
                        connection, job_id,
                        session_id=session_id,
                    )

                # Stage 5: verified copying and recovery.
                verify_volumes(settings)

                session, saved_plan, binding = load_migration(
                    connection, session_id
                )

                if (
                    manifest_fingerprint(saved_plan)
                    != manifest_fingerprint(plan)
                ):
                    raise RuntimeError(
                        "Saved workflow and session plans differ"
                    )

                verify_migration_binding(
                    binding,
                    plan,
                    destination,
                    sources,
                )

                if session["status"] != "transferred":

                    check_remaining_capacity(
                        plan, destination
                    )

                    save_job(
                        connection, job_id,
                        stage="copying",
                        last_error=None,
                    )

                    notify("copying")

                    execute_migration(
                        connection,
                        session_id,
                        progress=lambda stats:
                            notify("copying", stats),
                    )

                # Stage 6: final independent verification.
                verify_volumes(settings)

                save_job(
                    connection, job_id,
                    stage="audit",
                )

                notify("audit")

                audit = audit_archive(
                    connection,
                    session_id,
                    progress=lambda done, total, stats:
                        notify("audit", {
                            "completed": done,
                            "total": total,
                        }),
                )

                verify_volumes(settings)

                discovery_issues = {}

                for completed_id in scan_ids:

                    scan_summary = get_scan_summary(
                        connection, completed_id
                    )

                    for row in scan_summary["issues"]:

                        name = row["issue_type"]

                        discovery_issues[name] = (
                            discovery_issues.get(name, 0)
                            + row["issue_count"]
                        )

                outcome = audit["audit_status"]

                if (
                    outcome == "passed"
                    and discovery_issues.get("error", 0)
                ):
                    outcome = "incomplete"

                if audit["archive_integrity_verified"] and plan.get("planner_version") in ("2", "3"):
                    write_archive_dates(destination, plan["entries"])

                result = {
                    "job_id": job_id,
                    "scan_id": scan_id,
                    "scan_ids": scan_ids,
                    "session_id": session_id,
                    "status": outcome,
                    "archive_summary": plan["summary"],
                    "discovery_issues": discovery_issues,
                    "audit": audit,
                }

                save_job(
                    connection, job_id,
                    stage=outcome,
                    result_json=json.dumps(result),
                    last_error=None,
                )

                notify("finished", {
                    "status": outcome,
                    **plan["summary"],
                })

                return result

            except KeyboardInterrupt:

                save_job(
                    connection, job_id,
                    stage="interrupted",
                )

                raise

            except Exception as error:

                save_job(
                    connection, job_id,
                    stage="failed",
                    last_error=str(error),
                )

                raise

        finally:
            connection.close()
