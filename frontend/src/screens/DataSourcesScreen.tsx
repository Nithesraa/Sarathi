import { useCallback, useEffect, useState } from "react";
import {
  AlertCircle,
  CheckCircle2,
  Loader2,
  RefreshCw,
} from "lucide-react";
import {
  ApiError,
  fetchJobStatus,
  fetchSources,
  startIngestion,
  type IngestionJobSummary,
  type JobOut,
  type SourceStatusOut,
  type SourceType,
} from "../api/client";
import { formatSourceLabel, formatTimestamp } from "../utils/sanitize";
import { SourceBadge } from "../components/SourceBadge";

interface DataSourcesScreenProps {
  token: string;
  workspaceId: string;
  onAuthExpired: () => void;
  onDataUpdated: () => void;
}

export function DataSourcesScreen({
  token,
  workspaceId,
  onAuthExpired,
  onDataUpdated,
}: DataSourcesScreenProps) {
  const [sources, setSources] = useState<SourceStatusOut[]>([]);
  const [loading, setLoading] = useState(true);
  const [ingestingSource, setIngestingSource] = useState<string | null>(null);
  const [lastJobs, setLastJobs] = useState<IngestionJobSummary[]>([]);
  const [jobDetails, setJobDetails] = useState<Record<string, JobOut>>({});
  const [error, setError] = useState<string | null>(null);

  const load = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const rows = await fetchSources(token, workspaceId);
      setSources(rows);
    } catch (err) {
      if (err instanceof ApiError && err.status === 401) {
        onAuthExpired();
      }
      setError(err instanceof Error ? err.message : "Failed to load data sources");
    } finally {
      setLoading(false);
    }
  }, [token, workspaceId, onAuthExpired]);

  useEffect(() => {
    setLastJobs([]);
    setJobDetails({});
    void load();
  }, [load]);

  const handleIngest = async (sourceTypes: SourceType[], label: string) => {
    setIngestingSource(label);
    setError(null);
    try {
      const resp = await startIngestion(token, workspaceId, sourceTypes);
      setLastJobs(resp.jobs);
      const fetched: Record<string, JobOut> = {};
      for (const j of resp.jobs) {
        try {
          fetched[j.job_id] = await fetchJobStatus(token, workspaceId, j.job_id);
        } catch {
          // ignore secondary status fetch failure
        }
      }
      setJobDetails(fetched);
      await load();
      onDataUpdated();
    } catch (err) {
      if (err instanceof ApiError && err.status === 401) {
        onAuthExpired();
      }
      setError(err instanceof Error ? err.message : "Ingestion failed");
    } finally {
      setIngestingSource(null);
    }
  };

  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h1 className="text-2xl font-semibold tracking-tight text-stone-900">
            Data Sources
          </h1>
          <p className="mt-1 text-sm text-stone-600">
            Manage authorized fixture imports and review live connector readiness.
          </p>
        </div>

        <div className="flex items-center gap-2">
          <button
            type="button"
            onClick={() => void load()}
            disabled={loading || ingestingSource !== null}
            className="inline-flex items-center gap-1.5 rounded-md border border-stone-300 bg-white px-3 py-1.5 text-xs font-medium text-stone-700 hover:bg-stone-50 disabled:opacity-50"
          >
            <RefreshCw className={`h-3.5 w-3.5 ${loading ? "animate-spin" : ""}`} />
            Refresh
          </button>
          <button
            type="button"
            onClick={() => void handleIngest(["github", "teams", "jira"], "all")}
            disabled={ingestingSource !== null}
            className="inline-flex items-center gap-1.5 rounded-md bg-[#122b23] px-3.5 py-1.5 text-xs font-semibold text-white hover:bg-emerald-900 disabled:opacity-50"
          >
            {ingestingSource === "all" && (
              <Loader2 className="h-3.5 w-3.5 animate-spin" />
            )}
            Import All Fixtures
          </button>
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

      <div className="grid gap-4 md:grid-cols-3">
        {sources.map((src) => {
          const isLiveUnverified = src.mode === "live_unverified";
          return (
            <div
              key={src.source_type}
              className="flex flex-col justify-between rounded-lg border border-stone-200 bg-white p-5 space-y-4"
            >
              <div className="space-y-3">
                <div className="flex items-center justify-between gap-2">
                  <SourceBadge sourceType={src.source_type} />
                  <span
                    className={`rounded-full px-2.5 py-0.5 text-[11px] font-medium ${
                      isLiveUnverified
                        ? "border border-amber-300 bg-amber-50 text-amber-900"
                        : "border border-emerald-200 bg-emerald-50 text-emerald-900"
                    }`}
                  >
                    {src.mode}
                  </span>
                </div>

                <h2 className="text-base font-semibold text-stone-900">
                  {formatSourceLabel(src.source_type)} Connector
                </h2>

                <dl className="space-y-1.5 text-xs text-stone-600">
                  <div className="flex justify-between">
                    <dt>Authorized records</dt>
                    <dd className="font-semibold text-stone-900">{src.record_count}</dd>
                  </div>
                  <div className="flex justify-between">
                    <dt>Last successful sync</dt>
                    <dd className="text-stone-800">
                      {formatTimestamp(src.last_success_at)}
                    </dd>
                  </div>
                  <div className="flex justify-between">
                    <dt>Sync state</dt>
                    <dd className="font-medium text-stone-800">
                      {src.last_error
                        ? "Error"
                        : src.record_count > 0
                        ? "Synchronized"
                        : "Not ingested"}
                    </dd>
                  </div>
                </dl>

                {src.last_error && (
                  <div className="rounded border border-red-200 bg-red-50 p-2 text-xs text-red-900">
                    {src.last_error}
                  </div>
                )}
              </div>

              <button
                type="button"
                onClick={() =>
                  void handleIngest([src.source_type], src.source_type)
                }
                disabled={ingestingSource !== null}
                className="inline-flex w-full items-center justify-center gap-1.5 rounded-md border border-stone-300 bg-white px-3 py-2 text-xs font-medium text-stone-800 hover:bg-stone-50 disabled:opacity-50"
              >
                {ingestingSource === src.source_type && (
                  <Loader2 className="h-3.5 w-3.5 animate-spin" />
                )}
                Sync {formatSourceLabel(src.source_type)} Fixture
              </button>
            </div>
          );
        })}
      </div>

      {lastJobs.length > 0 && (
        <div className="rounded-lg border border-stone-200 bg-white p-5 space-y-3">
          <div className="flex items-center gap-2 text-sm font-semibold text-stone-900">
            <CheckCircle2 className="h-4 w-4 text-emerald-700" />
            Latest Ingestion Job Progress
          </div>
          <div className="overflow-x-auto">
            <table className="w-full text-left text-xs">
              <thead>
                <tr className="border-b border-stone-200 text-stone-500">
                  <th className="py-2 pr-3 font-medium">Source</th>
                  <th className="py-2 pr-3 font-medium">Mode</th>
                  <th className="py-2 pr-3 font-medium">Status</th>
                  <th className="py-2 pr-3 font-medium">Records</th>
                  <th className="py-2 pr-3 font-medium">New Revisions</th>
                  <th className="py-2 font-medium">Tombstones</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-stone-100">
                {lastJobs.map((j) => {
                  const detail = jobDetails[j.job_id];
                  return (
                    <tr key={j.job_id}>
                      <td className="py-2 pr-3 font-medium capitalize">
                        {j.source_type}
                      </td>
                      <td className="py-2 pr-3">{j.mode}</td>
                      <td className="py-2 pr-3">
                        {detail?.status ?? j.status}
                      </td>
                      <td className="py-2 pr-3">{j.total_records}</td>
                      <td className="py-2 pr-3">{j.new_revisions}</td>
                      <td className="py-2">{j.tombstoned_records}</td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        </div>
      )}
    </div>
  );
}
