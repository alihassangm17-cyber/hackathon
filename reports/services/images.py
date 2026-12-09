"""Image validation, perceptual hashing (dHash & pHash), and visual similarity utilities."""

from __future__ import annotations

import logging
import math
from io import BytesIO
from pathlib import Path
from statistics import median
from typing import TYPE_CHECKING

from django.core.exceptions import ValidationError
from django.core.files.base import ContentFile
from PIL import Image, ImageOps, UnidentifiedImageError

if TYPE_CHECKING:
    from reports.models import Report

logger = logging.getLogger(__name__)

MAX_IMAGE_SIZE_BYTES = 5 * 1024 * 1024  # 5 MB
MAX_IMAGE_DIMENSION = 6000
MAX_IMAGE_PIXELS = 25_000_000
ALLOWED_IMAGE_FORMATS = {"JPEG", "PNG", "WEBP"}

# Precomputed 8x32 cosine table for fast 32x32 -> 8x8 2D DCT-II pHash.
_DCT_SIZE = 32
_PHASH_BLOCK = 8
_COS_TABLE = [
    [
        math.cos(((2 * n + 1) * k * math.pi) / (2 * _DCT_SIZE))
        for n in range(_DCT_SIZE)
    ]
    for k in range(_PHASH_BLOCK)
]


def _open_image_safely(image_source) -> tuple[Image.Image, str]:
    """Open an image source, verify integrity, apply EXIF transpose, and return (image, format)."""
    if hasattr(image_source, "seek"):
        image_source.seek(0)

    previous_max_pixels = Image.MAX_IMAGE_PIXELS
    Image.MAX_IMAGE_PIXELS = MAX_IMAGE_PIXELS
    try:
        try:
            with Image.open(image_source) as probe:
                img_format = (probe.format or "").upper()
                probe.verify()
        except (UnidentifiedImageError, Image.DecompressionBombError, OSError, ValueError) as exc:
            raise ValidationError("Uploaded file is not a valid or supported image.") from exc

        if img_format not in ALLOWED_IMAGE_FORMATS:
            raise ValidationError(
                f"Unsupported image format '{img_format}'. Allowed formats: JPEG, PNG, WEBP."
            )

        if hasattr(image_source, "seek"):
            image_source.seek(0)

        img = Image.open(image_source)
        img.load()
        width, height = img.size
        if width <= 0 or height <= 0:
            raise ValidationError("Image has invalid dimensions.")
        if width > MAX_IMAGE_DIMENSION or height > MAX_IMAGE_DIMENSION:
            raise ValidationError(
                f"Image dimensions exceed the maximum allowed size of {MAX_IMAGE_DIMENSION}x{MAX_IMAGE_DIMENSION} pixels."
            )

        transposed = ImageOps.exif_transpose(img)
        if transposed is not img:
            img.close()
            img = transposed
        return img, img_format
    finally:
        Image.MAX_IMAGE_PIXELS = previous_max_pixels


def validate_uploaded_image(image) -> ContentFile:
    """Validate uploaded image size/format/dimensions and return a clean EXIF-stripped ContentFile."""
    if image is None:
        raise ValidationError("No image provided.")

    size = getattr(image, "size", None)
    if size is not None and size > MAX_IMAGE_SIZE_BYTES:
        raise ValidationError("Image file size cannot exceed 5 MB.")

    img, img_format = _open_image_safely(image)
    try:
        clean_mode = "RGBA" if img.mode in ("RGBA", "LA", "PA") and img_format != "JPEG" else "RGB"
        converted = img.convert(clean_mode)
        clean_img = Image.new(clean_mode, converted.size)
        clean_img.paste(converted)

        output = BytesIO()
        save_format = img_format
        save_kwargs = {"optimize": True}
        if save_format == "JPEG":
            save_kwargs["quality"] = 90

        clean_img.save(output, format=save_format, **save_kwargs)
        raw_bytes = output.getvalue()
        if len(raw_bytes) > MAX_IMAGE_SIZE_BYTES:
            raise ValidationError("Processed image exceeds the 5 MB size limit.")

        original_name = Path(getattr(image, "name", f"upload.{save_format.lower()}")).stem or "upload"
        ext = "jpg" if save_format == "JPEG" else save_format.lower()
        return ContentFile(raw_bytes, name=f"{original_name}.{ext}")
    finally:
        img.close()


def calculate_dhash(image) -> str:
    """Calculate a 64-bit difference hash (16-char hex string) for an image."""
    img, _ = _open_image_safely(image)
    try:
        grayscale = img.convert("L").resize((9, 8), Image.Resampling.LANCZOS)
        get_pixels = getattr(grayscale, "get_flattened_data", grayscale.getdata)
        pixels = list(get_pixels())
        bits = 0
        for row in range(8):
            row_offset = row * 9
            for col in range(8):
                left = pixels[row_offset + col]
                right = pixels[row_offset + col + 1]
                bits = (bits << 1) | (1 if left > right else 0)
        return f"{bits:016x}"
    finally:
        img.close()


def calculate_phash(image) -> str:
    """Calculate a 64-bit perceptual DCT hash (16-char hex string) for an image."""
    img, _ = _open_image_safely(image)
    try:
        grayscale = img.convert("L").resize(
            (_DCT_SIZE, _DCT_SIZE), Image.Resampling.LANCZOS
        )
        get_pixels = getattr(grayscale, "get_flattened_data", grayscale.getdata)
        pixels = list(get_pixels())

        # Compute 1D DCT along columns for each row (keeping top 8 frequency columns),
        # then 1D DCT along rows (keeping top 8 frequency rows).
        row_dct = [
            [
                sum(
                    pixels[r * _DCT_SIZE + c] * _COS_TABLE[u][c]
                    for c in range(_DCT_SIZE)
                )
                for u in range(_PHASH_BLOCK)
            ]
            for r in range(_DCT_SIZE)
        ]

        dct_low: list[float] = []
        for v in range(_PHASH_BLOCK):
            for u in range(_PHASH_BLOCK):
                val = sum(row_dct[r][u] * _COS_TABLE[v][r] for r in range(_DCT_SIZE))
                dct_low.append(val)

        # Threshold against median of AC components (excluding DC component at index 0).
        ac_median = median(dct_low[1:])
        bits = 0
        for coeff in dct_low:
            bits = (bits << 1) | (1 if coeff > ac_median else 0)
        return f"{bits:016x}"
    finally:
        img.close()


def calculate_color_histogram(image) -> list[float]:
    """Generate a 24-bin normalized RGB histogram (8 bins per channel, each channel sums to 1.0)."""
    img, _ = _open_image_safely(image)
    try:
        rgb = img.convert("RGB")
        total_pixels = rgb.width * rgb.height
        if total_pixels <= 0:
            return [0.0] * 24

        raw_hist = rgb.histogram()
        normalized: list[float] = []
        for channel_idx in range(3):
            channel_offset = channel_idx * 256
            for bin_idx in range(8):
                start = channel_offset + bin_idx * 32
                bin_sum = sum(raw_hist[start : start + 32])
                normalized.append(round(bin_sum / total_pixels, 6))
        return normalized
    finally:
        img.close()


def populate_report_image_metadata(report: Report) -> None:
    """Validate and clean report.image (if present) and populate dHash, pHash, and histogram."""
    if not report.image:
        report.image_hash = ""
        report.image_phash = ""
        report.image_hist = None
        return

    cleaned_file = validate_uploaded_image(report.image)
    report.image.save(cleaned_file.name, cleaned_file, save=False)
    report.image_hash = calculate_dhash(cleaned_file)
    report.image_phash = calculate_phash(cleaned_file)
    report.image_hist = calculate_color_histogram(cleaned_file)


def hamming_distance(hash1: str, hash2: str) -> int:
    """Compute Hamming distance between two 16-character hexadecimal 64-bit hashes."""
    if not hash1 or not hash2 or len(hash1) != 16 or len(hash2) != 16:
        raise ValueError("Both hashes must be 16-character hexadecimal strings.")
    try:
        val1 = int(hash1, 16)
        val2 = int(hash2, 16)
    except ValueError as exc:
        raise ValueError("Invalid hexadecimal hash.") from exc
    return (val1 ^ val2).bit_count()


def _extract_report_visual_features(report: Report) -> tuple[str, str, list[float] | None]:
    """Return (dhash, phash, histogram) using stored metadata or reading image on demand."""
    dhash = report.image_hash
    phash = getattr(report, "image_phash", "")
    hist = report.image_hist

    if report.image and (not dhash or not phash or hist is None):
        with report.image.open("rb") as fh:
            if not dhash:
                dhash = calculate_dhash(fh)
            if not phash:
                phash = calculate_phash(fh)
            if hist is None:
                hist = calculate_color_histogram(fh)

    return dhash, phash, hist


def calculate_visual_similarity(report1: Report, report2: Report) -> dict[str, float] | None:
    """
    Calculate multi-signal visual similarity (0-100) using dHash, pHash, and RGB histogram:
    visual_score = 0.35 * dhash_similarity + 0.45 * phash_similarity + 0.20 * histogram_similarity.
    """
    try:
        dhash1, phash1, hist1 = _extract_report_visual_features(report1)
        dhash2, phash2, hist2 = _extract_report_visual_features(report2)
    except (OSError, ValueError, ValidationError, UnidentifiedImageError) as exc:
        logger.warning(
            "Failed to extract visual features for pair (%s, %s): %s",
            report1.pk,
            report2.pk,
            exc,
        )
        return None

    if not dhash1 or not dhash2:
        return None

    dhash_sim = (1.0 - (hamming_distance(dhash1, dhash2) / 64.0)) * 100.0

    if isinstance(hist1, list) and isinstance(hist2, list) and len(hist1) == 24 and len(hist2) == 24:
        hist_sim = (sum(min(float(a), float(b)) for a, b in zip(hist1, hist2)) / 3.0) * 100.0
    else:
        hist_sim = dhash_sim

    if phash1 and phash2:
        phash_sim = (1.0 - (hamming_distance(phash1, phash2) / 64.0)) * 100.0
        visual_score = 0.35 * dhash_sim + 0.45 * phash_sim + 0.20 * hist_sim
    else:
        phash_sim = dhash_sim
        visual_score = 0.60 * dhash_sim + 0.40 * hist_sim

    return {
        "visual_score": round(max(0.0, min(100.0, visual_score)), 2),
        "dhash_similarity": round(max(0.0, min(100.0, dhash_sim)), 2),
        "phash_similarity": round(max(0.0, min(100.0, phash_sim)), 2),
        "histogram_similarity": round(max(0.0, min(100.0, hist_sim)), 2),
    }


def calculate_photo_similarity(report1: Report, report2: Report) -> float | None:
    """Return scalar visual similarity score (0-100) when both reports have eligible images."""
    details = calculate_visual_similarity(report1, report2)
    return details["visual_score"] if details is not None else None
