"""Read-only destination validation before archive migration."""

import ctypes
import os
import re
import shutil
import stat

from pathlib import Path, PureWindowsPath
from ctypes import wintypes


PREFLIGHT_VERSION = "1"

SUPPORTED_FILESYSTEMS = {
    "NTFS",
    "EXFAT",
    "FAT32",
}

FAT32_MAX_FILE_SIZE = (4 * 1024 ** 3) - 1

MINIMUM_FREE_RESERVE = 64 * 1024 ** 2

MAX_FILE_PATH = 259
MAX_DIRECTORY_PATH = 247


class PreflightError(ValueError):
    """The proposed archive destination is unsuitable."""


def absolute_path(value):
    """Normalize an absolute path without following links."""

    path = Path(value)

    if not path.is_absolute():
        raise PreflightError("Absolute path required")

    return Path(os.path.abspath(path))


def paths_overlap(first, second):
    """Check whether either directory contains the other."""

    return (
        first == second
        or first in second.parents
        or second in first.parents
    )


def reject_reparse_points(path):
    """Reject symbolic links, junctions and reparse points."""

    for current in (path, *path.parents):

        try:
            information = current.lstat()

        except FileNotFoundError:
            continue

        attributes = getattr(
            information, "st_file_attributes", 0
        )

        if (
            stat.S_ISLNK(information.st_mode)
            or attributes & 0x400
        ):
            raise PreflightError(
                "Reparse point encountered in path"
            )


def windows_length(value):
    """Measure Windows UTF-16 path length."""

    return len(str(value).encode("utf-16-le")) // 2


def validate_relative_destination(value):
    """Reject unsafe or invalid manifest destination paths."""

    if not isinstance(value, str) or not value:
        raise PreflightError("Missing destination path")

    relative = PureWindowsPath(value)

    if relative.anchor:
        raise PreflightError("Destination must be relative")

    components = re.split(r"[/\\]", value)

    reserved = {
        "CON", "PRN", "AUX", "NUL",
        "CONIN$", "CONOUT$",
        *[f"COM{i}" for i in range(1, 10)],
        *[f"LPT{i}" for i in range(1, 10)],
        *[f"COM{i}" for i in "123"],
    }

    reserved.update({
        "COM\u00b9", "COM\u00b2", "COM\u00b3",
        "LPT\u00b9", "LPT\u00b2", "LPT\u00b3",
    })

    for component in components:

        if (
            not component
            or component in (".", "..")
            or component.endswith((" ", "."))
            or windows_length(component) > 255
            or re.search(
                r'[<>:"|?*\x00-\x1f]',
                component,
            )
            or component.split(".")[0].rstrip().upper()
                in reserved
        ):
            raise PreflightError(
                "Invalid destination path component"
            )

    return relative


def volume_information(path):
    """Retrieve local Windows filesystem characteristics."""

    if os.name != "nt":
        raise PreflightError("Windows volume required")

    root = path.anchor

    if not re.fullmatch(r"[A-Za-z]:\\", root):
        raise PreflightError("Local drive letter required")

    kernel = ctypes.WinDLL(
        "kernel32", use_last_error=True
    )

    filesystem = ctypes.create_unicode_buffer(256)

    success = kernel.GetVolumeInformationW(
        ctypes.c_wchar_p(root),
        None,
        0,
        None,
        None,
        None,
        filesystem,
        len(filesystem),
    )

    if not success:
        raise ctypes.WinError(ctypes.get_last_error())

    sectors_per_cluster = wintypes.DWORD()
    bytes_per_sector = wintypes.DWORD()
    free_clusters = wintypes.DWORD()
    total_clusters = wintypes.DWORD()

    success = kernel.GetDiskFreeSpaceW(
        ctypes.c_wchar_p(root),
        ctypes.byref(sectors_per_cluster),
        ctypes.byref(bytes_per_sector),
        ctypes.byref(free_clusters),
        ctypes.byref(total_clusters),
    )

    if not success:
        raise ctypes.WinError(ctypes.get_last_error())

    allocation_unit = (
        sectors_per_cluster.value
        * bytes_per_sector.value
    )

    if allocation_unit <= 0:
        raise PreflightError("Invalid allocation unit")

    return {
        "filesystem": filesystem.value.upper(),
        "allocation_unit": allocation_unit,
    }


def validate_destination(
    plan,
    destination_root,
    source_roots,
):
    """Validate an archive plan without writing files."""

    destination = absolute_path(destination_root)

    sources = [
        absolute_path(root)
        for root in source_roots
    ]

    if not sources:
        raise PreflightError("Source roots required")

    for source in sources:

        if not source.is_dir():
            raise PreflightError(
                "Source directory unavailable"
            )

        if paths_overlap(destination, source):
            raise PreflightError(
                "Source and destination overlap"
            )

    reject_reparse_points(destination)

    # Require an existing parent so volume and capacity
    # can be checked without creating anything.
    if not destination.parent.is_dir():
        raise PreflightError(
            "Destination parent does not exist"
        )

    incremental = plan.get("incremental")

    baseline_files = {}
    baseline_directories = set()

    if incremental is not None:

        from src.incremental_archive import (
            inventory_existing_archive,
            relative_key,
            INCREMENTAL_VERSION,
        )

        if incremental["version"] != INCREMENTAL_VERSION:

            raise PreflightError(
                "Unsupported incremental plan version"
            )

        current = inventory_existing_archive(destination)

        if current != incremental["baseline"]:

            raise PreflightError(
                "Existing archive changed after planning"
            )

        baseline_files = {
            relative_key(item["destination"]): (
                item["sha256"].lower(),
                item["size_bytes"],
            )
            for item in current["files"]
        }

        baseline_directories = {
            relative_key(value)
            for value in current["directories"]
        }

    if destination.exists():

        if not destination.is_dir():
            raise PreflightError(
                "Destination is not a directory"
            )

        if (
            incremental is None
            and next(destination.iterdir(), None) is not None
        ):
            raise PreflightError(
                "Destination directory must be empty"
            )

    volume = volume_information(destination.parent)

    filesystem = volume["filesystem"]
    allocation_unit = volume["allocation_unit"]

    if filesystem not in SUPPORTED_FILESYSTEMS:
        raise PreflightError(
            f"Unsupported filesystem: {filesystem}"
        )

    occupied = {}
    directories = set()
    duplicates = []
    primary_entries = {}

    required_bytes = 0
    allocated_bytes = 0
    reused_files = 0
    reused_bytes = 0

    counts = {
        "copy": 0,
        "exact_duplicate": 0,
        "excluded": 0,
        "pending": 0,
    }

    duplicate_bytes = 0

    for entry in plan["entries"]:

        media_id = entry["media_id"]
        action = entry["action"]
        size = entry["size_bytes"]

        if entry.get("additional_placement") is True:
            primary = primary_entries.get(media_id)
            if (
                plan.get("planner_version") != "3"
                or primary is None
                or action != "copy"
                or primary["action"] != "copy"
                or any(entry.get(key) != primary.get(key) for key in (
                    "source", "sha256", "size_bytes", "source_signature",
                ))
                or PureWindowsPath(primary["destination"]).parts[0]
                    not in ("01 - Photographs", "06 - Potential Visual Duplicates")
                or validate_relative_destination(entry["destination"]).parts[0]
                    != "01 - Photographs"
            ):
                raise PreflightError("Invalid additional photo placement")
        elif media_id in primary_entries:
            raise PreflightError("Duplicate inventory record")
        else:
            primary_entries[media_id] = entry

        if action not in counts:
            raise PreflightError("Invalid plan action")

        if type(size) is not int or size < 0:
            raise PreflightError("Invalid file size")

        counts[action] += 1

        source = absolute_path(entry["source"])

        if not any(
            root in source.parents
            for root in sources
        ):
            raise PreflightError(
                "Source lies outside selected roots"
            )

        if action in ("excluded", "pending"):

            if entry.get("destination") is not None:
                raise PreflightError(
                    "Inactive entry has a destination"
                )

            continue

        digest = entry.get("sha256")

        if not isinstance(digest, str) or not re.fullmatch(
            r"[a-fA-F0-9]{64}", digest
        ):
            raise PreflightError("Invalid content hash")

        relative = validate_relative_destination(
            entry["destination"]
        )

        target = destination.joinpath(*relative.parts)

        if windows_length(target) > MAX_FILE_PATH:
            raise PreflightError(
                "Destination file path too long"
            )

        if windows_length(target.parent) > MAX_DIRECTORY_PATH:
            raise PreflightError(
                "Destination directory path too long"
            )

        key = str(relative).casefold()

        identity = (digest.lower(), size)

        if action == "exact_duplicate":

            duplicates.append((key, identity))
            duplicate_bytes += size

            continue

        if key in occupied:
            raise PreflightError(
                "Conflicting destination files"
            )

        already_archived = (
            entry.get("already_archived") is True
        )

        if already_archived:

            if (
                incremental is None
                or baseline_files.get(key) != identity
            ):

                raise PreflightError(
                    "Invalid existing archive reference"
                )

            reused_files += 1
            reused_bytes += size

        else:

            if (
                key in baseline_files
                or key in baseline_directories
            ):

                raise PreflightError(
                    "New copy conflicts with existing archive"
                )

        occupied[key] = identity

        for parent in relative.parents:

            if str(parent) != ".":
                if str(parent).casefold() in baseline_files:

                    raise PreflightError(
                        "Destination parent conflicts with file"
                    )

                directories.add(
                    str(parent).casefold()
                )

        if (
            filesystem == "FAT32"
            and size > FAT32_MAX_FILE_SIZE
        ):
            raise PreflightError(
                "File exceeds FAT32 size limit"
            )

        # Include filesystem allocation overhead.
        if not already_archived:

            allocated_bytes += (
                (size + allocation_unit - 1)
                // allocation_unit
            ) * allocation_unit

        required_bytes += size

    if set(occupied).intersection(directories):
        raise PreflightError(
            "File and directory path conflict"
        )

    for key, identity in duplicates:

        if occupied.get(key) != identity:
            raise PreflightError(
                "Exact duplicate lacks matching copy"
            )

    calculated_summary = {
        "total_candidates": len(primary_entries),
        **counts,
        "required_bytes": required_bytes,
        "duplicate_bytes_avoided": duplicate_bytes,
    }

    for key, value in calculated_summary.items():

        if plan["summary"].get(key) != value:
            raise PreflightError(
                f"Manifest summary mismatch: {key}"
            )

    if incremental is not None:

        incremental_summary = {
            "already_archived": reused_files,
            "already_archived_bytes": reused_bytes,
            "new_copies": counts["copy"] - reused_files,
            "additional_bytes": required_bytes - reused_bytes,
            "privacy_conflicts": len(
                incremental["privacy_conflicts"]
            ),
        }

        for key, value in incremental_summary.items():

            if plan["summary"].get(key) != value:

                raise PreflightError(
                    f"Incremental summary mismatch: {key}"
                )

    reserve = max(
        MINIMUM_FREE_RESERVE,
        allocated_bytes // 100,
    )

    required_with_reserve = (
        allocated_bytes + reserve
    )

    free_bytes = shutil.disk_usage(
        destination.parent
    ).free

    if free_bytes < required_with_reserve:
        raise PreflightError(
            "Insufficient destination capacity"
        )

    return {
        "preflight_version": PREFLIGHT_VERSION,
        "status": "passed",
        "destination": str(destination),
        "filesystem": filesystem,
        "allocation_unit": allocation_unit,
        "files_to_copy": counts["copy"] - reused_files,
        "already_archived": reused_files,
        "additional_bytes": required_bytes - reused_bytes,
        "pending_files": counts["pending"],
        "required_bytes": required_bytes,
        "allocated_bytes": allocated_bytes,
        "reserve_bytes": reserve,
        "required_with_reserve": required_with_reserve,
        "available_bytes": free_bytes,
        "remaining_after_estimated_copy": (
            free_bytes - allocated_bytes
        ),
    }
