"""Coordinate existing media analysis components."""

import time

from pathlib import Path

from src.metadata_inventory import run_metadata_analysis
from src.sensitive_inventory import run_sensitive_analysis
from src.visual_inventory import run_visual_analysis
from src.semantic_inventory import run_semantic_analysis
from src.face_inventory import run_face_analysis
from src.quality_inventory import run_quality_analysis
from src.person_inventory import run_person_grouping


PIPELINE_VERSION = "1"


def run_processing_pipeline(
    connection,
    scan_ids,
    excluded_directories=None,
    progress=None,
):
    """Analyze existing inventories without transferring files."""

    scan_ids = tuple(dict.fromkeys(scan_ids))

    if not scan_ids:

        raise ValueError("At least one scan ID is required")

    # Validate all requested inventories before starting.
    for scan_id in scan_ids:

        row = connection.execute(
            "SELECT status FROM scan_runs WHERE id = ?",
            (scan_id,),
        ).fetchone()

        if row is None or row["status"] != "completed":

            raise ValueError(
                f"Scan {scan_id} is incomplete"
            )

    exclusions = [
        str(Path(path).resolve())
        for path in (excluded_directories or [])
    ]

    stages = (
        (
            "metadata",
            run_metadata_analysis,
            {},
        ),
        (
            "sensitive",
            run_sensitive_analysis,
            {"require_metadata": True},
        ),
        (
            "visual_duplicates",
            run_visual_analysis,
            {},
        ),
        (
            "semantic",
            run_semantic_analysis,
            {},
        ),
        (
            "faces",
            run_face_analysis,
            {},
        ),
        (
            "quality",
            run_quality_analysis,
            {},
        ),
        (
            "person_groups",
            run_person_grouping,
            {},
        ),
    )

    report = {
        "pipeline_version": PIPELINE_VERSION,
        "scan_ids": list(scan_ids),
        "stages": {},
    }

    started_all = time.perf_counter()

    for name, operation, options in stages:

        started = time.perf_counter()

        if progress is not None:
            progress(name, "started", {})

        # Person grouping does not currently expose
        # the standard progress callback.
        if name != "person_groups":

            options = {
                **options,
                "progress": (
                    lambda stats, stage=name:
                    progress(stage, "processing", stats)
                ) if progress is not None else None,
            }

        result = operation(
            connection,
            scan_ids,
            excluded_directories=exclusions,
            **options,
        )

        result = dict(result)

        result["elapsed_seconds"] = round(
            time.perf_counter() - started, 3
        )

        report["stages"][name] = result

        if progress is not None:
            progress(name, "completed", result)

    report["elapsed_seconds"] = round(
        time.perf_counter() - started_all, 3
    )

    return report
