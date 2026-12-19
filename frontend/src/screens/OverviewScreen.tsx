import { useCallback, useEffect, useState } from "react";
import {
  AlertCircle,
  CheckCircle2,
  Cpu,
  Database,
  FileText,
  GitBranch,
  KanbanSquare,
  Layers,
  MessageSquare,
  RefreshCw,
} from "lucide-react";
import {
  ApiError,
  fetchEpisodes,
  fetchOverview,
  type EpisodeOut,
  type OverviewOut,
  type ReadinessResponse,
} from "../api/client";
import { formatTimestamp } from "../utils/sanitize";

interface OverviewScreenProps {
  token: string;
  workspaceId: string;
  readiness: ReadinessResponse | null;
  onAuthExpired: () => void;
  onNavigateToEpisodes: () => void;
}

export function OverviewScreen({
  token,
  workspaceId,
  readiness,
  onAuthExpired,
  onNavigateToEpisodes,
}: OverviewScreenProps) {
  const [overview, setOverview] = useState<OverviewOut | null>(null);
  const [episodes, setEpisodes] = useState<EpisodeOut[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  const load = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const [ov, eps] = await Promise.all([
        fetchOverview(token, workspaceId),
        fetchEpisodes(token, { workspaceId }),
      ]);
      setOverview(ov);
      setEpisodes(eps);
    } catch (err) {
      if (err instanceof ApiError && err.status === 401) {
        onAuthExpired();
      }
      setOverview(null);
      setEpisodes([]);
      setError(err instanceof Error ? err.message : "Failed to load overview");
    } finally {
      setLoading(false);
    }
  }, [token, workspaceId, onAuthExpired]);

  useEffect(() => {
    void load();
  }, [load]);

  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h1 className="text-2xl font-semibold tracking-tight text-stone-900">
            Overview
          </h1>
          <p className="mt-1 text-sm text-stone-600">
            Authorized workspace inventory, indexing state, and local RAG runtime.
          </p>
        </div>
        <button
          type="button"
          onClick={() => void load()}
          disabled={loading}
          className="inline-flex items-center gap-1.5 rounded-md border border-stone-300 bg-white px-3 py-1.5 text-xs font-medium text-stone-700 hover:bg-stone-50 disabled:opacity-50"
        >
          <RefreshCw className={`h-3.5 w-3.5 ${loading ? "animate-spin" : ""}`} />
          Refresh
        </button>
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

      {overview && (
        <>
          {/* Source & Chunk summary cards */}
          <section aria-label="Workspace metrics" className="grid gap-4 sm:grid-cols-2 lg:grid-cols-4">
            <div className="rounded-lg border border-stone-200 bg-white p-4">
              <div className="flex items-center gap-2 text-xs font-medium text-stone-500">
                <FileText className="h-4 w-4 text-emerald-800" />
                GitHub Documents
              </div>
              <p className="mt-2 text-2xl font-semibold text-stone-900">
                {overview.source_counts.github}
              </p>
            </div>

            <div className="rounded-lg border border-stone-200 bg-white p-4">
              <div className="flex items-center gap-2 text-xs font-medium text-stone-500">
                <MessageSquare className="h-4 w-4 text-emerald-800" />
                Teams Conversations &amp; Messages
              </div>
              <p className="mt-2 text-2xl font-semibold text-stone-900">
                {overview.source_counts.teams_conversations}
                <span className="ml-2 text-sm font-normal text-stone-500">
                  ({overview.source_counts.teams_messages} chunks)
                </span>
              </p>
            </div>

            <div className="rounded-lg border border-stone-200 bg-white p-4">
              <div className="flex items-center gap-2 text-xs font-medium text-stone-500">
                <KanbanSquare className="h-4 w-4 text-emerald-800" />
                Jira Issues &amp; Attachments
              </div>
              <p className="mt-2 text-2xl font-semibold text-stone-900">
                {overview.source_counts.jira}
              </p>
              <p className="mt-1 text-xs text-stone-600">
                Comments: {(overview.source_counts as Record<string, number>).jira_comments ?? 0} ·{" "}
                Attachments:{" "}
                {(overview.source_counts as Record<string, number>).jira_attachments_completed ?? 0}/
                {(overview.source_counts as Record<string, number>).jira_attachments ?? 0}
              </p>
              <p className="mt-0.5 text-[11px] text-stone-500">
                Commits: {(overview.source_counts as Record<string, number>).github_commits ?? 0} ·{" "}
                PRs: {(overview.source_counts as Record<string, number>).github_prs ?? 0} ·{" "}
                Deployments: {(overview.source_counts as Record<string, number>).github_deployments ?? 0}
              </p>
            </div>

            <div className="rounded-lg border border-stone-200 bg-white p-4">
              <div className="flex items-center gap-2 text-xs font-medium text-stone-500">
                <Layers className="h-4 w-4 text-emerald-800" />
                Indexed Chunks
              </div>
              <p className="mt-2 text-2xl font-semibold text-stone-900">
                {overview.chunk_counts.total}
              </p>
              <p className="mt-1 text-xs text-stone-600">
                Ready: {overview.chunk_counts.ready} · Pending:{" "}
                {overview.chunk_counts.pending} · Failed: {overview.chunk_counts.failed}
              </p>
            </div>
          </section>

          {/* Runtime & Database readiness */}
          <section className="grid gap-4 lg:grid-cols-2">
            <div className="rounded-lg border border-stone-200 bg-white p-5 space-y-3">
              <div className="flex items-center gap-2 text-sm font-semibold text-stone-900">
                <Database className="h-4 w-4 text-emerald-800" />
                PostgreSQL &amp; Retrieval Pipeline
              </div>
              <dl className="grid grid-cols-1 gap-2 text-xs sm:grid-cols-2">
                <div>
                  <dt className="text-stone-500">PostgreSQL + pgvector</dt>
                  <dd className="mt-0.5 flex items-center gap-1 font-medium text-stone-900">
                    <CheckCircle2 className="h-3.5 w-3.5 text-emerald-700" />
                    {readiness?.database.connected && readiness.database.pgvector_installed
                      ? "Connected & ready"
                      : "Unavailable"}
                  </dd>
                </div>
                <div>
                  <dt className="text-stone-500">Embedding Model</dt>
                  <dd className="mt-0.5 font-mono text-stone-900">
                    {overview.runtime_config.dense_model} (
                    {overview.runtime_config.dense_dimension}d)
                  </dd>
                </div>
                <div>
                  <dt className="text-stone-500">Reranker</dt>
                  <dd className="mt-0.5 font-mono text-stone-900">
                    {overview.runtime_config.reranker_model}
                  </dd>
                </div>
                <div>
                  <dt className="text-stone-500">Retrieval Top-K / Rerank Top-N</dt>
                  <dd className="mt-0.5 text-stone-900">
                    Dense {overview.runtime_config.dense_top_k} · FTS{" "}
                    {overview.runtime_config.lexical_top_k} · Rerank{" "}
                    {overview.runtime_config.rerank_top_n} · Evidence{" "}
                    {overview.runtime_config.evidence_top_k}
                  </dd>
                </div>
              </dl>
            </div>

            <div className="rounded-lg border border-stone-200 bg-white p-5 space-y-3">
              <div className="flex items-center gap-2 text-sm font-semibold text-stone-900">
                <Cpu className="h-4 w-4 text-emerald-800" />
                Generation &amp; Profile
              </div>
              <dl className="grid grid-cols-1 gap-2 text-xs sm:grid-cols-2">
                <div>
                  <dt className="text-stone-500">LLM Provider</dt>
                  <dd className="mt-0.5 font-medium text-stone-900">
                    {overview.runtime_config.llm_provider}
                  </dd>
                </div>
                <div>
                  <dt className="text-stone-500">Selected Model</dt>
                  <dd className="mt-0.5 font-mono text-stone-900">
                    {overview.runtime_config.llm_model}
                  </dd>
                </div>
                <div>
                  <dt className="text-stone-500">Hardware Profile</dt>
                  <dd className="mt-0.5 font-medium text-stone-900">
                    {overview.runtime_config.hardware_profile}
                  </dd>
                </div>
                <div>
                  <dt className="text-stone-500">Delivery Episodes</dt>
                  <dd className="mt-0.5 font-medium text-stone-900">
                    {overview.episode_count} available
                  </dd>
                </div>
              </dl>
            </div>
          </section>

          {/* Delivery Episodes & Recent Jobs */}
          <section className="grid gap-4 lg:grid-cols-2">
            <div className="rounded-lg border border-stone-200 bg-white p-5">
              <div className="mb-3 flex items-center justify-between">
                <div className="flex items-center gap-2 text-sm font-semibold text-stone-900">
                  <GitBranch className="h-4 w-4 text-emerald-800" />
                  Available Delivery Episodes ({episodes.length})
                </div>
                <button
                  type="button"
                  onClick={onNavigateToEpisodes}
                  className="text-xs font-medium text-emerald-800 hover:underline"
                >
                  View all
                </button>
              </div>
              {episodes.length === 0 ? (
                <p className="text-xs text-stone-500">
                  No delivery episodes computed yet for this workspace.
                </p>
              ) : (
                <ul className="divide-y divide-stone-100 text-xs">
                  {episodes.slice(0, 6).map((ep) => (
                    <li
                      key={ep.episode_id}
                      className="flex items-center justify-between gap-2 py-2"
                    >
                      <div className="min-w-0">
                        <span className="font-mono font-semibold text-emerald-900">
                          {ep.issue_key}
                        </span>{" "}
                        <span className="truncate text-stone-800">{ep.title}</span>
                      </div>
                      <span className="shrink-0 rounded border border-stone-200 bg-stone-50 px-2 py-0.5 text-[11px] text-stone-700">
                        {ep.status}
                      </span>
                    </li>
                  ))}
                </ul>
              )}
            </div>

            <div className="rounded-lg border border-stone-200 bg-white p-5">
              <h2 className="mb-3 text-sm font-semibold text-stone-900">
                Recent Ingestion &amp; Indexing Jobs
              </h2>
              {overview.recent_jobs.length === 0 ? (
                <p className="text-xs text-stone-500">
                  No jobs recorded yet in this workspace.
                </p>
              ) : (
                <div className="overflow-x-auto">
                  <table className="w-full text-left text-xs">
                    <thead>
                      <tr className="border-b border-stone-200 text-stone-500">
                        <th className="py-1.5 pr-3 font-medium">Type</th>
                        <th className="py-1.5 pr-3 font-medium">Status</th>
                        <th className="py-1.5 pr-3 font-medium">Items</th>
                        <th className="py-1.5 font-medium">Finished</th>
                      </tr>
                    </thead>
                    <tbody className="divide-y divide-stone-100">
                      {overview.recent_jobs.slice(0, 6).map((job) => (
                        <tr key={job.job_id}>
                          <td className="py-1.5 pr-3 font-mono text-stone-800">
                            {job.job_type}
                          </td>
                          <td className="py-1.5 pr-3">
                            <span
                              className={`rounded px-1.5 py-0.5 text-[11px] font-medium ${
                                job.status === "completed"
                                  ? "bg-emerald-50 text-emerald-900"
                                  : job.status === "failed"
                                  ? "bg-red-50 text-red-800"
                                  : "bg-stone-100 text-stone-700"
                              }`}
                            >
                              {job.status}
                            </span>
                          </td>
                          <td className="py-1.5 pr-3 text-stone-700">
                            {job.processed_items}/{job.total_items}
                          </td>
                          <td className="py-1.5 text-stone-500">
                            {formatTimestamp(job.finished_at ?? job.started_at)}
                          </td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              )}
            </div>
          </section>
        </>
      )}
    </div>
  );
}
