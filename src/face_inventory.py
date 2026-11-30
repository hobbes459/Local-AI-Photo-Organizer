"""Persistent local facial analysis and exact duplicate reuse."""

import argparse
import json
import os
import time

from pathlib import Path

import cv2

from src.database import open_database
from src.hash_inventory import inventory_signature
from src.image_decoder import ImageDecodeError
from src.visual_inventory import candidate_records

from src.metadata_inventory import (
    initialize_metadata_storage,
)

from src.sensitive_inventory import (
    initialize_sensitive_storage,
    make_policy_key,
)

from src.sensitive_classifier import (
    DEFAULT_SENSITIVE_THRESHOLD,
    DEFAULT_REVIEW_THRESHOLD,
    POLICY_VERSION,
)

from src.face_analysis import (
    FaceAnalyzer,
    normalize_face_embedding,
    MODEL_VERSION,
    DEFAULT_DETECTION_THRESHOLD,
    DEFAULT_MAX_IMAGE_SIDE,
)


DATABASE_PATH = (
    Path(__file__).resolve().parents[1]
    / "database"
    / "inventory.sqlite3"
)


FACE_SCHEMA = """
CREATE TABLE IF NOT EXISTS face_sets (
    sha256 TEXT NOT NULL,
    analysis_key TEXT NOT NULL,
    face_count INTEGER NOT NULL,
    faces_json TEXT NOT NULL,
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY (sha256, analysis_key)
);

CREATE TABLE IF NOT EXISTS face_results (
    media_id INTEGER NOT NULL,
    policy_key TEXT NOT NULL,
    analysis_key TEXT NOT NULL,
    sha256 TEXT,
    source_signature TEXT,
    face_count INTEGER,
    status TEXT NOT NULL,
    reason TEXT,
    processed_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY (media_id, policy_key, analysis_key),
    FOREIGN KEY (media_id) REFERENCES media_files(id)
);

CREATE INDEX IF NOT EXISTS idx_face_content
ON face_results(sha256, analysis_key);
"""


def initialize_face_storage(connection):
    """Create persistent facial analysis tables."""

    initialize_metadata_storage(connection)
    initialize_sensitive_storage(connection)

    connection.executescript(FACE_SCHEMA)


def make_analysis_key(detection_threshold, max_image_side):
    """Identify facial model and preprocessing settings."""

    if not 0 < detection_threshold <= 1:
        raise ValueError("Invalid detection threshold")

    if max_image_side < 32:
        raise ValueError("Invalid image size")

    return json.dumps({
        "model": MODEL_VERSION,
        "decoder_policy": POLICY_VERSION,
        "detection_threshold": detection_threshold,
        "max_image_side": max_image_side,
    }, sort_keys=True)


def serialize_faces(faces):
    """Convert facial features into JSON-compatible data."""

    return [
        {
            "bounding_box": face["bounding_box"],
            "landmarks": face["landmarks"],
            "detection_score": face["detection_score"],
            "embedding": normalize_face_embedding(
                face["embedding"]
            ).tolist(),
        }
        for face in faces
    ]


def save_face_result(
    connection,
    record,
    policy,
    analysis_key,
    signature,
    face_count,
    status,
    reason=None,
):
    """Persist the analysis outcome for one media record."""

    digest = (
        record["content_hash"]
        if status == "completed"
        else None
    )

    connection.execute(
        """
        INSERT INTO face_results (
            media_id, policy_key, analysis_key,
            sha256, source_signature, face_count,
            status, reason
        )
        VALUES (?, ?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT(
            media_id, policy_key, analysis_key
        ) DO UPDATE SET
            sha256 = excluded.sha256,
            source_signature = excluded.source_signature,
            face_count = excluded.face_count,
            status = excluded.status,
            reason = excluded.reason,
            processed_at = CURRENT_TIMESTAMP
        """,
        (
            record["id"],
            policy,
            analysis_key,
            digest,
            signature,
            face_count,
            status,
            reason,
        ),
    )


def run_face_analysis(
    connection,
    scan_ids,
    detection_threshold=DEFAULT_DETECTION_THRESHOLD,
    max_image_side=DEFAULT_MAX_IMAGE_SIDE,
    sensitive_threshold=DEFAULT_SENSITIVE_THRESHOLD,
    review_threshold=DEFAULT_REVIEW_THRESHOLD,
    excluded_directories=None,
    limit=None,
    progress=None,
    analyzer_factory=FaceAnalyzer,
):
    """Analyze eligible photographs and preserve progress."""

    scan_ids = tuple(dict.fromkeys(scan_ids))

    if not scan_ids:
        raise ValueError("At least one scan ID is required")

    if limit is not None and limit < 1:
        raise ValueError("Limit must be positive")

    policy = make_policy_key(
        sensitive_threshold, review_threshold
    )

    analysis_key = make_analysis_key(
        detection_threshold, max_image_side
    )

    for scan_id in scan_ids:

        row = connection.execute(
            "SELECT status FROM scan_runs WHERE id = ?",
            (scan_id,),
        ).fetchone()

        if row is None or row["status"] != "completed":
            raise ValueError(f"Scan {scan_id} is incomplete")

    initialize_face_storage(connection)

    exclusions = [
        Path(os.path.abspath(path))
        for path in (excluded_directories or [])
    ]

    stats = {
        "eligible": 0,
        "gated_out": 0,
        "new_analyses": 0,
        "reused": 0,
        "images_with_faces": 0,
        "images_without_faces": 0,
        "face_occurrences": 0,
        "review": 0,
    }

    analyzer = None
    pending = 0
    last_checkpoint = time.monotonic()

    def checkpoint():

        nonlocal pending, last_checkpoint

        pending += 1
        now = time.monotonic()

        if pending >= 100 or now - last_checkpoint >= 5:

            connection.commit()

            pending = 0
            last_checkpoint = now

            if progress is not None:
                progress(dict(stats))

    try:

        for record in candidate_records(
            connection, scan_ids, policy
        ):

            path = Path(record["path"])

            if any(
                path == folder or folder in path.parents
                for folder in exclusions
            ):
                continue

            # Prevent sensitive, uncertain or unidentified
            # photographs from reaching the facial models.
            if (
                record["detected_type"] != "image"
                or record["metadata_status"] != "completed"
                or record["sensitive_category"] != "not_flagged"
                or not record["content_hash"]
            ):

                stats["gated_out"] += 1

                save_face_result(
                    connection,
                    record,
                    policy,
                    analysis_key,
                    None,
                    None,
                    "gated",
                    "Prerequisite analysis unavailable",
                )

                checkpoint()
                continue

            if limit is not None and stats["eligible"] >= limit:
                break

            stats["eligible"] += 1

            signature = None
            face_count = None
            reason = None
            status = "completed"

            try:

                signature = inventory_signature(record)

                if (
                    signature != record["metadata_signature"]
                    or signature != record["sensitive_signature"]
                ):
                    raise OSError(
                        "Prerequisite analysis is outdated"
                    )

                digest = record["content_hash"]

                cached = connection.execute(
                    """
                    SELECT face_count
                    FROM face_sets
                    WHERE sha256 = ?
                    AND analysis_key = ?
                    """,
                    (digest, analysis_key),
                ).fetchone()

                if cached is not None:

                    face_count = cached["face_count"]
                    stats["reused"] += 1

                else:

                    # Load the models only if an image
                    # requires new facial analysis.
                    if analyzer is None:

                        try:

                            analyzer = analyzer_factory(
                                detection_threshold=detection_threshold,
                                max_image_side=max_image_side,
                            )

                        except Exception as error:

                            raise RuntimeError(
                                "Facial model initialization failed"
                            ) from error

                    faces = analyzer.analyze_file(path)

                    if inventory_signature(record) != signature:
                        raise OSError(
                            "Source changed during facial analysis"
                        )

                    serialized = serialize_faces(faces)
                    face_count = len(serialized)

                    connection.execute(
                        """
                        INSERT INTO face_sets (
                            sha256, analysis_key,
                            face_count, faces_json
                        )
                        VALUES (?, ?, ?, ?)
                        """,
                        (
                            digest,
                            analysis_key,
                            face_count,
                            json.dumps(serialized),
                        ),
                    )

                    stats["new_analyses"] += 1

                if inventory_signature(record) != signature:
                    raise OSError("Source changed")

                stats["face_occurrences"] += face_count

                if face_count:
                    stats["images_with_faces"] += 1
                else:
                    stats["images_without_faces"] += 1

            except (
                OSError,
                ValueError,
                ImageDecodeError,
                cv2.error,
            ) as error:

                status = "review"
                reason = str(error)
                face_count = None

                stats["review"] += 1

            save_face_result(
                connection,
                record,
                policy,
                analysis_key,
                signature,
                face_count,
                status,
                reason,
            )

            checkpoint()

    except KeyboardInterrupt:

        connection.commit()
        raise

    except Exception:

        connection.rollback()
        raise

    connection.commit()

    return stats


def main():
    """Command-line interface for persistent facial analysis."""

    parser = argparse.ArgumentParser(
        description="Persistent local facial analysis"
    )

    parser.add_argument("scan_ids", type=int, nargs="+")
    parser.add_argument("--exclude", action="append", default=[])
    parser.add_argument("--limit", type=int, default=None)

    parser.add_argument(
        "--detection-threshold",
        type=float,
        default=DEFAULT_DETECTION_THRESHOLD,
    )

    parser.add_argument(
        "--max-image-side",
        type=int,
        default=DEFAULT_MAX_IMAGE_SIDE,
    )

    parser.add_argument(
        "--sensitive-threshold",
        type=float,
        default=DEFAULT_SENSITIVE_THRESHOLD,
    )

    parser.add_argument(
        "--review-threshold",
        type=float,
        default=DEFAULT_REVIEW_THRESHOLD,
    )

    args = parser.parse_args()

    if not DATABASE_PATH.exists():
        parser.error("Inventory database does not exist")

    connection = open_database(DATABASE_PATH)

    def show_progress(stats):

        print(
            f"Eligible: {stats['eligible']:,} | "
            f"New: {stats['new_analyses']:,} | "
            f"Reused: {stats['reused']:,} | "
            f"Faces: {stats['face_occurrences']:,} | "
            f"Review: {stats['review']:,}",
            flush=True,
        )

    try:

        stats = run_face_analysis(
            connection,
            args.scan_ids,
            detection_threshold=args.detection_threshold,
            max_image_side=args.max_image_side,
            sensitive_threshold=args.sensitive_threshold,
            review_threshold=args.review_threshold,
            excluded_directories=args.exclude,
            limit=args.limit,
            progress=show_progress,
        )

        print("\n--- Facial Analysis Summary ---")

        for name, value in stats.items():

            print(
                f"{name.replace('_', ' ').title()}: {value:,}"
            )

    except KeyboardInterrupt:

        print("\nInterrupted. Saved facial results retained.")
        raise SystemExit(130)

    finally:

        connection.close()


if __name__ == "__main__":
    main()
