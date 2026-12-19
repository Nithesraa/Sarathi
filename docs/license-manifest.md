# Sarathi RAG Demo — Dependency & Model License Manifest

| Component | Package / Model | License |
|---|---|---|
| Database | PostgreSQL 16.15 + pgvector 0.8.6 | PostgreSQL License |
| Dense Embeddings | `BAAI/bge-small-en-v1.5` (ONNX) | MIT |
| Cross-Encoder Reranker | `cross-encoder/ms-marco-MiniLM-L-6-v2` (ONNX) | Apache-2.0 |
| Inference Runtime | `onnxruntime` | MIT |
| Backend Framework | `fastapi`, `uvicorn`, `pydantic`, `sqlalchemy`, `alembic`, `psycopg` | MIT / BSD |
| Parsing | `markdown-it-py`, `beautifulsoup4` | MIT |
| Gemini SDK | `google-genai` (`3.7.0`) | Apache-2.0 |
| Document Extraction | `pypdf` (`7.4.1`), `pypdfium2` (`5.15.2`), `python-docx` (`1.2.0`), `lxml` (`6.2.1`) | BSD-3-Clause / Apache-2.0 / MIT |
| Image & OCR | `Pillow` (`13.0.0`), `pytesseract` (`0.3.13`), `Tesseract-OCR` (`5.4.0.20240606`) | MIT-CMU / Apache-2.0 |
| Frontend | `react`, `vite`, `tailwindcss`, `lucide-react` | MIT / ISC |
| Testing | `pytest`, `ruff`, `vitest`, `@playwright/test` | MIT / Apache-2.0 |
