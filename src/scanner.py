"""Read-only recursive media discovery engine."""

import os
import stat
from pathlib import Path

from src.file_types import get_media_type


# Windows filesystem attribute flags.
HIDDEN_ATTRIBUTE = 0x2
SYSTEM_ATTRIBUTE = 0x4
REPARSE_POINT_ATTRIBUTE = 0x400

# Default maximum video size: 1 GiB.
DEFAULT_MAX_VIDEO_BYTES = 1024 ** 3


def scan_media(
    root_directory,
    max_video_bytes=DEFAULT_MAX_VIDEO_BYTES,
    excluded_directories=None,
    on_error=None,
    on_skip=None,
    on_directory=None,
):
    """Yield information about potential media files.

    Includes hidden and system files and directories.
    Supports video size limits and directory exclusions.
    Skips symbolic links and reparse points.
    Never modifies source files.

    Set max_video_bytes to None for unlimited video size.
    """

    if max_video_bytes is not None and max_video_bytes < 0:
        raise ValueError("Video size limit cannot be negative")

    root = Path(os.path.abspath(root_directory))
    pending = [root]

    exclusions = {
        Path(os.path.abspath(path))
        for path in (excluded_directories or [])
    }

    def report_error(path, message):
        if on_error is not None:
            on_error(str(path), str(message))

    def report_skip(path, reason):
        if on_skip is not None:
            on_skip(str(path), str(reason))

    def is_excluded(path):
        return any(
            path == excluded or excluded in path.parents
            for excluded in exclusions
        )

    while pending:

        directory = pending.pop()

        # Check user-defined directory exclusions.
        if is_excluded(directory):
            report_skip(directory, "Excluded directory")
            continue

        try:
            directory_info = os.lstat(directory)

            directory_attributes = getattr(
                directory_info, "st_file_attributes", 0
            )

            # Avoid junctions and circular directory traversal.
            if (
                stat.S_ISLNK(directory_info.st_mode)
                or directory_attributes & REPARSE_POINT_ATTRIBUTE
            ):
                report_skip(directory, "Reparse point or link")
                continue

            if on_directory is not None:
                on_directory(directory, directory_attributes)

            with os.scandir(directory) as entries:

                for entry in entries:

                    try:
                        info = entry.stat(follow_symlinks=False)

                        attributes = getattr(
                            info, "st_file_attributes", 0
                        )

                        if (
                            entry.is_symlink()
                            or attributes & REPARSE_POINT_ATTRIBUTE
                        ):
                            report_skip(
                                entry.path,
                                "Reparse point or link"
                            )
                            continue

                        # Include hidden directories.
                        if stat.S_ISDIR(info.st_mode):
                            pending.append(Path(entry.path))
                            continue

                        if not stat.S_ISREG(info.st_mode):
                            continue

                        media_type = get_media_type(entry.name)

                        # Ignore unsupported extensions.
                        if media_type is None:
                            continue

                        # Apply the size limit only to videos.
                        if (
                            media_type == "video"
                            and max_video_bytes is not None
                            and info.st_size > max_video_bytes
                        ):
                            report_skip(
                                entry.path,
                                f"Video exceeds size limit: "
                                f"{info.st_size} bytes"
                            )
                            continue

                        # Return media metadata without opening the file.
                        yield {
                            "path": entry.path,
                            "filename": entry.name,
                            "extension": Path(
                                entry.name
                            ).suffix.lower(),
                            "media_type": media_type,
                            "size_bytes": info.st_size,
                            "modified_timestamp": info.st_mtime,
                            "attributes": attributes,
                            "hidden": bool(
                                attributes & HIDDEN_ATTRIBUTE
                            ),
                            "system": bool(
                                attributes & SYSTEM_ATTRIBUTE
                            ),
                        }

                    except OSError as error:
                        report_error(entry.path, error)

        except OSError as error:
            report_error(directory, error)
