"""Conservative facial similarity grouping."""

from dataclasses import dataclass
from typing import Optional

import numpy as np

from src.face_analysis import (
    normalize_face_embedding,
    EMBEDDING_DIMENSIONS,
)


GROUPING_VERSION = "representative-v1"

DEFAULT_MATCH_THRESHOLD = 0.60
DEFAULT_AMBIGUITY_MARGIN = 0.05


@dataclass(frozen=True)
class FaceCandidate:
    """Reference a specific face in unique image contents."""

    sha256: str
    face_index: int
    embedding: np.ndarray

    @property
    def key(self):

        return (self.sha256, self.face_index)


@dataclass(frozen=True)
class FaceAssignment:
    """Record a suggested grouping decision."""

    face_key: tuple
    anchor_key: Optional[tuple]
    status: str
    similarity: Optional[float]
    competing_similarity: Optional[float]
    reason: Optional[str] = None


def group_faces(
    candidates,
    match_threshold=DEFAULT_MATCH_THRESHOLD,
    ambiguity_margin=DEFAULT_AMBIGUITY_MARGIN,
):
    """Suggest person groups using fixed representative faces.

    Group anchors remain unchanged during processing.

    Ambiguous faces are retained for review instead of
    being assigned to an uncertain identity group.
    """

    if not 0 < match_threshold <= 1:

        raise ValueError("Invalid matching threshold")

    if not 0 <= ambiguity_margin <= 1:

        raise ValueError("Invalid ambiguity margin")

    # Stable ordering makes repeated grouping predictable.
    candidates = sorted(
        candidates,
        key=lambda candidate: candidate.key,
    )

    keys = [candidate.key for candidate in candidates]

    if len(set(keys)) != len(keys):

        raise ValueError("Duplicate face reference")

    # Allocate storage for possible group representatives.
    representatives = np.empty(
        (len(candidates), EMBEDDING_DIMENSIONS),
        dtype=np.float32,
    )

    anchors = []
    group_images = []
    assignments = []

    for candidate in candidates:

        embedding = normalize_face_embedding(
            candidate.embedding
        )

        best_index = None
        best_score = None
        second_score = None

        group_count = len(anchors)

        if group_count:

            # Vectorized cosine similarity comparison.
            similarities = np.einsum(
                "ij,j->i",
                representatives[:group_count],
                embedding,
                optimize=False,
            )

            similarities = np.clip(
                similarities, -1.0, 1.0
            )

            best_index = int(
                np.argmax(similarities)
            )

            best_score = float(
                similarities[best_index]
            )

            if group_count > 1:

                competing = similarities.copy()
                competing[best_index] = -np.inf

                second_score = float(
                    np.max(competing)
                )

        # No sufficiently similar representative exists.
        if (
            best_score is None
            or best_score < match_threshold
        ):

            representatives[group_count] = embedding

            anchors.append(candidate.key)

            group_images.append({
                candidate.sha256
            })

            assignments.append(
                FaceAssignment(
                    face_key=candidate.key,
                    anchor_key=candidate.key,
                    status="new_group",
                    similarity=best_score,
                    competing_similarity=second_score,
                )
            )

            continue

        # Avoid forcing a decision when two groups
        # produce nearly identical similarity scores.
        if (
            second_score is not None
            and best_score - second_score
                < ambiguity_margin
        ):

            assignments.append(
                FaceAssignment(
                    face_key=candidate.key,
                    anchor_key=None,
                    status="review",
                    similarity=best_score,
                    competing_similarity=second_score,
                    reason="Competing group matches",
                )
            )

            continue

        # Normally, two independently detected faces
        # in one photograph represent different people.
        # Collages and reflections can be exceptions.
        if candidate.sha256 in group_images[best_index]:

            assignments.append(
                FaceAssignment(
                    face_key=candidate.key,
                    anchor_key=None,
                    status="review",
                    similarity=best_score,
                    competing_similarity=second_score,
                    reason="Group already present in image",
                )
            )

            continue

        group_images[best_index].add(
            candidate.sha256
        )

        assignments.append(
            FaceAssignment(
                face_key=candidate.key,
                anchor_key=anchors[best_index],
                status="matched",
                similarity=best_score,
                competing_similarity=second_score,
            )
        )

    return assignments
