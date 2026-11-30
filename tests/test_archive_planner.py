"""Tests for deterministic media archive planning."""

import unittest

from dataclasses import replace

from src.archive_planner import (
    ArchiveCandidate,
    build_archive_plan,
    route_candidate,
    safe_filename,
)


def candidate(media_id=1, **changes):

    original = ArchiveCandidate(
        media_id=media_id,
        path=f"D:/Photos/Photo{media_id}.jpg",
        size_bytes=1000,
        sha256=f"{media_id:064x}",
        metadata_type="image",
        sensitive_category="not_flagged",
        capture_date="2008-07-15",
        date_confidence="high",
        rankings=(
            {
                "category": "Music and Instruments",
                "similarity": 0.30,
            },
            {
                "category": "Other",
                "similarity": 0.20,
            },
        ),
    )

    return replace(original, **changes)


class ArchivePlannerTests(unittest.TestCase):

    def test_normal_photo_routing(self):

        plan = build_archive_plan([candidate()])

        item = plan["entries"][0]

        self.assertEqual(item["action"], "copy")

        self.assertEqual(
            item["destination"],
            r"01 - Photographs\Music and Instruments\2008\07\Photo1.jpg",
        )

    def test_sensitive_content_precedence(self):

        image = candidate(
            sensitive_category="sensitive",
            visual_match=True,
            person_folder="Example Person",
        )

        _, directories = route_candidate(image)

        self.assertEqual(
            directories[:2],
            (
                "05 - Sensitive Content",
                "Flagged Images",
            ),
        )

    def test_unprocessed_image_private_review(self):

        image = candidate(
            sensitive_category="unprocessed"
        )

        _, directories = route_candidate(image)

        self.assertEqual(
            directories[:2],
            (
                "05 - Sensitive Content",
                "Unprocessed Media",
            ),
        )

    def test_exact_duplicate_consolidation(self):

        first = candidate(1)

        second = candidate(
            2,
            sha256=first.sha256,
        )

        plan = build_archive_plan([first, second])

        summary = plan["summary"]

        self.assertEqual(summary["copy"], 1)
        self.assertEqual(summary["exact_duplicate"], 1)
        self.assertEqual(summary["required_bytes"], 1000)

        self.assertEqual(
            summary["duplicate_bytes_avoided"],
            1000,
        )

        self.assertEqual(
            plan["entries"][0]["destination"],
            plan["entries"][1]["destination"],
        )

    def test_conflicting_duplicate_classifications(self):

        first = candidate(1)

        second = candidate(
            2,
            sha256=first.sha256,
            sensitive_category="sensitive",
        )

        plan = build_archive_plan([first, second])

        self.assertEqual(
            plan["summary"]["copy"], 1
        )

        for entry in plan["entries"]:

            self.assertTrue(
                entry["destination"].startswith(
                    "05 - Sensitive Content"
                )
            )

    def test_filename_collision_protection(self):

        first = candidate(
            1, path="D:/Photos/IMG_001.jpg"
        )

        second = candidate(
            2, path="E:/Backup/img_001.jpg"
        )

        plan = build_archive_plan([first, second])

        destinations = {
            item["destination"].casefold()
            for item in plan["entries"]
        }

        self.assertEqual(len(destinations), 2)

    def test_non_media_and_unverified_sources(self):

        plan = build_archive_plan([
            candidate(1, metadata_type="non_media"),
            candidate(2, sha256=None),
            candidate(3, source_state="unavailable"),
            candidate(4, source_state="excluded"),
        ])

        summary = plan["summary"]

        self.assertEqual(summary["copy"], 0)
        self.assertEqual(summary["excluded"], 2)
        self.assertEqual(summary["pending"], 2)
        self.assertEqual(summary["required_bytes"], 0)

    def test_video_routing(self):

        plan = build_archive_plan([
            candidate(
                path="D:/Videos/VIDEO001.3gp",
                metadata_type="video",
                sensitive_category=None,
            )
        ])

        item = plan["entries"][0]

        self.assertTrue(
            item["destination"].startswith("02 - Videos")
        )

        self.assertTrue(
            item["video_content_unreviewed"]
        )

    def test_quality_flags_do_not_change_category(self):

        original = candidate()

        flagged = replace(
            original,
            quality_flags=("possible_blur", "low_resolution"),
        )

        self.assertEqual(
            route_candidate(original),
            route_candidate(flagged),
        )

    def test_ambiguous_category_requires_review(self):

        image = candidate(
            rankings=(
                {"category": "Vehicles", "similarity": 0.25},
                {"category": "Home and Property", "similarity": 0.249},
            )
        )

        _, directories = route_candidate(image)

        self.assertEqual(
            directories[0],
            "07 - Requires Review",
        )

    def test_estimated_date_provenance(self):

        image = candidate(date_confidence="low")

        _, directories = route_candidate(image)

        self.assertEqual(
            directories[-3:],
            ("Estimated Date", "2008", "07"),
        )

    def test_safe_windows_filename(self):

        self.assertEqual(
            safe_filename("D:/Photos/CON.jpg"),
            "_CON.jpg",
        )

        self.assertEqual(
            safe_filename("D:/Photos/Bad?Name.jpg"),
            "Bad_Name.jpg",
        )

    def test_deterministic_planning(self):

        candidates = [
            candidate(1),
            candidate(2),
            candidate(3),
        ]

        self.assertEqual(
            build_archive_plan(candidates),
            build_archive_plan(reversed(candidates)),
        )


if __name__ == "__main__":
    unittest.main()
