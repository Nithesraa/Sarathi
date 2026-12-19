# Module 24 Test Report — Local Document Extraction and OCR

**Status:** `APPROVED (LOCAL)`
**Date:** 2026-12-18
**Branch:** `feature/sarathi-teams-production`

## 1. Installed Dependencies & Licenses
- Python (`D:\sarathi-cache\envs\sarathi-rag`):
  - `pypdf==7.4.1` (BSD-3-Clause)
  - `pypdfium2==5.15.2` (BSD-3-Clause / Apache-2.0)
  - `Pillow==13.0.0` (MIT-CMU)
  - `pytesseract==0.3.13` (Apache-2.0)
  - `python-docx==1.2.0` (MIT), `lxml==6.2.1` (BSD-3-Clause)
- Native OCR Binary:
  - `UB-Mannheim.TesseractOCR` `5.4.0.20240606` (`C:\Program Files\Tesseract-OCR\tesseract.exe`, languages: `eng`, `osd`, Apache-2.0)
- Updated [requirements.txt](file:///d:/Pearl_Thoughts/sarathi-rag-demo/backend/requirements.txt), [requirements.lock.txt](file:///d:/Pearl_Thoughts/sarathi-rag-demo/backend/requirements.lock.txt), and [license-manifest.md](file:///d:/Pearl_Thoughts/sarathi-rag-demo/docs/license-manifest.md).

## 2. Implementation Summary
- **Migration `0008_attachment_extraction` ([0008_attachment_extraction_metadata.py](file:///d:/Pearl_Thoughts/sarathi-rag-demo/backend/migrations/versions/0008_attachment_extraction_metadata.py), [models.py](file:///d:/Pearl_Thoughts/sarathi-rag-demo/backend/app/storage/models.py)):** Added `extraction_method`, `page_count`, `extraction_error`, and `extracted_record_id` to `jira_attachments`.
- **Pluggable Extraction Service ([base.py](file:///d:/Pearl_Thoughts/sarathi-rag-demo/backend/app/extraction/base.py), [ocr.py](file:///d:/Pearl_Thoughts/sarathi-rag-demo/backend/app/extraction/ocr.py), [extractors.py](file:///d:/Pearl_Thoughts/sarathi-rag-demo/backend/app/extraction/extractors.py)):**
  - `TextExtractor`: TXT (`native_text`), Markdown (`markdown_text`), CSV (`csv_text`).
  - `ImageOcrExtractor`: PNG/JPEG OCR with grayscale conversion, autocontrast + 1.3x contrast enhancement, bounded resizing (`MAX_RENDERED_DIM=2200`), confidence and word bounding-box metadata, and `Image.MAX_IMAGE_PIXELS=25_000_000` decompression-bomb guard.
  - `PdfExtractor`: sequential page-by-page extraction (`MAX_PDF_PAGES=20`) — extracts native text via `pypdf` first (`pypdf_text`) and renders/OCRs via `pypdfium2` + Tesseract only on scanned pages lacking native text (`ocr_tesseract`), avoiding duplicate native + OCR text and preserving 1-based page numbers.
  - `DocxExtractor`: extracts paragraphs and `[Table N]` rows with ZIP `MAX_DECOMPRESSED_BYTES=20 MB` bomb guard.
  - Legacy `.doc` (`application/msword`) remains explicitly unsupported.
- **Durable Worker Integration ([service.py](file:///d:/Pearl_Thoughts/sarathi-rag-demo/backend/app/extraction/service.py), [jira_attachments.py](file:///d:/Pearl_Thoughts/sarathi-rag-demo/backend/app/connectors/jira_attachments.py)):**
  - `create_attachment_extraction_handler` integrates with `run_worker_once` for `extract_attachment` jobs.
  - Persists extracted `SourceRecord` / `SourceRevision` with `issue_key`, `comment_id`, `attachment_id`, `filename`, `page_number`, `extraction_method`, `source_url`, `content_hash`, `revision_number`, and `is_synthetic` provenance (`is_synthetic=False` by default for real attachments so Gemini free tier never receives real extracted text).
  - Enforces duplicate prevention (same SHA-256 already completed skips re-extraction), revision/deletion invalidation (tombstones extracted `SourceRecord` and marks `Chunk`s stale/deleted), and bounded retry recovery via `fail_or_retry_job`.

## 3. Executed Commands, OCR Accuracy & Performance
- **Alembic migration:** `alembic upgrade head` (`0007_jira_attachments -> 0008_attachment_extraction`) -> `exit 0`
- **Backend lint:** `ruff check .` -> `All checks passed!`
- **Module 24 tests ([test_document_extraction_and_ocr.py](file:///d:/Pearl_Thoughts/sarathi-rag-demo/backend/tests/test_document_extraction_and_ocr.py)):** `3 passed, 1 warning in 8.89s`
- **Measured OCR & performance on synthetic fixtures (`fixtures/jira/demo-payment/attachments/`):**
  - `checkout-timeout-error.png`: CER = `0.0000`, WER = `0.0000`, mean OCR confidence = `92.5`
  - `staging-webhook-log.jpg`: CER = `0.0345`, WER = `0.2857`, mean OCR confidence = `84.0`
  - `merchant-requirements.pdf`: `hybrid_pdf`, `2` pages (`Page 1`: `pypdf_text`, `Page 2`: `ocr_tesseract`)
  - Combined 4-fixture extraction latency (`PNG + JPG + 2-page PDF + DOCX`): `993.2 ms`; peak Python traced heap: `3.02 MB`
- **Full backend regression suite:** `pytest -q --tb=short` -> **`70 passed, 1 warning in 94.14s`** (upstream Starlette `BlockingPortal` DeprecationWarning).
