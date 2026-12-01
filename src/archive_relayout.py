"""Flatten an existing organizer archive using its completed manifest."""

import argparse
import json
import os
import re
import sqlite3
from collections import Counter, defaultdict
from pathlib import Path, PureWindowsPath

from src.archive_dates import DATE_INDEX_NAME, is_archive_dates, write_archive_dates
from src.archive_planner import reserve_destination
from src.archive_workflow import DATABASE_PATH, workflow_lock
from src.destination_preflight import reject_reparse_points, validate_relative_destination
from src.metadata_inventory import METADATA_VERSION
from src.migration_session import manifest_fingerprint, normalized_path, volume_identity


LEGACY_PERSON = re.compile(r"Suggested Person ([0-9a-f]{16})-(\d+)")
YEAR = re.compile(r"\d{4}")
MONTH = re.compile(r"0[1-9]|1[0-2]")


def flat_parent(relative):
    parts = list(relative.parts[:-1])
    if parts[-1:] == ["Unknown Date"]:
        parts.pop()
    elif len(parts) >= 3 and YEAR.fullmatch(parts[-2]) and MONTH.fullmatch(parts[-1]):
        del parts[-2:]
        if parts[-1:] == ["Estimated Date"]:
            parts.pop()
    return parts


def local_path(root, relative):
    path = root.joinpath(*validate_relative_destination(relative).parts)
    reject_reparse_points(path)
    return path


def file_identity(path):
    info = path.stat()
    if not path.is_file():
        raise ValueError(f"Expected a regular file: {path}")
    return [info.st_ino, info.st_size, info.st_mtime_ns]


def get_job(connection, root):
    job = connection.execute(
        """SELECT * FROM archive_workflow_jobs WHERE destination = ?
           ORDER BY id DESC LIMIT 1""",
        (normalized_path(root),),
    ).fetchone()
    if job is None or job["stage"] != "passed":
        raise ValueError("The latest archive job must have passed its audit.")
    result = json.loads(job["result_json"])
    if not result["audit"]["archive_integrity_verified"]:
        raise ValueError("The saved archive audit did not verify its integrity.")
    session = connection.execute(
        "SELECT * FROM migration_sessions WHERE id = ?", (job["session_id"],)
    ).fetchone()
    if session is None or session["status"] != "transferred":
        raise ValueError("The migration session is unavailable or unfinished.")
    plan = json.loads(job["plan_json"])
    binding = json.loads(session["binding_json"])
    if (
        plan != json.loads(session["plan_json"])
        or manifest_fingerprint(plan) != binding["manifest_sha256"]
        or volume_identity(root) != binding["destination_volume"]
    ):
        raise ValueError("The saved manifest or destination volume differs.")
    return job, session, plan, binding


def make_journal(connection, root, job, plan, minimum):
    if plan.get("planner_version") != "1" or plan.get("incremental"):
        raise ValueError("This script requires a completed first-pass archive with the original date layout.")
    if (root / DATE_INDEX_NAME).exists():
        raise ValueError("The archive already has a root date index.")

    copies = {entry["destination"]: entry for entry in plan["entries"] if entry["action"] == "copy"}
    if not copies or len(copies) != plan["summary"]["copy"]:
        raise ValueError("The manifest copy count is inconsistent.")

    members = defaultdict(set)
    for row in connection.execute(
        """SELECT anchor_sha256, anchor_face_index, sha256 FROM person_group_members
           WHERE run_id = ? AND status IN ('new_group', 'matched')""",
        (plan["person_run_id"],),
    ):
        members[(row["anchor_sha256"], row["anchor_face_index"])].add(row["sha256"])
    anchors = {(digest[:16], str(index)): (digest, index) for digest, index in members}

    person_numbers = {}
    mapping = {}
    for name, entry in sorted(copies.items(), key=lambda item: item[0].casefold()):
        relative = validate_relative_destination(name)
        directories = flat_parent(relative)
        if len(directories) == 3 and directories[:2] == ["01 - Photographs", "People and Family"]:
            match = LEGACY_PERSON.fullmatch(directories[-1])
            if match:
                anchor = anchors[match.groups()]
                if len(members[anchor]) > minimum:
                    key = f"{anchor[0]}-{anchor[1]}"
                    number = person_numbers.setdefault(key, len(person_numbers) + 1)
                    directories[-1] = f"Person {number}"
                else:
                    directories.pop()
        mapping[name] = (directories, relative.name, entry)

    occupied = set()
    for path in root.rglob("*"):
        reject_reparse_points(path)
        name = str(PureWindowsPath(*path.relative_to(root).parts))
        if path.is_dir() or name not in copies:
            occupied.add(name.casefold())

    proposals = {}
    # Reserve existing flat names first so converted files cannot displace them.
    for old, (directories, filename, _) in mapping.items():
        if old == str(PureWindowsPath(*directories, filename)):
            occupied.add(old.casefold())
            proposals[old] = old
    for old, (directories, filename, entry) in mapping.items():
        if old not in proposals:
            proposals[old] = reserve_destination(directories, filename, entry["sha256"], occupied)

    transfers = {
        row["destination_path"].casefold(): row
        for row in connection.execute(
            """SELECT id, destination_path, sha256, status FROM media_transfers
               WHERE substr(destination_path, 1, ?) = ? COLLATE NOCASE""",
            (len(str(root)) + 1, str(root) + "\\"),
        )
    }
    moves = []
    for old, new in proposals.items():
        source = local_path(root, old)
        identity = file_identity(source)
        entry = copies[old]
        transfer = transfers.get(str(source).casefold())
        if (
            identity[1] != entry["size_bytes"] or transfer is None
            or transfer["status"] != "verified" or transfer["sha256"] != entry["sha256"]
        ):
            raise ValueError(f"File or verified transfer does not match its manifest: {source}")
        if old != new:
            target = local_path(root, new)
            if target.exists():
                raise FileExistsError(target)
            moves.append((old, new, identity, transfer["id"]))

    metadata = {
        row["media_id"]: (row["capture_date"], row["date_source"])
        for row in connection.execute(
            "SELECT media_id, capture_date, date_source FROM media_metadata WHERE version = ?",
            (METADATA_VERSION,),
        )
    }
    revised = json.loads(json.dumps(plan))
    revised["planner_version"] = "2"
    revised["person_numbers"] = person_numbers
    for entry in revised["entries"]:
        if entry["destination"] in proposals:
            entry["destination"] = proposals[entry["destination"]]
            entry["capture_date"], entry["date_source"] = metadata.get(entry["media_id"], (None, None))

    return {
        "root": normalized_path(root), "job": job["id"], "session": job["session_id"],
        "minimum": minimum, "original": plan, "revised": revised, "moves": moves,
    }


def apply_journal(connection, root, job, session, plan, binding, journal, rollback):
    if journal["root"] != normalized_path(root) or journal["job"] != job["id"] or journal["session"] != session["id"]:
        raise ValueError("The journal belongs to a different archive or an earlier job.")
    if plan not in (journal["original"], journal["revised"]):
        raise ValueError("The archive manifest changed after this journal was created.")
    report = root / DATE_INDEX_NAME
    reject_reparse_points(report)
    if report.exists() and not is_archive_dates(report):
        raise ValueError(f"Unexpected file at {report}")

    target_plan = journal["original"] if rollback else journal["revised"]
    ordered_moves = reversed(journal["moves"]) if rollback else journal["moves"]

    for index, (old, new, identity, _) in enumerate(ordered_moves, start=1):
        if rollback:
            old, new = new, old
        source, target = local_path(root, old), local_path(root, new)
        if source.exists():
            if file_identity(source) != identity:
                raise ValueError(f"File changed since the journal was created: {source}")
            if target.exists():
                raise FileExistsError(target)
            target.parent.mkdir(parents=True, exist_ok=True)
            source.rename(target)
        if file_identity(target) != identity:
            raise ValueError(f"File identity changed after relocating: {target}")
        if index % 1000 == 0:
            print(f"Verified {index:,} file locations", flush=True)

    # Remove only empty folders whose files the journal relocated.
    old_side = 1 if rollback else 0
    former_parents = {
        parent
        for move in journal["moves"]
        for parent in local_path(root, move[old_side]).parents
        if root in parent.parents
    }
    for folder in sorted(former_parents, key=lambda path: -len(path.parts)):
        if folder.is_dir() and not any(folder.iterdir()):
            folder.rmdir()

    if rollback and report.exists():
        # Retain the CSV outside the original tree when reversing the layout.
        archived_report = root.parent / f"{root.name} - Photo Dates (rolled back).csv"
        reject_reparse_points(archived_report)
        report.rename(archived_report)
    elif not rollback:
        write_archive_dates(root, target_plan["entries"])

    encoded = json.dumps(target_plan, ensure_ascii=False, allow_nan=False)
    updated_binding = dict(binding, manifest_sha256=manifest_fingerprint(target_plan))
    with connection:
        for old, new, _, transfer_id in journal["moves"]:
            relative = old if rollback else new
            path = str(local_path(root, relative))
            connection.execute(
                "UPDATE media_transfers SET destination_path = ? WHERE id = ?",
                (path, transfer_id),
            )
        connection.execute("UPDATE archive_workflow_jobs SET plan_json = ? WHERE id = ?", (encoded, job["id"]))
        connection.execute(
            "UPDATE migration_sessions SET plan_json = ?, binding_json = ? WHERE id = ?",
            (encoded, json.dumps(updated_binding), session["id"]),
        )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("destination", type=Path)
    parser.add_argument("--database", type=Path, default=DATABASE_PATH)
    parser.add_argument("--minimum-other-photos", type=int, choices=range(1, 101), default=1, metavar="1–100")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--apply", action="store_true", help="apply or resume in-place reorganization")
    mode.add_argument("--rollback", action="store_true", help="restore the old layout from the journal")
    args = parser.parse_args()
    root = args.destination.absolute()
    reject_reparse_points(root)
    if not root.is_dir():
        parser.error("The archive destination must be an existing directory.")
    with workflow_lock(args.database.parent), sqlite3.connect(args.database) as connection:
        connection.row_factory = sqlite3.Row
        job, session, plan, binding = get_job(connection, root)
        journal_path = args.database.parent / f"archive-layout-{job['id']}.json"
        reject_reparse_points(journal_path)
        if journal_path.exists():
            journal = json.loads(journal_path.read_text(encoding="utf-8"))
        elif args.rollback:
            parser.error("The rollback journal is missing.")
        else:
            journal = make_journal(connection, root, job, plan, args.minimum_other_photos)
            if args.apply:
                staging = journal_path.with_suffix(".tmp")
                reject_reparse_points(staging)
                staging.write_text(json.dumps(journal, ensure_ascii=False), encoding="utf-8")
                staging.rename(journal_path)
        counts = Counter(
            PureWindowsPath(entry["destination"]).parent
            for entry in journal["revised"]["entries"] if entry["action"] == "copy"
        )
        print(f"Archive: {root}")
        print(f"Files: {sum(counts.values()):,} ({len(journal['moves']):,} to relocate)")
        print(f"Animals and Pets: {counts[PureWindowsPath('01 - Photographs/Animals and Pets')]:,}")
        print(f"Numbered person folders: {sum(path.name.startswith('Person ') for path in counts):,}")
        if args.apply or args.rollback:
            apply_journal(connection, root, job, session, plan, binding, journal, args.rollback)
            print("Original layout restored." if args.rollback else "Flat layout committed.")
        else:
            print("Preview only. Use --apply to reorganize the archive.")
        print(f"Rollback journal: {journal_path}")


if __name__ == "__main__":
    main()
