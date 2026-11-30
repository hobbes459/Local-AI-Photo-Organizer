"""Local CLIP image and text inference using ONNX Runtime."""

import json

from pathlib import Path

import numpy as np
import onnxruntime as ort

from PIL import Image
from tokenizers import Tokenizer

from src.image_decoder import decode_image


MODEL_DIRECTORY = (
    Path(__file__).resolve().parents[1]
    / "models"
    / "CLIP"
)

MODEL_VERSION = "xenova-clip-vit-b32-quantized-v1"
EMBEDDING_DIMENSIONS = 512
MAX_TEXT_TOKENS = 77


def normalize_embedding(vector):
    """Normalize an embedding to unit length."""

    vector = np.asarray(
        vector, dtype=np.float32
    ).reshape(-1)

    if vector.size != EMBEDDING_DIMENSIONS:
        raise ValueError("Unexpected embedding dimensions")

    norm = np.linalg.norm(vector)

    if not np.isfinite(norm) or norm <= 0:
        raise ValueError("Invalid embedding")

    return vector / norm


def prepare_image(rgb, configuration):
    """Prepare RGB pixels for the CLIP vision encoder."""

    if (
        rgb.ndim != 3
        or rgb.shape[2] != 3
        or rgb.dtype != np.uint8
    ):
        raise ValueError("Expected uint8 RGB image")

    image = Image.fromarray(rgb)

    # Resize while preserving the original aspect ratio.
    # CLIP uses a 224-pixel shortest edge.
    size = configuration["size"]["shortest_edge"]

    width, height = image.size

    if width <= height:
        new_width = size
        new_height = int(height * size / width)
    else:
        new_height = size
        new_width = int(width * size / height)

    image = image.resize(
        (new_width, new_height),
        Image.Resampling.BICUBIC,
    )

    # Extract the center crop required by the model.
    crop_width = configuration["crop_size"]["width"]
    crop_height = configuration["crop_size"]["height"]

    left = (new_width - crop_width) // 2
    top = (new_height - crop_height) // 2

    image = image.crop((
        left,
        top,
        left + crop_width,
        top + crop_height,
    ))

    pixels = np.asarray(
        image, dtype=np.float32
    ) / 255.0

    mean = np.asarray(
        configuration["image_mean"],
        dtype=np.float32,
    )

    std = np.asarray(
        configuration["image_std"],
        dtype=np.float32,
    )

    pixels = (pixels - mean) / std

    # Convert HWC pixel layout to NCHW tensor layout.
    pixels = np.transpose(pixels, (2, 0, 1))

    return np.ascontiguousarray(
        pixels[np.newaxis, ...],
        dtype=np.float32,
    )


class SemanticClassifier:
    """Reusable local CLIP vision and text encoders."""

    def __init__(self, model_directory=MODEL_DIRECTORY):

        directory = Path(model_directory)

        self.configuration = json.loads(
            (directory / "preprocessor_config.json")
            .read_text(encoding="utf-8")
        )

        self.tokenizer = Tokenizer.from_file(
            str(directory / "tokenizer.json")
        )

        self.tokenizer.enable_truncation(
            max_length=MAX_TEXT_TOKENS
        )

        self.tokenizer.no_padding()

        self.start_token = self.tokenizer.token_to_id(
            "<|startoftext|>"
        )

        self.end_token = self.tokenizer.token_to_id(
            "<|endoftext|>"
        )

        self.vision = ort.InferenceSession(
            str(directory / "vision_model_quantized.onnx"),
            providers=["CPUExecutionProvider"],
        )

        self.text = ort.InferenceSession(
            str(directory / "text_model_quantized.onnx"),
            providers=["CPUExecutionProvider"],
        )

        # Cache text embeddings within the current session.
        self.text_cache = {}

    def embed_rgb(self, rgb):
        """Generate a normalized image embedding."""

        tensor = prepare_image(
            rgb, self.configuration
        )

        output = self.vision.run(
            ["image_embeds"],
            {"pixel_values": tensor},
        )[0]

        return normalize_embedding(output)

    def embed_image(self, filename):
        """Decode an image and generate its embedding."""

        rgb = decode_image(filename)

        return self.embed_rgb(rgb)

    def embed_text(self, description):
        """Generate or reuse a normalized text embedding."""

        description = description.strip()

        if not description:
            raise ValueError("Empty text description")

        if description in self.text_cache:

            return self.text_cache[description]

        tokens = self.tokenizer.encode(
            description,
            add_special_tokens=True,
        ).ids

        if (
            not tokens
            or tokens[0] != self.start_token
            or tokens[-1] != self.end_token
            or len(tokens) > MAX_TEXT_TOKENS
        ):
            raise ValueError("Invalid CLIP token sequence")

        input_ids = np.asarray(
            [tokens], dtype=np.int64
        )

        output = self.text.run(
            ["text_embeds"],
            {"input_ids": input_ids},
        )[0]

        embedding = normalize_embedding(output)

        self.text_cache[description] = embedding

        return embedding

    def rank_categories(self, image_embedding, categories):
        """Rank descriptions using cosine similarity.

        Categories map descriptive labels to text prompts.
        Similarity scores are not calibrated probabilities.
        """

        image_embedding = normalize_embedding(
            image_embedding
        )

        results = []

        for label, description in categories.items():

            text_embedding = self.embed_text(description)

            similarity = float(
                np.dot(image_embedding, text_embedding)
            )

            similarity = float(
                np.clip(similarity, -1.0, 1.0)
            )

            results.append({
                "category": label,
                "description": description,
                "similarity": similarity,
            })

        return sorted(
            results,
            key=lambda item: item["similarity"],
            reverse=True,
        )
