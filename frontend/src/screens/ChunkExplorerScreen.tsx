import { useCallback, useEffect, useState } from "react";
import {
  AlertCircle,
  ChevronLeft,
  ChevronRight,
  ExternalLink,
  Loader2,
} from "lucide-react";
import {
  ApiError,
  fetchChunks,
  type ChunkOut,
  type OverviewOut,
  type SourceType,
} from "../api/client";
import { SourceBadge } from "../components/SourceBadge";

interface ChunkExplorerScreenProps {
  token: string;
  workspaceId: string;
  overview: OverviewOut | null;
  onOpenEvidence: (recordId: string) => void;
  onAuthExpired: () => void;
}

const PAGE_SIZE = 10;

export function ChunkExplorerScreen({
  token,
  workspaceId,
  overview,
  onOpenEvidence,
  onAuthExpired,
}: ChunkExplorerScreenProps) {
  const [sourceFilter, setSourceFilter] = useState<SourceType | "">("");
  const [chunkTypeFilter, setChunkTypeFilter] = useState("");
  const [issueKey, setIssueKey] = useState("");
  const [projectKey, setProjectKey] = useState("");
  const [includeParents, setIncludeParents] = useState(false);
  const [offset, setOffset] = useState(0);
  const [chunks, setChunks] = useState<ChunkOut[]>([]);
  const [total, setTotal] = useState(0);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [viewMode, setViewMode] = useState<"compare" | "raw" | "enriched">(
    "compare"
  );

  const load = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const res = await fetchChunks(token, {
        workspaceId,
        sourceType: sourceFilter,
        chunkType: chunkTypeFilter || undefined,
        issueKey,
        projectKey,
        includeParents,
        limit: PAGE_SIZE,
        offset,
      });
      setChunks(res.items);
      setTotal(res.total);
    } catch (err) {
      if (err instanceof ApiError && err.status === 401) {
        onAuthExpired();
      }
      setError(err instanceof Error ? err.message : "Failed to load chunks");
    } finally {
      setLoading(false);
    }
  }, [
    token,
    workspaceId,
    sourceFilter,
    chunkTypeFilter,
    issueKey,
    projectKey,
    includeParents,
    offset,
    onAuthExpired,
  ]);

  useEffect(() => {
    void load();
  }, [load]);

  const embeddingMeta = overview
    ? `${overview.runtime_config.dense_model} (${overview.runtime_config.dense_dimension}d)`
    : "BAAI/bge-small-en-v1.5 (384d)";

  return (
    <div className="space-y-5">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h1 className="text-2xl font-semibold tracking-tight text-stone-900">
            Chunk Explorer
          </h1>
          <p className="mt-1 text-sm text-stone-600">
            Inspect source-aware child/parent chunks, token budgets, and contextual
            embedding prefixes.
          </p>
        </div>

        <div className="inline-flex rounded-md border border-stone-300 bg-white p-0.5 text-xs">
          {(
            [
              { id: "compare", label: "Side-by-side" },
              { id: "raw", label: "Original" },
              { id: "enriched", label: "Enriched" },
            ] as const
          ).map((m) => (
            <button
              key={m.id}
              type="button"
              onClick={() => setViewMode(m.id)}
              className={`rounded px-2.5 py-1 font-medium ${
                viewMode === m.id
                  ? "bg-[#122b23] text-white"
                  : "text-stone-700 hover:bg-stone-50"
              }`}
            >
              {m.label}
            </button>
          ))}
        </div>
      </div>

      {/* Filter bar */}
      <div className="grid gap-3 rounded-lg border border-stone-200 bg-white p-4 sm:grid-cols-2 lg:grid-cols-4">
        <div>
          <label
            htmlFor="chunk-source-filter"
            className="block text-[11px] font-medium text-stone-500 uppercase"
          >
            Source
          </label>
          <select
            id="chunk-source-filter"
            value={sourceFilter}
            onChange={(e) => {
              setOffset(0);
              setSourceFilter(e.target.value as SourceType | "");
            }}
            className="mt-1 w-full rounded-md border border-stone-300 bg-white px-2.5 py-1.5 text-xs text-stone-900"
          >
            <option value="">All sources</option>
            <option value="github">GitHub</option>
            <option value="teams">Teams</option>
            <option value="jira">Jira</option>
          </select>
        </div>

        <div>
          <label
            htmlFor="chunk-subtype-filter"
            className="block text-[11px] font-medium text-stone-500 uppercase"
          >
            Subtype
          </label>
          <select
            id="chunk-subtype-filter"
            value={chunkTypeFilter}
            onChange={(e) => {
              setOffset(0);
              setChunkTypeFilter(e.target.value);
            }}
            className="mt-1 w-full rounded-md border border-stone-300 bg-white px-2.5 py-1.5 text-xs text-stone-900"
          >
            <option value="">All subtypes</option>
            <option value="github_commit">GitHub Commit</option>
            <option value="github_pr">GitHub PR</option>
            <option value="github_workflow">GitHub Workflow</option>
            <option value="github_deployment">GitHub Deployment</option>
            <option value="comment">Jira Comment</option>
            <option value="attachment_page">Jira Attachment Page</option>
          </select>
        </div>

        <div>
          <label
            htmlFor="chunk-issue-filter"
            className="block text-[11px] font-medium text-stone-500 uppercase"
          >
            Issue key
          </label>
          <input
            id="chunk-issue-filter"
            type="text"
            value={issueKey}
            onChange={(e) => {
              setOffset(0);
              setIssueKey(e.target.value);
            }}
            placeholder="e.g. PAY-104"
            className="mt-1 w-full rounded-md border border-stone-300 bg-white px-2.5 py-1.5 text-xs text-stone-900"
          />
        </div>

        <div>
          <label
            htmlFor="chunk-project-filter"
            className="block text-[11px] font-medium text-stone-500 uppercase"
          >
            Project key
          </label>
          <input
            id="chunk-project-filter"
            type="text"
            value={projectKey}
            onChange={(e) => {
              setOffset(0);
              setProjectKey(e.target.value);
            }}
            placeholder="e.g. PAY"
            className="mt-1 w-full rounded-md border border-stone-300 bg-white px-2.5 py-1.5 text-xs text-stone-900"
          />
        </div>

        <div className="flex items-end">
          <label className="inline-flex items-center gap-2 text-xs font-medium text-stone-700 cursor-pointer pb-1.5">
            <input
              type="checkbox"
              checked={includeParents}
              onChange={(e) => {
                setOffset(0);
                setIncludeParents(e.target.checked);
              }}
              className="rounded border-stone-300 text-emerald-800 focus:ring-emerald-700"
            />
            Include parent containers
          </label>
        </div>
      </div>

      {error && (
        <div
          role="alert"
          className="flex items-start gap-2.5 rounded-lg border border-red-200 bg-red-50 p-4 text-sm text-red-900"
        >
          <AlertCircle className="mt-0.5 h-4 w-4 shrink-0 text-red-700" />
          <span>{error}</span>
        </div>
      )}

      {loading ? (
        <div className="flex items-center gap-2 rounded-lg border border-stone-200 bg-white p-6 text-sm text-stone-600">
          <Loader2 className="h-4 w-4 animate-spin text-emerald-800" />
          <span>Loading authorized chunks...</span>
        </div>
      ) : chunks.length === 0 ? (
        <div className="rounded-lg border border-stone-200 bg-white p-6 text-sm text-stone-600">
          No chunks match the current filters in this workspace.
        </div>
      ) : (
        <div className="space-y-4">
          {chunks.map((chunk) => (
            <article
              key={chunk.chunk_id}
              className="rounded-lg border border-stone-200 bg-white p-4 space-y-3"
            >
              <div className="flex flex-wrap items-center justify-between gap-2 border-b border-stone-100 pb-2.5">
                <div className="flex flex-wrap items-center gap-2">
                  <SourceBadge sourceType={chunk.source_type} />
                  <span className="rounded border border-stone-200 bg-stone-50 px-2 py-0.5 text-[11px] font-mono text-stone-700">
                    {chunk.chunk_type} · {chunk.chunking_version}
                  </span>
                  <span className="rounded border border-stone-200 bg-stone-50 px-2 py-0.5 text-[11px] text-stone-700">
                    {chunk.token_count} tokens
                  </span>
                  <span
                    className={`rounded px-2 py-0.5 text-[11px] font-medium ${
                      chunk.index_state === "ready"
                        ? "bg-emerald-50 text-emerald-900"
                        : chunk.index_state === "failed"
                        ? "bg-red-50 text-red-800"
                        : "bg-amber-50 text-amber-900"
                    }`}
                  >
                    index: {chunk.index_state}
                  </span>
                  {chunk.is_parent && (
                    <span className="rounded bg-stone-200 px-2 py-0.5 text-[11px] font-medium text-stone-800">
                      Parent container
                    </span>
                  )}
                </div>

                <button
                  type="button"
                  onClick={() => onOpenEvidence(chunk.record_id)}
                  className="inline-flex items-center gap-1 text-xs font-medium text-emerald-800 hover:underline"
                >
                  <ExternalLink className="h-3.5 w-3.5" />
                  Open original evidence
                </button>
              </div>

              <div className="flex flex-wrap gap-x-5 gap-y-1 text-[11px] text-stone-500">
                <span>
                  Chunk: <code className="font-mono">{chunk.chunk_id.slice(0, 8)}</code>
                </span>
                <span>
                  Record: <code className="font-mono">{chunk.record_id.slice(0, 8)}</code>
                </span>
                <span>
                  Revision:{" "}
                  <code className="font-mono">{chunk.revision_id.slice(0, 8)}</code>
                </span>
                {chunk.parent_chunk_id && (
                  <span>
                    Parent:{" "}
                    <code className="font-mono">
                      {chunk.parent_chunk_id.slice(0, 8)}
                    </code>
                  </span>
                )}
                <span>Embedding: {embeddingMeta}</span>
                {chunk.entity_keys.length > 0 && (
                  <span>Entities: {chunk.entity_keys.join(", ")}</span>
                )}
              </div>

              <div
                className={`grid gap-3 ${
                  viewMode === "compare" ? "lg:grid-cols-2" : "grid-cols-1"
                }`}
              >
                {(viewMode === "compare" || viewMode === "raw") && (
                  <div className="rounded border border-stone-200 bg-[#faf9f5] p-3">
                    <p className="mb-1.5 text-[11px] font-semibold uppercase tracking-wide text-stone-500">
                      Original Source Text
                    </p>
                    <pre className="max-h-56 overflow-y-auto whitespace-pre-wrap break-words font-sans text-xs leading-relaxed text-stone-800">
                      {chunk.raw_text}
                    </pre>
                  </div>
                )}

                {(viewMode === "compare" || viewMode === "enriched") && (
                  <div className="rounded border border-emerald-800/20 bg-emerald-950/[0.03] p-3">
                    <p className="mb-1.5 text-[11px] font-semibold uppercase tracking-wide text-emerald-900">
                      Contextually Enriched Embedding Text
                    </p>
                    <pre className="max-h-56 overflow-y-auto whitespace-pre-wrap break-words font-sans text-xs leading-relaxed text-stone-800">
                      {chunk.embedding_text}
                    </pre>
                  </div>
                )}
              </div>
            </article>
          ))}
        </div>
      )}

      {/* Pagination */}
      <div className="flex items-center justify-between border-t border-stone-200 pt-3 text-xs text-stone-600">
        <span>
          Showing {total === 0 ? 0 : offset + 1}–{Math.min(offset + PAGE_SIZE, total)} of{" "}
          {total} chunks
        </span>
        <div className="flex items-center gap-2">
          <button
            type="button"
            disabled={offset === 0 || loading}
            onClick={() => setOffset((o) => Math.max(0, o - PAGE_SIZE))}
            className="inline-flex items-center gap-1 rounded border border-stone-300 bg-white px-2.5 py-1 font-medium text-stone-700 hover:bg-stone-50 disabled:opacity-50"
          >
            <ChevronLeft className="h-3.5 w-3.5" />
            Previous
          </button>
          <button
            type="button"
            disabled={offset + PAGE_SIZE >= total || loading}
            onClick={() => setOffset((o) => o + PAGE_SIZE)}
            className="inline-flex items-center gap-1 rounded border border-stone-300 bg-white px-2.5 py-1 font-medium text-stone-700 hover:bg-stone-50 disabled:opacity-50"
          >
            Next
            <ChevronRight className="h-3.5 w-3.5" />
          </button>
        </div>
      </div>
    </div>
  );
}
