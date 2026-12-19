"""Pluggable local document extraction and OCR package."""

from app.extraction.base import DocumentExtractor, ExtractedPage, ExtractionError, ExtractionResult
from app.extraction.service import (
    create_attachment_extraction_handler,
    extract_attachment_file,
    process_attachment_extraction_job,
)

__all__ = [
    "DocumentExtractor",
    "ExtractedPage",
    "ExtractionError",
    "ExtractionResult",
    "create_attachment_extraction_handler",
    "extract_attachment_file",
    "process_attachment_extraction_job",
]
