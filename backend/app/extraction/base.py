"""Base contracts, limits, and error types for local document extraction."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Protocol

MAX_ATTACHMENT_BYTES = 5 * 1024 * 1024  # 5 MB
MAX_PDF_PAGES = 20
MAX_IMAGE_PIXELS = 25_000_000  # decompression-bomb guard
MAX_RENDERED_DIM = 2200
MAX_DECOMPRESSED_BYTES = 20 * 1024 * 1024  # 20 MB ZIP/DOCX decompressed limit
DEFAULT_EXTRACTION_TIMEOUT_SECONDS = 25


class ExtractionError(Exception):
    """Raised when an attachment cannot be safely or validly extracted."""


@dataclass(frozen=True)
class ExtractedPage:
    """Single extracted page or logical document section."""

    page_number: int
    text: str
    extraction_method: str
    ocr_confidence: float | None = None
    bounding_boxes: list[dict[str, Any]] = field(default_factory=list)


@dataclass(frozen=True)
class ExtractionResult:
    """Normalized extraction output across all pages."""

    pages: list[ExtractedPage]
    combined_text: str
    extraction_method: str
    page_count: int


class DocumentExtractor(Protocol):
    """Pluggable extractor interface."""

    def supports(self, mime_type: str, filename: str) -> bool:
        """Return True if this extractor handles the given MIME type or filename."""

    def extract(
        self,
        file_path: Path,
        *,
        mime_type: str,
        filename: str,
        timeout_seconds: int = DEFAULT_EXTRACTION_TIMEOUT_SECONDS,
    ) -> ExtractionResult:
        """Extract text and page-level metadata from a local file."""
