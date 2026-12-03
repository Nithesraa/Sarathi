"""CPU-only ONNX Runtime cross-encoder reranker (cross-encoder/ms-marco-MiniLM-L-6-v2)."""

from __future__ import annotations

import gc
import os
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

import numpy as np
import onnxruntime as ort
from huggingface_hub import hf_hub_download
from tokenizers import Tokenizer

from app.chunking.token_budget import QueryBudgetExceededError

PINNED_RERANKER_REPO = "cross-encoder/ms-marco-MiniLM-L-6-v2"
PINNED_RERANKER_REVISION = "233902d25c440f23af6f7d6e94d2946bac0bee0a"
RERANKER_MAX_SEQ_LEN = 512
RERANKER_QUERY_BUDGET = 64
DEFAULT_HF_CACHE = Path("D:/sarathi-cache/huggingface")


class RerankerTimeoutError(TimeoutError):
    """Raised when cross-encoder reranking exceeds the configured timeout."""


class RerankerProvider(Protocol):
    """Protocol for query-chunk relevance scoring."""

    model_id: str
    model_revision: str
    max_length: int

    def score_pair(self, query: str, chunk_text: str) -> float:
        """Return raw relevance logit for a (query, chunk_text) pair."""

    def rerank(
        self,
        query: str,
        candidates: list[str],
        *,
        timeout_seconds: float = 30.0,
    ) -> list[float]:
        """Score a bounded list of candidate texts sequentially."""


@dataclass(frozen=True)
class RerankPairCheck:
    """Validated token counts for a rerank pair."""

    query_tokens: int
    pair_tokens: int


class MiniLmOnnxReranker:
    """Real ONNX Runtime CPU cross-encoder reranker (batch_size=1)."""

    def __init__(
        self,
        *,
        model_id: str = PINNED_RERANKER_REPO,
        model_revision: str = PINNED_RERANKER_REVISION,
        max_length: int = RERANKER_MAX_SEQ_LEN,
        query_budget: int = RERANKER_QUERY_BUDGET,
        cache_dir: Path | None = None,
    ) -> None:
        self.model_id = model_id
        self.model_revision = model_revision
        self.max_length = max_length
        self.query_budget = query_budget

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
        self.session: ort.InferenceSession | None = ort.InferenceSession(
            onnx_path,
            sess_options=sess_opts,
            providers=["CPUExecutionProvider"],
        )
        self.input_names = {inp.name for inp in self.session.get_inputs()}
        self.load_time_ms = round((time.perf_counter() - t0) * 1000, 2)

    def validate_pair(self, query: str, chunk_text: str) -> RerankPairCheck:
        """Verify query <= query_budget and (query, chunk_text) <= max_length."""
        q_enc = self.tokenizer.encode(query, add_special_tokens=False)
        if len(q_enc.ids) > self.query_budget:
            raise QueryBudgetExceededError(
                f"Query uses {len(q_enc.ids)} tokens, exceeding reserved query budget "
                f"({self.query_budget}); refusing silent truncation"
            )
        pair_enc = self.tokenizer.encode(query, chunk_text, add_special_tokens=True)
        if len(pair_enc.ids) > self.max_length:
            raise ValueError(
                f"Rerank pair ({len(pair_enc.ids)} tokens) exceeds max_length "
                f"({self.max_length}); refusing silent truncation"
            )
        return RerankPairCheck(query_tokens=len(q_enc.ids), pair_tokens=len(pair_enc.ids))

    def score_pair(self, query: str, chunk_text: str) -> float:
        """Compute raw cross-encoder logit for a single (query, chunk_text) pair."""
        if self.session is None:
            raise RuntimeError("Reranker ONNX session has been unloaded")

        self.validate_pair(query, chunk_text)
        encoded = self.tokenizer.encode(query, chunk_text, add_special_tokens=True)
        feeds: dict[str, np.ndarray] = {
            "input_ids": np.array([encoded.ids], dtype=np.int64),
            "attention_mask": np.array([encoded.attention_mask], dtype=np.int64),
        }
        if "token_type_ids" in self.input_names:
            feeds["token_type_ids"] = np.array([encoded.type_ids], dtype=np.int64)

        outputs = self.session.run(None, feeds)
        logits = np.asarray(outputs[0], dtype=np.float32).reshape(-1)
        score = float(logits[0])
        if not np.isfinite(score):
            raise ValueError("Reranker produced non-finite logit")
        return score

    def rerank(
        self,
        query: str,
        candidates: list[str],
        *,
        timeout_seconds: float = 30.0,
    ) -> list[float]:
        """Sequentially score candidate texts with batch_size=1 and explicit timeout check."""
        t0 = time.perf_counter()
        scores: list[float] = []
        for text in candidates:
            if (time.perf_counter() - t0) > timeout_seconds:
                raise RerankerTimeoutError(
                    f"Reranker exceeded timeout ({timeout_seconds}s) after {len(scores)} items"
                )
            scores.append(self.score_pair(query, text))
        return scores

    def unload(self) -> None:
        """Release ONNX session memory explicitly on 8 GB RAM hardware."""
        self.session = None
        gc.collect()
