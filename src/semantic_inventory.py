"""Persistent semantic image analysis using local CLIP."""

import argparse
import hashlib
import json
import os
import time

from pathlib import Path

import numpy as np

from src.database import open_database
from src.hash_inventory import inventory_signature
from src.image_decoder import ImageDecodeError

from src.semantic_classifier import (
    SemanticClassifier,
    normalize_embedding,
    MODEL_VERSION,
)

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
)


PROJECT_DIRECTORY = Path(__file__).resolve().parents[1]

DATABASE_PATH = (
    PROJECT_DIRECTORY / "database" / "inventory.sqlite3"
)

CATEGORY_PATH = (
    PROJECT_DIRECTORY / "config" / "categories.json"
)


SEMANTIC_SCHEMA = """
CREATE TABLE IF NOT EXISTS semantic_embeddings (
    sha256 TEXT NOT NULL,
    model_version TEXT NOT NULL,
    embedding BLOB NOT NULL,
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY (sha256, model_version)
);

CREATE TABLE IF NOT EXISTS semantic_results (
    media_id INTEGER NOT NULL,
    policy_key TEXT NOT NULL,
    model_version TEXT NOT NULL,
    category_key TEXT NOT NULL,
    sha256 TEXT,
    source_signature TEXT,
    rankings_json TEXT,
    status TEXT NOT NULL,
    reason TEXT,
    processed_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY (
        media_id, policy_key,
        model_version, category_key
    ),
    FOREIGN KEY (media_id) REFERENCES media_files(id)
);

CREATE INDEX IF NOT EXISTS idx_semantic_content
ON semantic_results(sha256, model_version);
"""


def initialize_semantic_storage(connection):
    """Create persistent semantic analysis tables."""

    initialize_metadata_storage(connection)
    initialize_sensitive_storage(connection)

    connection.executescript(SEMANTIC_SCHEMA)


def load_categories(path=CATEGORY_PATH):
    """Load configurable category descriptions."""

    return json.loads(
        Path(path).read_text(encoding="utf-8-sig")
    )


def make_category_key(categories):
    """Identify a specific set of category definitions."""

    if not isinstance(categories, dict) or not categories:
        raise ValueError("Categories must be a nonempty mapping")

    for label, prompt in categories.items():

        if (
            not isinstance(label, str)
            or not isinstance(prompt, str)
            or not label.strip()
            or not prompt.strip()
        ):
            raise ValueError("Invalid category definition")

    serialized = json.dumps(
        categories,
        sort_keys=True,
        ensure_ascii=False,
    )

    return hashlib.sha256(
        serialized.encode("utf-8")
    ).hexdigest()


def get_embedding(connection, digest):
    """Retrieve a previously calculated image embedding."""

    row = connection.execute(
        """
        SELECT embedding
        FROM semantic_embeddings
        WHERE sha256 = ?
        AND model_version = ?
        """,
        (digest, MODEL_VERSION),
    ).fetchone()

    if row is None:
        return None

    vector = np.frombuffer(
        row["embedding"],
        dtype="<f4",
    ).copy()

    return normalize_embedding(vector)


def save_embedding(connection, digest, embedding):
    """Persist a normalized float32 image embedding."""

    vector = normalize_embedding(embedding)

    connection.execute(
        """
        INSERT INTO semantic_embeddings (
            sha256, model_version, embedding
        )
        VALUES (?, ?, ?)
        ON CONFLICT(sha256, model_version) DO NOTHING
        """,
        (
            digest,
            MODEL_VERSION,
            vector.astype("<f4").tobytes(),
        ),
    )


def save_semantic_result(
    connection,
    record,
    policy,
    category_key,
    signature,
    rankings,
    status,
    reason=None,
):
    """Save a semantic result and its processing context."""

    connection.execute(
        """
        INSERT INTO semantic_results (
            media_id, policy_key,
            model_version, category_key,
            sha256, source_signature,
            rankings_json, status, reason
        )
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT(
            media_id, policy_key,
            model_version, category_key
        ) DO UPDATE SET
            sha256 = excluded.sha256,
            source_signature = excluded.source_signature,
            rankings_json = excluded.rankings_json,
            status = excluded.status,
            reason = excluded.reason,
            processed_at = CURRENT_TIMESTAMP
        """,
        (
            record["id"],
            policy,
            MODEL_VERSION,
            category_key,
            record["content_hash"],
            signature,
            json.dumps(rankings) if rankings is not None else None,
            status,
            reason,
        ),
    )


def run_semantic_analysis(
    connection,
    scan_ids,
    categories=None,
    sensitive_threshold=DEFAULT_SENSITIVE_THRESHOLD,
    review_threshold=DEFAULT_REVIEW_THRESHOLD,
    excluded_directories=None,
    limit=None,
    progress=None,
    classifier_factory=SemanticClassifier,
):
    """Classify eligible images and reuse saved embeddings."""

    scan_ids = tuple(dict.fromkeys(scan_ids))

    if not scan_ids:
        raise ValueError("At least one scan ID is required")

    if limit is not None and limit < 1:
        raise ValueError("Limit must be positive")

    if categories is None:
        categories = load_categories()

    category_key = make_category_key(categories)

    policy = make_policy_key(
        sensitive_threshold, review_threshold
    )

    for scan_id in scan_ids:

        row = connection.execute(
            "SELECT status FROM scan_runs WHERE id = ?",
            (scan_id,),
        ).fetchone()

        if row is None or row["status"] != "completed":
            raise ValueError(f"Scan {scan_id} is incomplete")

    initialize_semantic_storage(connection)

    exclusions = [
        Path(os.path.abspath(path))
        for path in (excluded_directories or [])
    ]

    stats = {
        "eligible": 0,
        "gated_out": 0,
        "new_embeddings": 0,
        "reused_embeddings": 0,
        "reused_rankings": 0,
        "ranked": 0,
        "review": 0,
    }

    classifier = None
    pending = 0
    last_checkpoint = time.monotonic()

    def get_classifier():

        nonlocal classifier

        if classifier is None:
            classifier = classifier_factory()

        return classifier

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

            # Require completed metadata and current
            # sensitive-content screening.
            if (
                record["detected_type"] != "image"
                or record["metadata_status"] != "completed"
                or record["sensitive_category"] != "not_flagged"
                or not record["content_hash"]
            ):
                stats["gated_out"] += 1
                continue

            if limit is not None and stats["eligible"] >= limit:
                break

            stats["eligible"] += 1
            signature = None
            rankings = None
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

                # Reuse an existing ranking for identical
                # content and identical category definitions.
                cached = connection.execute(
                    """
                    SELECT rankings_json
                    FROM semantic_results
                    WHERE sha256 = ?
                    AND model_version = ?
                    AND policy_key = ?
                    AND category_key = ?
                    AND status = 'completed'
                    LIMIT 1
                    """,
                    (
                        digest, MODEL_VERSION,
                        policy, category_key,
                    ),
                ).fetchone()

                if cached is not None:

                    rankings = json.loads(
                        cached["rankings_json"]
                    )

                    stats["reused_rankings"] += 1

                else:

                    embedding = get_embedding(
                        connection, digest
                    )

                    if embedding is None:

                        embedding = get_classifier().embed_image(
                            path
                        )

                        if inventory_signature(record) != signature:
                            raise OSError(
                                "Source changed during inference"
                            )

                        save_embedding(
                            connection, digest, embedding
                        )

                        stats["new_embeddings"] += 1

                    else:

                        stats["reused_embeddings"] += 1

                    rankings = get_classifier().rank_categories(
                        embedding, categories
                    )

                if inventory_signature(record) != signature:
                    raise OSError(
                        "Source changed during classification"
                    )

                stats["ranked"] += 1

            except (OSError, ImageDecodeError) as error:

                rankings = None
                status = "review"
                reason = str(error)

                stats["review"] += 1

            save_semantic_result(
                connection,
                record,
                policy,
                category_key,
                signature,
                rankings,
                status,
                reason,
            )

            pending += 1
            now = time.monotonic()

            if pending >= 100 or now - last_checkpoint >= 5:

                connection.commit()

                pending = 0
                last_checkpoint = now

                if progress is not None:
                    progress(dict(stats))

    except KeyboardInterrupt:

        connection.commit()
        raise

    except Exception:

        connection.rollback()
        raise

    connection.commit()

    return stats


def main():
    """Command-line interface for semantic analysis."""

    parser = argparse.ArgumentParser(
        description="Persistent local CLIP image classification"
    )

    parser.add_argument("scan_ids", type=int, nargs="+")
    parser.add_argument("--exclude", action="append", default=[])
    parser.add_argument("--limit", type=int, default=None)

    parser.add_argument(
        "--categories",
        type=Path,
        default=CATEGORY_PATH,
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
            f"New embeddings: {stats['new_embeddings']:,} | "
            f"Reused rankings: {stats['reused_rankings']:,} | "
            f"Review: {stats['review']:,}",
            flush=True,
        )

    try:

        stats = run_semantic_analysis(
            connection,
            args.scan_ids,
            categories=load_categories(args.categories),
            sensitive_threshold=args.sensitive_threshold,
            review_threshold=args.review_threshold,
            excluded_directories=args.exclude,
            limit=args.limit,
            progress=show_progress,
        )

        print("\n--- Semantic Analysis Summary ---")

        for name, value in stats.items():
            print(
                f"{name.replace('_', ' ').title()}: {value:,}"
            )

    except KeyboardInterrupt:

        print("\nInterrupted. Saved embeddings retained.")
        raise SystemExit(130)

    finally:

        connection.close()


if __name__ == "__main__":
    main()
