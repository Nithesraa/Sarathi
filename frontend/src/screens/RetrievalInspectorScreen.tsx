import { useState } from "react";
import {
  CheckCircle2,
  ExternalLink,
  SearchCode,
} from "lucide-react";
import type { DiagnosticCandidate, QueryResponseOut } from "../api/client";
import { SourceBadge } from "../components/SourceBadge";

interface RetrievalInspectorScreenProps {
  question: string | null;
  lastResult: QueryResponseOut | null;
  onOpenEvidence: (recordId: string) => void;
  onGoToAsk: () => void;
}

interface UnifiedRow {
  chunk_id: string;
  record_id: string;
  source_type: string;
  dense_rank: number | null;
  dense_score: number | null;
  lexical_rank: number | null;
  lexical_score: number | null;
  rrf_rank: number | null;
  rrf_score: number | null;
  reranked_rank: number | null;
  rerank_score: number | null;
  selected: boolean;
  raw_text?: string;
  parent_text?: string | null;
}

export function RetrievalInspectorScreen({
  question,
  lastResult,
  onOpenEvidence,
  onGoToAsk,
}: RetrievalInspectorScreenProps) {
  const [expandedChunkId, setExpandedChunkId] = useState<string | null>(null);
  const diag = lastResult?.diagnostics;

  if (!lastResult || !diag) {
    return (
      <div className="space-y-4">
        <h1 className="text-2xl font-semibold tracking-tight text-stone-900">
          Retrieval Inspector
        </h1>
        <div className="rounded-lg border border-stone-200 bg-white p-6 space-y-3">
          <div className="flex items-center gap-2 text-sm font-semibold text-stone-900">
            <SearchCode className="h-4 w-4 text-emerald-800" />
            No retrieval trace loaded yet
          </div>
          <p className="text-xs text-stone-600">
            Run a question in Ask Sarathi to inspect live dense vector candidates,
            PostgreSQL full-text search (ts_rank_cd) candidates, Reciprocal Rank Fusion,
            and cross-encoder reranking.
          </p>
          <button
            type="button"
            onClick={onGoToAsk}
            className="rounded-md bg-[#122b23] px-3.5 py-1.5 text-xs font-semibold text-white hover:bg-emerald-900"
          >
            Go to Ask Sarathi
          </button>
        </div>
      </div>
    );
  }

  const rowMap = new Map<string, UnifiedRow>();
  const ensureRow = (c: DiagnosticCandidate): UnifiedRow => {
    const existing = rowMap.get(c.chunk_id);
    if (existing) return existing;
    const created: UnifiedRow = {
      chunk_id: c.chunk_id,
      record_id: c.record_id,
      source_type: c.source_type,
      dense_rank: null,
      dense_score: null,
      lexical_rank: null,
      lexical_score: null,
      rrf_rank: null,
      rrf_score: null,
      reranked_rank: null,
      rerank_score: null,
      selected: false,
      raw_text: c.raw_text,
      parent_text: c.parent_text,
    };
    rowMap.set(c.chunk_id, created);
    return created;
  };

  (diag.dense_candidates ?? []).forEach((c, idx) => {
    const r = ensureRow(c);
    r.dense_rank = c.dense_rank ?? idx + 1;
    r.dense_score = c.dense_score ?? null;
  });

  (diag.lexical_candidates ?? []).forEach((c, idx) => {
    const r = ensureRow(c);
    r.lexical_rank = c.lexical_rank ?? idx + 1;
    r.lexical_score = c.lexical_score ?? null;
  });

  (diag.rrf_candidates ?? []).forEach((c, idx) => {
    const r = ensureRow(c);
    r.rrf_rank = c.rrf_rank ?? idx + 1;
    r.rrf_score = c.rrf_score ?? null;
  });

  (diag.reranked_candidates ?? []).forEach((c, idx) => {
    const r = ensureRow(c);
    r.reranked_rank = c.final_rank ?? idx + 1;
    r.rerank_score = c.rerank_score ?? null;
  });

  (diag.selected_evidence ?? []).forEach((c) => {
    const r = ensureRow(c);
    r.selected = true;
    r.raw_text = c.raw_text ?? r.raw_text;
    r.parent_text = c.parent_text ?? r.parent_text;
    if (c.final_rank !== undefined) r.reranked_rank = c.final_rank;
    if (c.rerank_score !== undefined) r.rerank_score = c.rerank_score;
  });

  const rows = Array.from(rowMap.values()).sort((a, b) => {
    if (a.selected !== b.selected) return a.selected ? -1 : 1;
    const ra = a.reranked_rank ?? a.rrf_rank ?? 999;
    const rb = b.reranked_rank ?? b.rrf_rank ?? 999;
    return ra - rb;
  });

  const timings = diag.timings_ms ?? lastResult.timings_ms ?? {};

  return (
    <div className="space-y-5">
      <div>
        <h1 className="text-2xl font-semibold tracking-tight text-stone-900">
          Retrieval Inspector
        </h1>
        <p className="mt-1 text-sm text-stone-600">
          Transparent breakdown of hybrid retrieval, PostgreSQL full-text search
          (ts_rank_cd), RRF, and cross-encoder reranking.
        </p>
      </div>

      {/* Query & Route Summary */}
      <div className="rounded-lg border border-stone-200 bg-white p-4 space-y-3">
        <div className="text-xs text-stone-500 uppercase font-semibold tracking-wide">
          Evaluated Question
        </div>
        <p className="text-sm font-medium text-stone-900">
          {question ?? "Latest authorized query"}
        </p>

        <div className="grid gap-3 border-t border-stone-100 pt-3 text-xs sm:grid-cols-2 lg:grid-cols-4">
          <div>
            <span className="text-stone-500">Query Route: </span>
            <span className="font-mono font-semibold text-stone-900">
              {diag.route ?? lastResult.route ?? "hybrid"}
            </span>
          </div>
          <div>
            <span className="text-stone-500">Reranking: </span>
            <span className="font-semibold text-stone-900">
              {diag.reranking_used ? "Executed" : "Skipped"}
            </span>
            {diag.fallback_reason && (
              <span className="ml-1 text-amber-800">({diag.fallback_reason})</span>
            )}
          </div>
          <div>
            <span className="text-stone-500">Candidate Counts: </span>
            <span className="font-medium text-stone-900">
              Dense {(diag.dense_candidates ?? []).length} · FTS{" "}
              {(diag.lexical_candidates ?? []).length} · RRF{" "}
              {(diag.rrf_candidates ?? []).length} · Selected{" "}
              {(diag.selected_evidence ?? []).length}
            </span>
          </div>
          <div>
            <span className="text-stone-500">Bypassed Retrieval: </span>
            <span className="font-medium text-stone-900">
              {diag.bypassed_retrieval ? "Yes (Exact SQL)" : "No"}
            </span>
          </div>
        </div>

        {/* Stage timings */}
        <div className="flex flex-wrap gap-2 border-t border-stone-100 pt-3 text-[11px]">
          {Object.entries(timings).map(([k, v]) => (
            <span
              key={k}
              className="rounded border border-stone-200 bg-stone-50 px-2 py-0.5 font-mono text-stone-700"
            >
              {k}: {typeof v === "number" ? v.toFixed(2) : v} ms
            </span>
          ))}
        </div>
      </div>

      {/* Ranking comparison table */}
      <div className="rounded-lg border border-stone-200 bg-white overflow-hidden">
        <div className="border-b border-stone-200 px-4 py-3">
          <h2 className="text-sm font-semibold text-stone-900">
            Before-vs-After Candidate Ranking
          </h2>
          <p className="text-[11px] text-stone-500">
            Scores shown are raw cosine similarity, PostgreSQL FTS ts_rank_cd, RRF, and
            cross-encoder logits — never confidence percentages.
          </p>
        </div>

        {rows.length === 0 ? (
          <p className="p-4 text-xs text-stone-600">
            No vector/FTS candidates (exact SQL lookup route bypassed retrieval).
          </p>
        ) : (
          <div className="overflow-x-auto">
            <table className="w-full text-left text-xs">
              <thead className="bg-stone-50 text-stone-600">
                <tr className="border-b border-stone-200">
                  <th className="px-3 py-2 font-medium">Chunk</th>
                  <th className="px-3 py-2 font-medium">Source</th>
                  <th className="px-3 py-2 font-medium">Dense Rank (Cosine)</th>
                  <th className="px-3 py-2 font-medium">Lexical Rank (PG FTS)</th>
                  <th className="px-3 py-2 font-medium">RRF Rank</th>
                  <th className="px-3 py-2 font-medium">Reranked Rank</th>
                  <th className="px-3 py-2 font-medium">Selected</th>
                  <th className="px-3 py-2 font-medium">Inspect</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-stone-100">
                {rows.map((r) => (
                  <tr
                    key={r.chunk_id}
                    className={r.selected ? "bg-emerald-950/[0.03]" : ""}
                  >
                    <td className="px-3 py-2 font-mono text-stone-800">
                      {r.chunk_id.slice(0, 8)}
                    </td>
                    <td className="px-3 py-2">
                      <SourceBadge sourceType={r.source_type} />
                    </td>
                    <td className="px-3 py-2 font-mono">
                      {r.dense_rank !== null
                        ? `#${r.dense_rank} (${r.dense_score?.toFixed(3) ?? "—"})`
                        : "—"}
                    </td>
                    <td className="px-3 py-2 font-mono">
                      {r.lexical_rank !== null
                        ? `#${r.lexical_rank} (${r.lexical_score?.toFixed(3) ?? "—"})`
                        : "—"}
                    </td>
                    <td className="px-3 py-2 font-mono">
                      {r.rrf_rank !== null
                        ? `#${r.rrf_rank} (${r.rrf_score?.toFixed(4) ?? "—"})`
                        : "—"}
                    </td>
                    <td className="px-3 py-2 font-mono">
                      {r.reranked_rank !== null
                        ? `#${r.reranked_rank} (${r.rerank_score?.toFixed(3) ?? "—"})`
                        : "—"}
                    </td>
                    <td className="px-3 py-2">
                      {r.selected ? (
                        <span className="inline-flex items-center gap-1 font-medium text-emerald-800">
                          <CheckCircle2 className="h-3.5 w-3.5" />
                          Yes
                        </span>
                      ) : (
                        <span className="text-stone-400">No</span>
                      )}
                    </td>
                    <td className="px-3 py-2">
                      <div className="flex items-center gap-2">
                        {(r.raw_text || r.parent_text) && (
                          <button
                            type="button"
                            onClick={() =>
                              setExpandedChunkId((prev) =>
                                prev === r.chunk_id ? null : r.chunk_id
                              )
                            }
                            className="text-emerald-800 hover:underline"
                          >
                            {expandedChunkId === r.chunk_id ? "Hide" : "Text"}
                          </button>
                        )}
                        <button
                          type="button"
                          onClick={() => onOpenEvidence(r.record_id)}
                          className="inline-flex items-center gap-0.5 text-stone-600 hover:text-emerald-900 hover:underline"
                        >
                          <ExternalLink className="h-3 w-3" />
                          Source
                        </button>
                      </div>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </div>

      {/* Expanded candidate text & parent context */}
      {expandedChunkId && (
        <div className="rounded-lg border border-stone-200 bg-white p-4 space-y-3">
          <div className="flex items-center justify-between">
            <h3 className="text-xs font-semibold uppercase tracking-wide text-stone-500">
              Authorized Candidate &amp; Parent Context ({expandedChunkId.slice(0, 8)})
            </h3>
            <button
              type="button"
              onClick={() => setExpandedChunkId(null)}
              className="text-xs text-stone-500 hover:text-stone-900"
            >
              Close
            </button>
          </div>
          {(() => {
            const target = rowMap.get(expandedChunkId);
            if (!target) return null;
            return (
              <div className="grid gap-3 lg:grid-cols-2">
                <div className="rounded border border-stone-200 bg-[#faf9f5] p-3">
                  <p className="mb-1 text-[11px] font-semibold text-stone-500">
                    Selected Child Chunk
                  </p>
                  <pre className="whitespace-pre-wrap break-words font-sans text-xs text-stone-800">
                    {target.raw_text ?? "—"}
                  </pre>
                </div>
                <div className="rounded border border-stone-200 bg-stone-50 p-3">
                  <p className="mb-1 text-[11px] font-semibold text-stone-500">
                    Parent Context
                  </p>
                  <pre className="whitespace-pre-wrap break-words font-sans text-xs text-stone-700">
                    {target.parent_text ?? "No parent container attached"}
                  </pre>
                </div>
              </div>
            );
          })()}
        </div>
      )}
    </div>
  );
}
