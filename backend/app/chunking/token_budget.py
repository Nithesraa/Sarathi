"""Tokenizer-backed token counting and Profile C Ultra Lite budget enforcement."""

from __future__ import annotations

import os
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Protocol

from huggingface_hub import hf_hub_download
from tokenizers import Tokenizer

DEFAULT_HF_CACHE = Path("D:/sarathi-cache/huggingface")


class QueryBudgetExceededError(ValueError):
    """Raised when a user query exceeds the reserved reranker query token budget."""


class TextTokenizer(Protocol):
    """Minimal tokenizer protocol for token counting and pair validation."""

    def count_tokens(self, text: str, *, add_special_tokens: bool = True) -> int:
        """Return token count for a single text."""

    def count_pair_tokens(self, text_a: str, text_b: str) -> int:
        """Return token count for a (query, chunk) pair including special tokens."""


class HFJsonTokenizer:
    """Fast Rust-backed Hugging Face `tokenizers.Tokenizer` loaded from tokenizer.json."""

    def __init__(self, repo_id: str, cache_dir: Path | None = None):
        self.repo_id = repo_id
        resolved_cache = cache_dir or Path(os.environ.get("HF_HOME", str(DEFAULT_HF_CACHE)))
        resolved_cache.mkdir(parents=True, exist_ok=True)
        tok_path = hf_hub_download(
            repo_id=repo_id,
            filename="tokenizer.json",
            cache_dir=str(resolved_cache),
        )
        self._tokenizer = Tokenizer.from_file(tok_path)

    def count_tokens(self, text: str, *, add_special_tokens: bool = True) -> int:
        """Count tokens using the actual model tokenizer."""
        if not text:
            return 2 if add_special_tokens else 0
        return len(self._tokenizer.encode(text, add_special_tokens=add_special_tokens).ids)

    def count_pair_tokens(self, text_a: str, text_b: str) -> int:
        """Count tokens for a (query, chunk) pair with special tokens."""
        return len(self._tokenizer.encode(text_a, text_b, add_special_tokens=True).ids)


@dataclass(frozen=True)
class ChunkTokenBudget:
    """Derived token limits for Profile C Ultra Lite (never silently truncate)."""

    embedding_max_length: int = 512
    reranker_max_length: int = 512
    query_budget: int = 64
    special_tokens_reserve: int = 4
    configured_max_tokens: int = 440
    overlap_tokens: int = 40

    @property
    def effective_max_tokens(self) -> int:
        """Safe max tokens for full embedding_text (prefix + excerpt) without truncation."""
        reranker_ceiling = (
            self.reranker_max_length - self.query_budget - self.special_tokens_reserve
        )
        embed_ceiling = self.embedding_max_length - self.special_tokens_reserve
        return min(self.configured_max_tokens, reranker_ceiling, embed_ceiling)


class DualTokenizerBudgeter:
    """Validates chunk & query token counts against both embedding and reranker tokenizers."""

    def __init__(
        self,
        embedding_tokenizer: TextTokenizer,
        reranker_tokenizer: TextTokenizer,
        budget: ChunkTokenBudget | None = None,
    ):
        self.embedding_tokenizer = embedding_tokenizer
        self.reranker_tokenizer = reranker_tokenizer
        self.budget = budget or ChunkTokenBudget()

    def count_for_chunk(self, full_text: str) -> int:
        """Return the conservative max token count across embedding and reranker tokenizers."""
        emb_tokens = self.embedding_tokenizer.count_tokens(full_text, add_special_tokens=True)
        rerank_content_tokens = self.reranker_tokenizer.count_tokens(
            full_text, add_special_tokens=False
        )
        # Account for reranker pair overhead (query_budget + special tokens)
        rerank_equivalent = rerank_content_tokens + self.budget.special_tokens_reserve
        return max(emb_tokens, rerank_equivalent)

    def fits_limits(self, full_text: str) -> bool:
        """Verify full_text fits both embedding_max_length and reranker pair budget."""
        emb_tokens = self.embedding_tokenizer.count_tokens(full_text, add_special_tokens=True)
        rerank_content = self.reranker_tokenizer.count_tokens(full_text, add_special_tokens=False)
        rerank_with_query = (
            rerank_content + self.budget.query_budget + self.budget.special_tokens_reserve
        )
        return (
            emb_tokens <= self.budget.embedding_max_length
            and rerank_with_query <= self.budget.reranker_max_length
            and (
                self.count_for_chunk(full_text)
                <= self.budget.effective_max_tokens + self.budget.special_tokens_reserve
            )
        )

    def validate_query_budget(self, query: str) -> int:
        """Enforce reserved query budget; never silently truncate oversized queries."""
        q_tokens = self.reranker_tokenizer.count_tokens(query, add_special_tokens=False)
        if q_tokens > self.budget.query_budget:
            raise QueryBudgetExceededError(
                f"Query uses {q_tokens} tokens, exceeding reserved reranker query budget "
                f"({self.budget.query_budget}). Split or shorten the query instead of truncating."
            )
        return q_tokens

    def validate_rerank_pair(self, query: str, chunk_text: str) -> int:
        """Assert that an actual (query, chunk_text) pair fits RERANKER_MAX_LENGTH."""
        self.validate_query_budget(query)
        pair_tokens = self.reranker_tokenizer.count_pair_tokens(query, chunk_text)
        if pair_tokens > self.budget.reranker_max_length:
            raise ValueError(
                f"Reranker pair ({pair_tokens} tokens) exceeds limit "
                f"({self.budget.reranker_max_length})"
            )
        return pair_tokens


@lru_cache
def get_profile_c_budgeter(
    dense_model: str = "BAAI/bge-small-en-v1.5",
    reranker_model: str = "cross-encoder/ms-marco-MiniLM-L-6-v2",
    configured_max_tokens: int = 440,
) -> DualTokenizerBudgeter:
    """Load real Hugging Face tokenizers (JSON only, no model weights) from D-drive cache."""
    emb_tok = HFJsonTokenizer(dense_model)
    rerank_tok = HFJsonTokenizer(reranker_model)
    budget = ChunkTokenBudget(configured_max_tokens=configured_max_tokens)
    return DualTokenizerBudgeter(emb_tok, rerank_tok, budget)
