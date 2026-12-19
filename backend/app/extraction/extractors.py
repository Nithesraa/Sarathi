"""Pluggable extractors for TXT, Markdown, CSV, PNG/JPEG, PDF, and DOCX."""

from __future__ import annotations

import csv
import io
import zipfile
from pathlib import Path

import docx
import pypdf
import pypdfium2 as pdfium
from PIL import Image, UnidentifiedImageError

from app.extraction.base import (
    DEFAULT_EXTRACTION_TIMEOUT_SECONDS,
    MAX_ATTACHMENT_BYTES,
    MAX_DECOMPRESSED_BYTES,
    MAX_PDF_PAGES,
    ExtractedPage,
    ExtractionError,
    ExtractionResult,
)
from app.extraction.ocr import run_ocr_on_pil_image

MIN_NATIVE_PDF_CHARS = 25


def _check_file_size(file_path: Path, max_bytes: int = MAX_ATTACHMENT_BYTES) -> int:
    if not file_path.is_file():
        raise ExtractionError(f"Attachment file does not exist: {file_path}")
    size = file_path.stat().st_size
    if size <= 0:
        raise ExtractionError("Attachment file is empty")
    if size > max_bytes:
        raise ExtractionError(f"Attachment file ({size} bytes) exceeds {max_bytes} byte limit")
    return size


class TextExtractor:
    """Extract UTF-8 plain text, Markdown, and CSV attachments."""

    _MIMES = frozenset({"text/plain", "text/markdown", "text/csv"})
    _EXTS = frozenset({".txt", ".md", ".markdown", ".csv"})

    def supports(self, mime_type: str, filename: str) -> bool:
        norm = mime_type.split(";")[0].strip().lower()
        return norm in self._MIMES or Path(filename).suffix.lower() in self._EXTS

    def extract(
        self,
        file_path: Path,
        *,
        mime_type: str,
        filename: str,
        timeout_seconds: int = DEFAULT_EXTRACTION_TIMEOUT_SECONDS,
    ) -> ExtractionResult:
        _check_file_size(file_path)
        try:
            raw_text = file_path.read_text(encoding="utf-8")
        except UnicodeDecodeError as exc:
            raise ExtractionError(f"File '{filename}' is not valid UTF-8 text") from exc

        norm = mime_type.split(";")[0].strip().lower()
        suffix = Path(filename).suffix.lower()
        if norm == "text/csv" or suffix == ".csv":
            reader = csv.reader(io.StringIO(raw_text))
            rows = [" | ".join(cell.strip() for cell in row) for row in reader if any(row)]
            text = "\n".join(rows).strip()
            method = "csv_text"
        elif norm == "text/markdown" or suffix in {".md", ".markdown"}:
            text = raw_text.strip()
            method = "markdown_text"
        else:
            text = raw_text.strip()
            method = "native_text"

        if not text:
            raise ExtractionError(f"File '{filename}' contains no extractable text")
        page = ExtractedPage(page_number=1, text=text, extraction_method=method)
        return ExtractionResult(
            pages=[page],
            combined_text=f"[Page 1 | {method}]\n{text}",
            extraction_method=method,
            page_count=1,
        )


class ImageOcrExtractor:
    """Extract text from PNG and JPEG screenshots via preprocessed Tesseract OCR."""

    _MIMES = frozenset({"image/png", "image/jpeg", "image/jpg"})
    _EXTS = frozenset({".png", ".jpg", ".jpeg"})

    def supports(self, mime_type: str, filename: str) -> bool:
        norm = mime_type.split(";")[0].strip().lower()
        return norm in self._MIMES or Path(filename).suffix.lower() in self._EXTS

    def extract(
        self,
        file_path: Path,
        *,
        mime_type: str,
        filename: str,
        timeout_seconds: int = DEFAULT_EXTRACTION_TIMEOUT_SECONDS,
    ) -> ExtractionResult:
        _check_file_size(file_path)
        try:
            with Image.open(file_path) as img:
                img.verify()
        except Image.DecompressionBombError as exc:
            raise ExtractionError(f"Decompression bomb rejected for '{filename}': {exc}") from exc
        except (UnidentifiedImageError, OSError) as exc:
            raise ExtractionError(f"Corrupt or invalid image '{filename}': {exc}") from exc

        try:
            with Image.open(file_path) as img:
                text, mean_conf, boxes = run_ocr_on_pil_image(
                    img, timeout_seconds=timeout_seconds
                )
        except Image.DecompressionBombError as exc:
            raise ExtractionError(f"Decompression bomb rejected for '{filename}': {exc}") from exc
        except ExtractionError:
            raise
        except Exception as exc:
            raise ExtractionError(f"Image OCR failed for '{filename}': {exc}") from exc

        page = ExtractedPage(
            page_number=1,
            text=text,
            extraction_method="ocr_tesseract",
            ocr_confidence=mean_conf,
            bounding_boxes=boxes,
        )
        return ExtractionResult(
            pages=[page],
            combined_text=f"[Page 1 | ocr_tesseract | conf={mean_conf}]\n{text}",
            extraction_method="ocr_tesseract",
            page_count=1,
        )


class PdfExtractor:
    """Sequential hybrid PDF extractor: native text first, OCR only for scanned pages."""

    def supports(self, mime_type: str, filename: str) -> bool:
        norm = mime_type.split(";")[0].strip().lower()
        return norm == "application/pdf" or Path(filename).suffix.lower() == ".pdf"

    def extract(
        self,
        file_path: Path,
        *,
        mime_type: str,
        filename: str,
        timeout_seconds: int = DEFAULT_EXTRACTION_TIMEOUT_SECONDS,
    ) -> ExtractionResult:
        _check_file_size(file_path)
        try:
            reader = pypdf.PdfReader(str(file_path))
        except Exception as exc:
            raise ExtractionError(f"Corrupt or unreadable PDF '{filename}': {exc}") from exc

        if reader.is_encrypted:
            raise ExtractionError(f"Encrypted PDF '{filename}' cannot be extracted")

        total_pages = len(reader.pages)
        if total_pages <= 0:
            raise ExtractionError(f"PDF '{filename}' has 0 pages")
        if total_pages > MAX_PDF_PAGES:
            raise ExtractionError(
                f"PDF '{filename}' ({total_pages} pages) exceeds {MAX_PDF_PAGES} page limit"
            )

        pages_out: list[ExtractedPage] = []
        methods_used: set[str] = set()
        pdf_doc: pdfium.PdfDocument | None = None

        try:
            for idx in range(total_pages):
                page_num = idx + 1
                native_text = (reader.pages[idx].extract_text() or "").strip()
                if len(native_text) >= MIN_NATIVE_PDF_CHARS:
                    pages_out.append(
                        ExtractedPage(
                            page_number=page_num,
                            text=native_text,
                            extraction_method="pypdf_text",
                        )
                    )
                    methods_used.add("pypdf_text")
                    continue

                # Page requires OCR: render ONLY this single page sequentially
                if pdf_doc is None:
                    pdf_doc = pdfium.PdfDocument(str(file_path))
                pdf_page = pdf_doc[idx]
                bitmap = None
                pil_img = None
                try:
                    bitmap = pdf_page.render(scale=2.0)
                    pil_img = bitmap.to_pil()
                    ocr_text, mean_conf, boxes = run_ocr_on_pil_image(
                        pil_img, timeout_seconds=timeout_seconds
                    )
                    pages_out.append(
                        ExtractedPage(
                            page_number=page_num,
                            text=ocr_text,
                            extraction_method="ocr_tesseract",
                            ocr_confidence=mean_conf,
                            bounding_boxes=boxes,
                        )
                    )
                    methods_used.add("ocr_tesseract")
                finally:
                    if pil_img is not None:
                        pil_img.close()
                    if bitmap is not None:
                        bitmap.close()
                    pdf_page.close()
        finally:
            if pdf_doc is not None:
                pdf_doc.close()

        combined_parts = [
            f"[Page {p.page_number} | {p.extraction_method}]\n{p.text}" for p in pages_out
        ]
        overall_method = (
            "hybrid_pdf"
            if len(methods_used) > 1
            else (next(iter(methods_used)) if methods_used else "pypdf_text")
        )
        return ExtractionResult(
            pages=pages_out,
            combined_text="\n\n".join(combined_parts),
            extraction_method=overall_method,
            page_count=len(pages_out),
        )


class DocxExtractor:
    """Extract paragraphs and tables from DOCX with ZIP decompression-bomb protection."""

    _MIME = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"

    def supports(self, mime_type: str, filename: str) -> bool:
        norm = mime_type.split(";")[0].strip().lower()
        return norm == self._MIME or Path(filename).suffix.lower() == ".docx"

    def extract(
        self,
        file_path: Path,
        *,
        mime_type: str,
        filename: str,
        timeout_seconds: int = DEFAULT_EXTRACTION_TIMEOUT_SECONDS,
    ) -> ExtractionResult:
        _check_file_size(file_path)
        try:
            with zipfile.ZipFile(file_path, "r") as zf:
                total_uncompressed = sum(info.file_size for info in zf.infolist())
                if total_uncompressed > MAX_DECOMPRESSED_BYTES:
                    raise ExtractionError(
                        f"DOCX '{filename}' decompressed size ({total_uncompressed} bytes) "
                        f"exceeds {MAX_DECOMPRESSED_BYTES} byte limit"
                    )
        except zipfile.BadZipFile as exc:
            raise ExtractionError(f"Corrupt DOCX archive '{filename}': {exc}") from exc

        try:
            document = docx.Document(str(file_path))
        except Exception as exc:
            raise ExtractionError(f"Failed to parse DOCX '{filename}': {exc}") from exc

        parts: list[str] = []
        for para in document.paragraphs:
            txt = para.text.strip()
            if txt:
                parts.append(txt)

        for t_idx, table in enumerate(document.tables, start=1):
            table_rows: list[str] = [f"[Table {t_idx}]"]
            for row in table.rows:
                cells = [cell.text.strip().replace("\n", " ") for cell in row.cells]
                if any(cells):
                    table_rows.append(" | ".join(cells))
            if len(table_rows) > 1:
                parts.append("\n".join(table_rows))

        combined = "\n\n".join(parts).strip()
        if not combined:
            raise ExtractionError(f"DOCX '{filename}' contains no extractable text or tables")

        page = ExtractedPage(page_number=1, text=combined, extraction_method="docx_text")
        return ExtractionResult(
            pages=[page],
            combined_text=f"[Page 1 | docx_text]\n{combined}",
            extraction_method="docx_text",
            page_count=1,
        )
