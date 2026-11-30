"""Bind migration sessions to a manifest and destination volume."""

import ctypes
import hashlib
import json
import os
import re

from ctypes import wintypes

from src.destination_preflight import (
    absolute_path,
    reject_reparse_points,
    validate_destination,
)


SESSION_VERSION = "1"


class MigrationSessionError(ValueError):
    """Migration session verification failed."""


def manifest_fingerprint(plan):
    """Calculate a deterministic fingerprint of the manifest."""

    serialized = json.dumps(
        plan,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
        allow_nan=False,
    )

    return hashlib.sha256(
        serialized.encode("utf-8")
    ).hexdigest()


def volume_identity(destination):
    """Retrieve the Windows volume GUID without modifying it."""

    if os.name != "nt":

        raise MigrationSessionError(
            "Windows volume required"
        )

    path = absolute_path(destination)

    reject_reparse_points(path)

    root = path.anchor

    if not re.fullmatch(r"[A-Za-z]:\\", root):

        raise MigrationSessionError(
            "Local drive letter required"
        )

    kernel = ctypes.WinDLL(
        "kernel32",
        use_last_error=True,
    )

    get_volume_name = (
        kernel.GetVolumeNameForVolumeMountPointW
    )

    get_volume_name.argtypes = [
        wintypes.LPCWSTR,
        wintypes.LPWSTR,
        wintypes.DWORD,
    ]

    get_volume_name.restype = wintypes.BOOL

    buffer = ctypes.create_unicode_buffer(1024)

    success = get_volume_name(
        root,
        buffer,
        len(buffer),
    )

    if not success:

        raise ctypes.WinError(
            ctypes.get_last_error()
        )

    if not buffer.value:

        raise MigrationSessionError(
            "Volume identity unavailable"
        )

    return buffer.value.casefold()


def normalized_path(value):
    """Normalize an absolute Windows path."""

    return os.path.normcase(
        str(absolute_path(value))
    )


def current_binding(
    plan,
    destination_root,
    source_roots,
):
    """Describe the current migration configuration."""

    roots = sorted({
        normalized_path(root)
        for root in source_roots
    })

    if not roots:

        raise MigrationSessionError(
            "Source roots required"
        )

    destination = absolute_path(destination_root)

    reject_reparse_points(destination)

    return {
        "session_version": SESSION_VERSION,
        "manifest_sha256": manifest_fingerprint(plan),
        "destination": normalized_path(destination),
        "destination_volume": volume_identity(destination),
        "source_roots": roots,
    }


def create_migration_binding(
    plan,
    destination_root,
    source_roots,
):
    """Create a session binding after successful preflight.

    This function does not authorize or initiate copying.
    """

    source_roots = tuple(source_roots)

    before = current_binding(
        plan,
        destination_root,
        source_roots,
    )

    validate_destination(
        plan,
        destination_root,
        source_roots,
    )

    after = current_binding(
        plan,
        destination_root,
        source_roots,
    )

    if before != after:

        raise MigrationSessionError(
            "Migration configuration changed during preflight"
        )

    return after


def verify_migration_binding(
    binding,
    plan,
    destination_root,
    source_roots,
):
    """Check that a migration session still matches its binding.

    Does not require an empty archive, allowing future
    interruption recovery.

    Additional transfer-time safeguards remain necessary.
    """

    current = current_binding(
        plan,
        destination_root,
        source_roots,
    )

    if binding != current:

        changed = [
            key for key in current
            if binding.get(key) != current[key]
        ]

        raise MigrationSessionError(
            "Migration binding mismatch: "
            + ", ".join(changed)
        )

    return True
