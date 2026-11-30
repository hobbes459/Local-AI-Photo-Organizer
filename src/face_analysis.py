"""Local face detection, alignment and feature extraction."""

from pathlib import Path

import cv2
import numpy as np

from src.image_decoder import decode_image


MODEL_DIRECTORY = (
    Path(__file__).resolve().parents[1]
    / "models"
    / "Faces"
)

MODEL_VERSION = "yunet-2023mar-sface-2021dec-v1"

EMBEDDING_DIMENSIONS = 128

DEFAULT_DETECTION_THRESHOLD = 0.85
DEFAULT_MAX_IMAGE_SIDE = 1280


def normalize_face_embedding(vector):
    """Normalize a facial embedding to unit length."""

    vector = np.asarray(
        vector, dtype=np.float32
    ).reshape(-1)

    if vector.size != EMBEDDING_DIMENSIONS:
        raise ValueError("Invalid facial embedding dimensions")

    norm = np.linalg.norm(vector)

    if not np.isfinite(norm) or norm <= 0:
        raise ValueError("Invalid facial embedding")

    return vector / norm


def face_similarity(first, second):
    """Calculate cosine similarity between two embeddings."""

    first = normalize_face_embedding(first)
    second = normalize_face_embedding(second)

    return float(
        np.clip(np.dot(first, second), -1.0, 1.0)
    )


class FaceAnalyzer:
    """Reusable local YuNet and SFace processing engine."""

    def __init__(
        self,
        model_directory=MODEL_DIRECTORY,
        detection_threshold=DEFAULT_DETECTION_THRESHOLD,
        max_image_side=DEFAULT_MAX_IMAGE_SIDE,
        detector=None,
        recognizer=None,
    ):

        if not 0 < detection_threshold <= 1:
            raise ValueError("Invalid detection threshold")

        if max_image_side < 32:
            raise ValueError("Invalid maximum image size")

        directory = Path(model_directory)

        self.detection_threshold = detection_threshold
        self.max_image_side = max_image_side

        self.detector = (
            detector if detector is not None
            else cv2.FaceDetectorYN.create(
                str(
                    directory
                    / "face_detection_yunet_2023mar.onnx"
                ),
                "",
                (320, 320),
                detection_threshold,
                0.3,
                5000,
                cv2.dnn.DNN_BACKEND_OPENCV,
                cv2.dnn.DNN_TARGET_CPU,
            )
        )

        self.recognizer = (
            recognizer if recognizer is not None
            else cv2.FaceRecognizerSF.create(
                str(
                    directory
                    / "face_recognition_sface_2021dec.onnx"
                ),
                "",
                cv2.dnn.DNN_BACKEND_OPENCV,
                cv2.dnn.DNN_TARGET_CPU,
            )
        )

    def analyze_rgb(self, rgb):
        """Detect and extract features from all detected faces."""

        if (
            rgb.ndim != 3
            or rgb.shape[2] != 3
            or rgb.dtype != np.uint8
        ):
            raise ValueError("Expected uint8 RGB image")

        height, width = rgb.shape[:2]

        if min(width, height) < 32:
            raise ValueError("Image too small for face analysis")

        # OpenCV models expect BGR pixel ordering.
        original = cv2.cvtColor(
            rgb, cv2.COLOR_RGB2BGR
        )

        scale = min(
            1.0,
            self.max_image_side / max(width, height),
        )

        detection_width = max(1, round(width * scale))
        detection_height = max(1, round(height * scale))

        if min(detection_width, detection_height) < 32:
            raise ValueError("Unsupported image aspect ratio")

        if scale < 1.0:

            detection_image = cv2.resize(
                original,
                (detection_width, detection_height),
                interpolation=cv2.INTER_AREA,
            )

        else:

            detection_image = original

        self.detector.setInputSize((
            detection_width,
            detection_height,
        ))

        _, faces = self.detector.detect(detection_image)

        if faces is None or len(faces) == 0:
            return []

        results = []

        scale_x = width / detection_width
        scale_y = height / detection_height

        for detection in faces:

            face = np.asarray(
                detection,
                dtype=np.float32,
            ).reshape(-1).copy()

            if face.size != 15:
                raise ValueError("Unexpected face detection format")

            if not np.isfinite(face).all():
                raise ValueError("Invalid facial landmarks")

            score = float(face[14])

            if score < self.detection_threshold:
                continue

            if face[2] <= 0 or face[3] <= 0:
                raise ValueError("Invalid facial bounding box")

            # Map the bounding box and landmarks back
            # to the original decoded image dimensions.
            face[0:14:2] *= scale_x
            face[1:14:2] *= scale_y

            # Align the face using its original-resolution
            # pixel data and the five facial landmarks.
            aligned = self.recognizer.alignCrop(
                original, face
            )

            embedding = normalize_face_embedding(
                self.recognizer.feature(aligned)
            )

            results.append({
                "bounding_box": [
                    float(value) for value in face[:4]
                ],
                "landmarks": [
                    float(value) for value in face[4:14]
                ],
                "detection_score": score,
                "embedding": embedding,
            })

        # Return detections in a consistent spatial order.
        results.sort(
            key=lambda item: (
                item["bounding_box"][1],
                item["bounding_box"][0],
            )
        )

        return results

    def analyze_file(self, filename):
        """Analyze an image without creating any additional files."""

        return self.analyze_rgb(
            decode_image(filename)
        )
