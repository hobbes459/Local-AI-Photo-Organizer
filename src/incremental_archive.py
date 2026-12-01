"""Plan incremental archive additions without changing existing files."""

import copy
import os

from collections import defaultdict

from pathlib import Path, PureWindowsPath

from src.duplicates import hash_file
from src.archive_dates import is_archive_dates

from src.archive_planner import reserve_destination

from src.destination_preflight import (
    absolute_path,
    reject_reparse_points,
    validate_relative_destination,
)


INCREMENTAL_VERSION = "1"

PRIVATE_DIRECTORY = "05 - Sensitive Content"


def relative_key(value):
    """Normalize an archive-relative Windows path."""

    return str(
        PureWindowsPath(value)
    ).casefold()


def is_private(value):
    """Determine whether a path belongs to private storage."""

    relative = PureWindowsPath(value)

    return (
        bool(relative.parts)
        and relative.parts[0].casefold()
        == PRIVATE_DIRECTORY.casefold()
    )


def inventory_existing_archive(
    destination,
    progress=None,
):
    """Read and hash existing archive files without modifying them."""

    destination = absolute_path(destination)

    reject_reparse_points(destination)

    result = {
        "files": [],
        "directories": [],
    }

    if not os.path.lexists(destination):
        return result

    if not destination.is_dir():
        raise ValueError(
            "Archive destination is not a directory"
        )

    occupied = set()

    def register(path):

        relative = str(PureWindowsPath(
            *path.relative_to(destination).parts
        ))

        validate_relative_destination(relative)

        key = relative_key(relative)

        if key in occupied:
            raise ValueError(
                "Case-insensitive archive path conflict"
            )

        occupied.add(key)

        return relative

    def walk_error(error):
        raise error

    for root, directories, files in os.walk(
        destination,
        followlinks=False,
        onerror=walk_error,
    ):

        root = Path(root)

        directories.sort(key=str.casefold)
        files.sort(key=str.casefold)

        for name in directories:

            path = root / name

            reject_reparse_points(path)

            result["directories"].append(
                register(path)
            )

        for name in files:

            path = root / name

            reject_reparse_points(path)

            if not path.is_file():
                raise OSError(
                    "Unsupported archive file type"
                )

            if root == destination and is_archive_dates(path):
                continue

            relative = register(path)

            before = path.stat()

            digest = hash_file(
                path,
                expected_size=before.st_size,
            )

            after = path.stat()

            if (
                before.st_size != after.st_size
                or before.st_mtime_ns != after.st_mtime_ns
                or before.st_ino != after.st_ino
            ):
                raise OSError(
                    "Archive file changed during hashing"
                )

            result["files"].append({
                "destination": relative,
                "sha256": digest.lower(),
                "size_bytes": before.st_size,
            })

            if progress is not None:

                progress({
                    "existing_files": len(result["files"]),
                })

    result["files"].sort(
        key=lambda item: relative_key(
            item["destination"]
        )
    )

    result["directories"].sort(
        key=relative_key
    )

    return result


def build_incremental_plan(
    original_plan,
    destination,
    progress=None,
    reserved_paths=(),
):
    """Reuse existing content and allocate safe new destinations."""

    if "incremental" in original_plan:
        raise ValueError(
            "Plan is already incremental"
        )

    plan = copy.deepcopy(original_plan)

    baseline = inventory_existing_archive(
        destination,
        progress=progress,
    )

    existing_by_hash = defaultdict(list)

    occupied = {
        relative_key(value)
        for value in baseline["directories"]
    }

    occupied.update(
        relative_key(value)
        for value in reserved_paths
    )

    file_keys = set()

    for item in baseline["files"]:

        identity = (
            item["sha256"],
            item["size_bytes"],
        )

        existing_by_hash[identity].append(
            item["destination"]
        )

        key = relative_key(item["destination"])

        occupied.add(key)
        file_keys.add(key)

    # A private copy on disk takes precedence over newer public matches.
    # Keep its primary reference and suppress every extra placement.
    if plan.get("planner_version") == "3":
        private_content = {
            identity for identity, paths in existing_by_hash.items()
            if any(is_private(path) for path in paths)
        }
        kept = []
        for entry in plan["entries"]:
            if entry.get("additional_placement") and (
                entry["sha256"].lower(), entry["size_bytes"]
            ) in private_content:
                plan["summary"]["copy"] -= 1
                plan["summary"]["additional_photo_placements"] -= 1
                plan["summary"]["required_bytes"] -= entry["size_bytes"]
            else:
                kept.append(entry)
        plan["entries"] = kept

    copies = [
        entry for entry in plan["entries"]
        if entry["action"] == "copy"
    ]

    multiple_placements = {
        (entry["sha256"].lower(), entry["size_bytes"])
        for entry in copies if entry.get("additional_placement")
    }

    groups = defaultdict(list)

    for entry in plan["entries"]:

        if entry["action"] in (
            "copy", "exact_duplicate"
        ):

            groups[
                relative_key(entry["destination"])
            ].append(entry)

    reused = 0
    reused_bytes = 0
    privacy_conflicts = []

    for entry in copies:

        original = entry["destination"]

        members = groups[relative_key(original)]

        identity = (
            entry["sha256"].lower(),
            entry["size_bytes"],
        )

        matching = existing_by_hash.get(
            identity, []
        )

        private_matches = [
            path for path in matching
            if is_private(path)
        ]

        public_matches = [
            path for path in matching
            if not is_private(path)
        ]

        private_required = is_private(original)

        if private_required and public_matches:

            # Preserve existing files, but report any
            # known copies outside private storage.
            privacy_conflicts.append({
                "sha256": identity[0],
                "existing_paths": public_matches,
            })

        # Prefer private storage when an existing
        # matching file is already located there.
        if private_matches:

            reusable = private_matches

        elif private_required:

            reusable = []

        else:

            relative = PureWindowsPath(original)
            # An existing copy in another category cannot satisfy a confident
            # photo placement. Reuse matching files in the intended folder.
            if (
                plan.get("planner_version") == "3"
                and (
                    identity in multiple_placements
                    or (
                        relative.parts[0] == "01 - Photographs"
                        and relative.parts[1:2] != ("Other Photographs",)
                        and any(PureWindowsPath(path).parts[0] == "01 - Photographs" for path in matching)
                    )
                )
            ):
                parent = relative_key(relative.parent)
                reusable = [
                    path for path in matching
                    if relative_key(PureWindowsPath(path).parent) == parent
                ]
            else:
                reusable = matching

        if reusable:

            destination_path = sorted(
                reusable, key=relative_key
            )[0]

            already_archived = True

            reused += 1
            reused_bytes += entry["size_bytes"]

        else:

            relative = validate_relative_destination(
                original
            )

            for parent in relative.parents:

                if str(parent) == ".":
                    continue

                if relative_key(parent) in file_keys:

                    raise ValueError(
                        "Archive folder conflicts "
                        "with an existing file"
                    )

            destination_path = reserve_destination(
                relative.parts[:-1],
                relative.name,
                identity[0],
                occupied,
            )

            target = PureWindowsPath(
                destination_path
            )

            file_keys.add(
                relative_key(destination_path)
            )

            for parent in target.parents:

                if str(parent) != ".":

                    occupied.add(
                        relative_key(parent)
                    )

            already_archived = False

        for member in members:

            member["destination"] = destination_path

            member["already_archived"] = (
                already_archived
            )

    plan["incremental"] = {
        "version": INCREMENTAL_VERSION,
        "baseline": baseline,
        "privacy_conflicts": privacy_conflicts,
    }

    plan["summary"].update({
        "already_archived": reused,
        "already_archived_bytes": reused_bytes,
        "new_copies": len(copies) - reused,
        "additional_bytes": (
            plan["summary"]["required_bytes"]
            - reused_bytes
        ),
        "privacy_conflicts": len(privacy_conflicts),
    })

    return plan
