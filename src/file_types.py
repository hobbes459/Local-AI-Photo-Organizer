"""Supported image and video file formats."""

from pathlib import Path


IMAGE_EXTENSIONS = frozenset({
    # Common photographs
    ".jpg", ".jpeg", ".jpe", ".jfif", ".jif", ".jfi",

    # Standard image formats
    ".png", ".bmp", ".dib", ".gif", ".tif", ".tiff",

    # Modern image formats
    ".webp", ".heic", ".heif", ".avif", ".jxl",

    # Legacy mobile image formats
    ".wbmp", ".mbm",

    # Camera RAW formats
    ".raw", ".dng", ".cr2", ".cr3", ".crw",
    ".nef", ".nrw", ".arw", ".srf", ".sr2",
    ".orf", ".rw2", ".raf", ".pef", ".srw", ".x3f",

    # Graphics and additional image formats
    ".ico", ".psd", ".psb", ".tga", ".pcx",
    ".jp2", ".j2k", ".ppm", ".pgm", ".pbm",
    ".pnm", ".pspimage"
})


VIDEO_EXTENSIONS = frozenset({
    # Legacy mobile phone formats
    ".3gp", ".3g2", ".3gpp", ".3gpp2", ".3gp2",

    # Common video formats
    ".mp4", ".mov", ".m4v", ".mkv", ".webm",

    # Legacy webcam and Windows formats
    ".avi", ".wmv", ".asf", ".mjpeg", ".mjpg",

    # MPEG formats
    ".mpg", ".mpeg", ".mpe", ".m1v", ".m2v",

    # Legacy internet video formats
    ".flv", ".f4v", ".rm", ".rmvb",
    ".divx", ".xvid",

    # Camcorder formats
    ".mod", ".tod", ".dv", ".mts",
    ".m2ts", ".m2t",

    # Additional video formats
    ".qt", ".vob", ".ts", ".ogv", ".ogm", ".amv"
})


def get_media_type(filename):
    """Identify a potential media file by its extension."""

    extension = Path(filename).suffix.lower()

    if extension in IMAGE_EXTENSIONS:
        return "image"

    if extension in VIDEO_EXTENSIONS:
        return "video"

    return None


def is_image_file(filename):
    """Return True for supported image extensions."""
    return get_media_type(filename) == "image"


def is_video_file(filename):
    """Return True for supported video extensions."""
    return get_media_type(filename) == "video"
