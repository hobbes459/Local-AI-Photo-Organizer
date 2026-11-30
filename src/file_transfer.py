"""Safe, independently verified media file copying."""

import hashlib
import os
import shutil
import stat
import tempfile

from pathlib import Path

from src.duplicates import (
    hash_file,
    file_signature,
    HASH_BLOCK_SIZE,
)


def check_destination_capacity(directory, required_bytes):
    """Reject transfers when insufficient storage is available."""

    available = shutil.disk_usage(directory).free

    if available < required_bytes:
        raise OSError(
            f"Insufficient destination storage: "
            f"{required_bytes:,} bytes required, "
            f"{available:,} bytes available"
        )


def publish_without_overwrite(
    temp_path, destination, filename, strict=False
):
    """Finalize a verified copy without overwriting existing files."""

    original = Path(filename)
    counter = 0

    while True:

        if counter == 0:
            candidate = destination / original.name
        else:
            candidate = destination / (
                f"{original.stem} ({counter})"
                f"{original.suffix}"
            )

        try:

            # Windows rename fails if the destination exists.
            # On other platforms, a hard link provides
            # equivalent no-overwrite behavior.
            if os.name == "nt":
                os.rename(temp_path, candidate)
            else:
                os.link(temp_path, candidate)

            return candidate

        except FileExistsError:

            if strict:
                raise

            counter += 1


def verified_copy(
    source_path,
    destination_directory,
    expected_size=None,
    expected_modified_timestamp=None,
    expected_sha256=None,
    destination_filename=None,
):
    """Copy a file and independently verify its contents.

    Never overwrite existing destination files.
    Never delete or modify the contents of the source file.
    """

    source = Path(source_path).absolute()

    destination = Path(
        destination_directory
    ).resolve(strict=True)

    if not destination.is_dir():
        raise ValueError("Destination is not a directory")

    if source.parent.resolve() == destination:
        raise ValueError(
            "Source and destination directories are identical"
        )

    if destination_filename is not None:
        if (
            not destination_filename
            or Path(destination_filename).name
            != destination_filename
            or destination_filename in ('.', '..')
        ):
            raise ValueError('Invalid destination filename')

    before = os.lstat(source)

    attributes = getattr(
        before, "st_file_attributes", 0
    )

    if (
        not stat.S_ISREG(before.st_mode)
        or attributes & 0x400
    ):
        raise OSError("Source is not a regular media file")

    if (
        expected_size is not None
        and before.st_size != expected_size
    ):
        raise OSError("Source size changed since inventory")

    if (
        expected_modified_timestamp is not None
        and before.st_mtime != expected_modified_timestamp
    ):
        raise OSError(
            "Source modification time changed since inventory"
        )

    check_destination_capacity(
        destination, before.st_size
    )

    source_signature = file_signature(before)
    digest = hashlib.sha256()
    copied_bytes = 0

    # Create a uniquely named temporary file on the
    # destination filesystem.
    descriptor, temp_name = tempfile.mkstemp(
        prefix=".photoorganizer-",
        suffix=".partial",
        dir=destination,
    )

    temp_path = Path(temp_name)

    try:

        with os.fdopen(descriptor, "wb") as target:

            with source.open("rb") as original:

                if (
                    file_signature(os.fstat(original.fileno()))
                    != source_signature
                ):
                    raise OSError(
                        "Source changed before copying"
                    )

                while True:

                    block = original.read(HASH_BLOCK_SIZE)

                    if not block:
                        break

                    target.write(block)
                    digest.update(block)
                    copied_bytes += len(block)

                if (
                    file_signature(os.fstat(original.fileno()))
                    != source_signature
                ):
                    raise OSError(
                        "Source changed during copying"
                    )

            # Flush Python and operating system buffers.
            target.flush()
            os.fsync(target.fileno())

        source_hash = digest.hexdigest()

        if copied_bytes != before.st_size:
            raise OSError("Copied file size does not match")

        if (
            expected_sha256 is not None
            and source_hash != expected_sha256
        ):
            raise OSError(
                "Source hash changed since analysis"
            )

        # Independently read and hash the destination copy.
        destination_hash = hash_file(
            temp_path,
            expected_size=before.st_size,
        )

        if source_hash != destination_hash:
            raise OSError(
                "Destination verification failed: hash mismatch"
            )

        if file_signature(os.lstat(source)) != source_signature:
            raise OSError(
                "Source changed during verification"
            )

        # Preserve original access and modification timestamps
        # on the copied file where the filesystem supports them.
        os.utime(
            temp_path,
            ns=(before.st_atime_ns, before.st_mtime_ns),
        )

        # Publish only after successful verification.
        final_path = publish_without_overwrite(
            temp_path,
            destination,
            destination_filename or source.name,
            strict=destination_filename is not None,
        )

        return {
            "source_path": str(source),
            "destination_path": str(final_path),
            "size_bytes": copied_bytes,
            "sha256": source_hash,
            "verified": True,
        }

    finally:

        # Remove only our temporary file if it still exists.
        # The original source file is never removed.
        temp_path.unlink(missing_ok=True)
