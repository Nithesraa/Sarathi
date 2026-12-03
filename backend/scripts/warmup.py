"""Model warm-up and readiness verification script for Sarathi RAG Demo."""

from __future__ import annotations

import argparse
import ctypes
import ctypes.wintypes
import sys
import time
from pathlib import Path

from sqlalchemy.orm import sessionmaker

BACKEND_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND_DIR))

from app.config import get_settings  # noqa: E402
from app.db import build_engine, check_database_health  # noqa: E402
from app.embeddings.provider import BgeSmallOnnxProvider  # noqa: E402
from app.llm_health import check_llm_health  # noqa: E402
from app.retrieval.pipeline import run_authorized_retrieval  # noqa: E402
from app.retrieval.reranker import MiniLmOnnxReranker  # noqa: E402
from app.storage.rls import set_rls_context  # noqa: E402


def _available_ram_mb() -> float:
    class MEMORYSTATUSEX(ctypes.Structure):
        _fields_ = [
            ("dwLength", ctypes.wintypes.DWORD),
            ("dwMemoryLoad", ctypes.wintypes.DWORD),
            ("ullTotalPhys", ctypes.c_ulonglong),
            ("ullAvailPhys", ctypes.c_ulonglong),
            ("ullTotalPageFile", ctypes.c_ulonglong),
            ("ullAvailPageFile", ctypes.c_ulonglong),
            ("ullTotalVirtual", ctypes.c_ulonglong),
            ("ullAvailVirtual", ctypes.c_ulonglong),
            ("ullAvailExtendedVirtual", ctypes.c_ulonglong),
        ]

    ms = MEMORYSTATUSEX()
    ms.dwLength = ctypes.sizeof(ms)
    ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(ms))
    return round(ms.ullAvailPhys / (1024**2), 2)


def main() -> int:
    parser = argparse.ArgumentParser(description="Warm up local ONNX models and verify readiness.")
    parser.add_argument(
        "--live-gemini",
        action="store_true",
        help="Optionally execute 1 synthetic Gemini generation probe (uses free-tier quota).",
    )
    args = parser.parse_args()

    t_start = time.perf_counter()
    cfg = get_settings()

    print(f"[1/5] Checking PostgreSQL + pgvector (avail RAM: {_available_ram_mb()} MB)...")
    engine = build_engine(cfg.database_url)
    db_health = check_database_health(engine)
    if not (db_health.connected and db_health.pgvector_installed and db_health.role_is_safe):
        print(f"ERROR: Database readiness failed: {db_health}")
        return 1
    print(
        f"  OK: PostgreSQL connected, pgvector={db_health.pgvector_version}, "
        f"role={db_health.runtime_role}"
    )

    print(f"[2/5] Loading ONNX embedding model ({cfg.dense_model})...")
    t0 = time.perf_counter()
    emb = BgeSmallOnnxProvider(model_id=cfg.dense_model)
    vec = emb.embed_query("PAY-104 sandbox credentials")
    print(
        f"  OK: Loaded & embedded query ({len(vec)}d) in "
        f"{round((time.perf_counter() - t0) * 1000, 1)} ms "
        f"(avail RAM: {_available_ram_mb()} MB)"
    )

    print(f"[3/5] Loading ONNX reranker ({cfg.reranker_model})...")
    t0 = time.perf_counter()
    rerank = MiniLmOnnxReranker(
        model_id=cfg.reranker_model,
        max_length=cfg.reranker_max_length,
    )
    _ = rerank.score_pair("PAY-104 blocker", "Sandbox credentials are missing.")
    print(
        f"  OK: Loaded & scored in {round((time.perf_counter() - t0) * 1000, 1)} ms "
        f"(avail RAM: {_available_ram_mb()} MB)"
    )

    print("[4/5] Running synthetic retrieval smoke check (demo-payment)...")
    sf = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)
    with sf() as session:
        with session.begin():
            set_rls_context(session, "demo-payment", ("payment-reader",))
            res = run_authorized_retrieval(
                session,
                embedding_provider=emb,
                reranker=rerank,
                workspace_id="demo-payment",
                scope_keys=("payment-reader",),
                question="Why is PAY-104 release blocked?",
            )
    print(
        f"  OK: route={res.route}, selected={len(res.selected_evidence)} chunks, "
        f"timings={res.diagnostics.timings_ms}"
    )

    print("[5/5] Verifying LLM configuration (without exposing API key)...")
    llm_health = check_llm_health(cfg)
    print(
        f"  OK: provider={llm_health.provider}, model={llm_health.model}, "
        f"status={llm_health.status}, synthetic_only_guard={llm_health.synthetic_only_guard}"
    )

    if args.live_gemini:
        from app.generation.providers import GeminiFreeTierProvider

        key = cfg.gemini_api_key.get_secret_value().strip() if cfg.gemini_api_key else ""
        if not key:
            print("ERROR: GEMINI_API_KEY missing for --live-gemini probe")
            return 1
        prov = GeminiFreeTierProvider(api_key=key, model_name=cfg.llm_model)
        out = prov.generate_structured(
            user_prompt=(
                'Return JSON: {"status":"insufficient_evidence","claims":[],'
                '"limitations":["Warmup probe"],"proposed_actions":[]}'
            )
        )
        print(f"  OK: Live Gemini probe succeeded in {out.latency_ms} ms")

    total_ms = round((time.perf_counter() - t_start) * 1000, 1)
    print(f"Warmup complete in {total_ms} ms. Available RAM: {_available_ram_mb()} MB.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
