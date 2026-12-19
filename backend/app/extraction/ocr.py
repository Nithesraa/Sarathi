"""Tesseract OCR preprocessing, confidence, and bounding-box extraction."""

from __future__ import annotations

import os
import shutil
from pathlib import Path
from typing import Any

import pytesseract
from PIL import Image, ImageEnhance, ImageOps

from app.extraction.base import (
    DEFAULT_EXTRACTION_TIMEOUT_SECONDS,
    MAX_IMAGE_PIXELS,
    MAX_RENDERED_DIM,
    ExtractionError,
)

# Guard against decompression bombs globally on Pillow image loads
Image.MAX_IMAGE_PIXELS = MAX_IMAGE_PIXELS


def resolve_tesseract_cmd() -> str:
    """Locate the native Tesseract binary without modifying system PATH."""
    candidates = [
        os.environ.get("TESSERACT_CMD", "").strip(),
        r"D:\sarathi-cache\tesseract\tesseract.exe",
        r"C:\Program Files\Tesseract-OCR\tesseract.exe",
        shutil.which("tesseract") or "",
    ]
    for cand in candidates:
        if cand and Path(cand).is_file():
            return cand
    raise ExtractionError("Tesseract OCR binary not found on local host")


def preprocess_for_ocr(img: Image.Image) -> Image.Image:
    """Convert to grayscale, enhance contrast, and bound dimensions for 8 GB RAM."""
    width, height = img.size
    if width <= 0 or height <= 0 or (width * height) > MAX_IMAGE_PIXELS:
        raise ExtractionError(f"Image dimensions ({width}x{height}) exceed safety limits")

    gray = ImageOps.grayscale(img)
    # Upscale small screenshots for cleaner OCR while staying within MAX_RENDERED_DIM
    max_side = max(gray.size)
    if max_side < 800:
        scale = min(2.0, MAX_RENDERED_DIM / max_side)
        new_size = (max(1, int(gray.width * scale)), max(1, int(gray.height * scale)))
        gray = gray.resize(new_size, Image.Resampling.LANCZOS)
    elif max_side > MAX_RENDERED_DIM:
        scale = MAX_RENDERED_DIM / max_side
        new_size = (max(1, int(gray.width * scale)), max(1, int(gray.height * scale)))
        gray = gray.resize(new_size, Image.Resampling.LANCZOS)

    auto = ImageOps.autocontrast(gray, cutoff=1)
    enhanced = ImageEnhance.Contrast(auto).enhance(1.3)
    if enhanced is not auto:
        auto.close()
    if gray is not enhanced:
        gray.close()
    return enhanced


def run_ocr_on_pil_image(
    img: Image.Image,
    *,
    lang: str = "eng",
    timeout_seconds: int = DEFAULT_EXTRACTION_TIMEOUT_SECONDS,
    max_boxes: int = 200,
) -> tuple[str, float | None, list[dict[str, Any]]]:
    """Run Tesseract OCR on a PIL image and return (text, mean_conf, bounding_boxes)."""
    pytesseract.pytesseract.tesseract_cmd = resolve_tesseract_cmd()
    processed: Image.Image | None = None
    try:
        processed = preprocess_for_ocr(img)
        data = pytesseract.image_to_data(
            processed,
            lang=lang,
            config="--psm 6",
            timeout=timeout_seconds,
            output_type=pytesseract.Output.DICT,
        )
    except RuntimeError as exc:
        raise ExtractionError(f"OCR execution timed out or failed: {exc}") from exc
    except Exception as exc:
        raise ExtractionError(f"OCR failed: {exc}") from exc
    finally:
        if processed is not None:
            processed.close()

    words: list[str] = []
    confs: list[float] = []
    boxes: list[dict[str, Any]] = []

    n = len(data.get("text", []))
    # Reconstruct lines grouped by (block_num, par_num, line_num)
    lines: dict[tuple[int, int, int], list[str]] = {}
    for i in range(n):
        txt = str(data["text"][i] or "").strip()
        if not txt:
            continue
        words.append(txt)
        try:
            conf_val = float(data["conf"][i])
        except (TypeError, ValueError):
            conf_val = -1.0
        if conf_val >= 0:
            confs.append(conf_val)
        key = (
            int(data.get("block_num", [0] * n)[i]),
            int(data.get("par_num", [0] * n)[i]),
            int(data.get("line_num", [0] * n)[i]),
        )
        lines.setdefault(key, []).append(txt)
        if len(boxes) < max_boxes:
            boxes.append(
                {
                    "text": txt,
                    "left": int(data["left"][i]),
                    "top": int(data["top"][i]),
                    "width": int(data["width"][i]),
                    "height": int(data["height"][i]),
                    "conf": round(conf_val, 2),
                }
            )

    text_out = "\n".join(" ".join(line_words) for line_words in lines.values()).strip()
    mean_conf = round(sum(confs) / len(confs), 2) if confs else None
    return text_out, mean_conf, boxes
