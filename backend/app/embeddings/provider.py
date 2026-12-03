"""CPU-only ONNX Runtime embedding provider for BAAI/bge-small-en-v1.5 (384d)."""

from __future__ import annotations

import os
import time
from pathlib import Path
from typing import Protocol

import numpy as np
import onnxruntime as ort
from huggingface_hub import hf_hub_download
from tokenizers import Tokenizer

PINNED_BGE_SMALL_REPO = "BAAI/bge-small-en-v1.5"
PINNED_BGE_SMALL_REVISION = "5c38ec7c405ec4b44b94cc5a9bb96e735b38267a"
BGE_SMALL_DIMENSION = 384
BGE_SMALL_MAX_SEQ_LEN = 512
BGE_QUERY_INSTRUCTION = "Represent this sentence for searching relevant passages: "
DEFAULT_HF_CACHE = Path("D:/sarathi-cache/huggingface")


class EmbeddingProvider(Protocol):
    """Protocol for dense embedding inference."""

    model_id: str
    model_revision: str
    dimension: int
    max_seq_length: int

    def embed_document(self, text: str) -> list[float]:
        """Generate a normalized dense embedding for one document chunk."""

    def embed_query(self, query: str) -> list[float]:
        """Generate a normalized dense embedding for a search query."""


class BgeSmallOnnxProvider:
    """Real CPU-only ONNX Runtime provider for BAAI/bge-small-en-v1.5 (batch=1)."""

    def __init__(
        self,
        *,
        model_id: str = PINNED_BGE_SMALL_REPO,
        model_revision: str = PINNED_BGE_SMALL_REVISION,
        dimension: int = BGE_SMALL_DIMENSION,
        max_seq_length: int = BGE_SMALL_MAX_SEQ_LEN,
        cache_dir: Path | None = None,
    ) -> None:
        if dimension != BGE_SMALL_DIMENSION:
            raise ValueError(
                f"Configured dimension {dimension} does not match "
                f"{model_id} ({BGE_SMALL_DIMENSION})"
            )
        self.model_id = model_id
        self.model_revision = model_revision
        self.dimension = dimension
        self.max_seq_length = max_seq_length

        resolved_cache = cache_dir or Path(os.environ.get("HF_HOME", str(DEFAULT_HF_CACHE)))
        resolved_cache.mkdir(parents=True, exist_ok=True)

        t0 = time.perf_counter()
        tok_path = hf_hub_download(
            repo_id=self.model_id,
            filename="tokenizer.json",
            revision=self.model_revision,
            cache_dir=str(resolved_cache),
        )
        onnx_path = hf_hub_download(
            repo_id=self.model_id,
            filename="onnx/model.onnx",
            revision=self.model_revision,
            cache_dir=str(resolved_cache),
        )
        self.tokenizer = Tokenizer.from_file(tok_path)
        self.tokenizer.no_truncation()

        sess_opts = ort.SessionOptions()
        sess_opts.intra_op_num_threads = 2
        sess_opts.inter_op_num_threads = 1
        self.session = ort.InferenceSession(
            onnx_path,
            sess_options=sess_opts,
            providers=["CPUExecutionProvider"],
        )
        self.input_names = {inp.name for inp in self.session.get_inputs()}
        self.load_time_ms = round((time.perf_counter() - t0) * 1000, 2)

    def _encode_single(self, text: str) -> list[float]:
        if not text or not text.strip():
            raise ValueError("Cannot embed empty text")

        encoded = self.tokenizer.encode(text, add_special_tokens=True)
        if len(encoded.ids) > self.max_seq_length:
            raise ValueError(
                f"Input length ({len(encoded.ids)} tokens) exceeds max_seq_length "
                f"({self.max_seq_length}); refusing silent truncation"
            )

        input_ids = np.array([encoded.ids], dtype=np.int64)
        attention_mask = np.array([encoded.attention_mask], dtype=np.int64)
        feeds: dict[str, np.ndarray] = {
            "input_ids": input_ids,
            "attention_mask": attention_mask,
        }
        if "token_type_ids" in self.input_names:
            feeds["token_type_ids"] = np.array([encoded.type_ids], dtype=np.int64)

        outputs = self.session.run(None, feeds)
        # CLS pooling on last_hidden_state[:, 0, :]
        cls_vec = np.asarray(outputs[0][0, 0, :], dtype=np.float32)
        if cls_vec.shape != (self.dimension,):
            raise ValueError(f"Expected shape ({self.dimension},), got {cls_vec.shape}")
        if not np.all(np.isfinite(cls_vec)):
            raise ValueError("Embedding contains non-finite values")

        norm = float(np.linalg.norm(cls_vec))
        if norm <= 1e-12:
            raise ValueError("Embedding norm is zero")
        normalized = cls_vec / norm
        return [float(x) for x in normalized]

    def embed_document(self, text: str) -> list[float]:
        """Embed a document chunk (no query instruction prefix)."""
        return self._encode_single(text)

    def embed_query(self, query: str) -> list[float]:
        """Embed a search query using BGE-small's documented retrieval instruction."""
        return self._encode_single(f"{BGE_QUERY_INSTRUCTION}{query.strip()}")
