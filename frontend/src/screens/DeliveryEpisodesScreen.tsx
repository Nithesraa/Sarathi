import { useCallback, useEffect, useState } from "react";
import {
  AlertCircle,
  AlertTriangle,
  ExternalLink,
  GitBranch,
  Loader2,
  ShieldAlert,
} from "lucide-react";
import {
  ApiError,
  fetchEpisodes,
  type EpisodeOut,
  type EpisodeTextOrObject,
} from "../api/client";
import { formatTimestamp } from "../utils/sanitize";
import { SourceBadge } from "../components/SourceBadge";

interface DeliveryEpisodesScreenProps {
  token: string;
  workspaceId: string;
  onOpenEvidence: (recordId: string) => void;
  onAuthExpired: () => void;
}

function itemText(item: EpisodeTextOrObject): string {
  if (typeof item === "string") return item;
  if (item.text) return item.text;
  if (item.description) return item.description;
  if (item.title) return item.title;
  if (item.excerpt) return item.excerpt;
  if (item.event) return item.event;
  if (item.type && item.target_key) return `${item.type}: ${item.target_key}`;
  if (item.field) {
    return `${item.field}: ${item.from ?? "—"} → ${item.to ?? "—"}${
      item.actor ? ` (${item.actor})` : ""
    }`;
  }
  return JSON.stringify(item);
}

export function DeliveryEpisodesScreen({
  token,
  workspaceId,
  onOpenEvidence,
  onAuthExpired,
}: DeliveryEpisodesScreenProps) {
  const [episodes, setEpisodes] = useState<EpisodeOut[]>([]);
  const [issueFilter, setIssueFilter] = useState("");
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  const load = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const rows = await fetchEpisodes(token, {
        workspaceId,
        issueKey: issueFilter,
      });
      setEpisodes(rows);
    } catch (err) {
      if (err instanceof ApiError && err.status === 401) {
        onAuthExpired();
      }
      setError(err instanceof Error ? err.message : "Failed to load episodes");
    } finally {
      setLoading(false);
    }
  }, [token, workspaceId, issueFilter, onAuthExpired]);

  useEffect(() => {
    void load();
  }, [load]);

  return (
    <div className="space-y-5">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h1 className="text-2xl font-semibold tracking-tight text-stone-900">
            Delivery Episodes
          </h1>
          <p className="mt-1 text-sm text-stone-600">
            Issue-centric delivery tracking across GitHub, Teams, and Jira.
          </p>
        </div>

        <div className="w-full sm:w-56">
          <label htmlFor="episode-issue-filter" className="sr-only">
            Filter by issue key
          </label>
          <input
            id="episode-issue-filter"
            type="text"
            value={issueFilter}
            onChange={(e) => setIssueFilter(e.target.value)}
            placeholder="Filter by issue (e.g. PAY-104)"
            className="w-full rounded-md border border-stone-300 bg-white px-3 py-1.5 text-xs text-stone-900"
          />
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
          <span>Loading authorized delivery episodes...</span>
        </div>
      ) : episodes.length === 0 ? (
        <div className="rounded-lg border border-stone-200 bg-white p-6 text-sm text-stone-600">
          No delivery episodes found for this workspace or filter.
        </div>
      ) : (
        <div className="space-y-5">
          {episodes.map((ep) => {
            const s = ep.summary ?? {};
            const requirements =
              s.intended_requirements ?? s.requirements ?? [];
            const commitments =
              s.explicit_commitments ?? s.commitments ?? [];
            const blockers = s.reported_blockers ?? [];
            const dependencies = s.dependencies ?? [];
            const conflicts = s.conflicts ?? [];
            const risks = s.inferred_risks ?? [];
            const actions = s.proposed_actions ?? s.proposed_human_actions ?? [];
            const timeline = s.historical_changes ?? s.timeline ?? [];

            return (
              <article
                key={ep.episode_id}
                className="rounded-lg border border-stone-200 bg-white p-5 space-y-4"
              >
                <div className="flex flex-wrap items-start justify-between gap-3 border-b border-stone-100 pb-3">
                  <div>
                    <div className="flex flex-wrap items-center gap-2">
                      <GitBranch className="h-4 w-4 text-emerald-800" />
                      <span className="font-mono text-sm font-semibold text-emerald-950">
                        {ep.issue_key}
                      </span>
                      <span className="rounded border border-stone-200 bg-stone-50 px-2 py-0.5 text-[11px] font-medium text-stone-700">
                        Jira: {s.recorded_state?.status ?? ep.status}
                      </span>
                      <span className="rounded border border-emerald-200 bg-emerald-50 px-2 py-0.5 text-[11px] font-medium text-emerald-900">
                        {ep.verification_state}
                      </span>
                    </div>
                    <h2 className="mt-1 text-base font-semibold text-stone-900">
                      {ep.title}
                    </h2>
                  </div>

                  <div className="text-right text-xs text-stone-600">
                    <div>
                      Owner/Assignee:{" "}
                      <span className="font-medium text-stone-900">
                        {s.recorded_state?.assignee ?? ep.owner}
                      </span>
                    </div>
                    <div>Due: {formatTimestamp(ep.due_date)}</div>
                  </div>
                </div>

                {/* Recorded Facts vs Inferred Risks */}
                <div className="grid gap-4 lg:grid-cols-2">
                  <div className="rounded-md border border-stone-200 bg-[#faf9f5] p-4 space-y-3">
                    <h3 className="text-xs font-semibold uppercase tracking-wide text-stone-600">
                      Recorded Facts &amp; Signals
                    </h3>

                    {requirements.length > 0 && (
                      <div>
                        <p className="text-[11px] font-semibold text-stone-500">
                          Requirements
                        </p>
                        <ul className="mt-1 list-disc space-y-1 pl-4 text-xs text-stone-800">
                          {requirements.map((r, i) => (
                            <li key={i}>{itemText(r)}</li>
                          ))}
                        </ul>
                      </div>
                    )}

                    {commitments.length > 0 && (
                      <div>
                        <p className="text-[11px] font-semibold text-stone-500">
                          Commitments
                        </p>
                        <ul className="mt-1 list-disc space-y-1 pl-4 text-xs text-stone-800">
                          {commitments.map((c, i) => (
                            <li key={i}>{itemText(c)}</li>
                          ))}
                        </ul>
                      </div>
                    )}

                    {blockers.length > 0 && (
                      <div>
                        <p className="text-[11px] font-semibold text-red-800">
                          Reported Blockers
                        </p>
                        <ul className="mt-1 list-disc space-y-1 pl-4 text-xs text-red-950">
                          {blockers.map((b, i) => (
                            <li key={i}>{itemText(b)}</li>
                          ))}
                        </ul>
                      </div>
                    )}

                    {dependencies.length > 0 && (
                      <div>
                        <p className="text-[11px] font-semibold text-stone-500">
                          Dependencies
                        </p>
                        <ul className="mt-1 list-disc space-y-1 pl-4 text-xs text-stone-800">
                          {dependencies.map((d, i) => (
                            <li key={i}>{itemText(d)}</li>
                          ))}
                        </ul>
                      </div>
                    )}

                    {Array.isArray((s as Record<string, unknown>).deployments) &&
                      ((s as Record<string, unknown>).deployments as unknown[]).length > 0 && (
                        <div>
                          <p className="text-[11px] font-semibold text-stone-500">
                            Deployments &amp; Delivery Activity
                          </p>
                          <ul className="mt-1 list-disc space-y-1 pl-4 text-xs text-stone-800">
                            {((s as Record<string, unknown>).deployments as Record<string, unknown>[]).map(
                              (d, i) => (
                                <li key={i}>
                                  {String(d.environment ?? "env")}:{" "}
                                  <span className="font-medium">
                                    {String(d.current_status ?? "Unverified")}
                                  </span>
                                  {d.sha ? ` (${String(d.sha).slice(0, 8)})` : ""}
                                </li>
                              )
                            )}
                          </ul>
                        </div>
                      )}

                    {Array.isArray((s as Record<string, unknown>).client_feedback) &&
                      ((s as Record<string, unknown>).client_feedback as unknown[]).length > 0 && (
                        <div>
                          <p className="text-[11px] font-semibold text-stone-500">
                            Client Feedback
                          </p>
                          <ul className="mt-1 list-disc space-y-1 pl-4 text-xs text-stone-800">
                            {((s as Record<string, unknown>).client_feedback as Record<string, unknown>[]).map(
                              (c, i) => (
                                <li key={i}>
                                  {String(c.author_name ?? "Client")} ({String(c.author_role ?? "commenter")}):{" "}
                                  {String(c.body_text ?? "")}
                                </li>
                              )
                            )}
                          </ul>
                        </div>
                      )}

                    {Array.isArray((s as Record<string, unknown>).attachments) &&
                      ((s as Record<string, unknown>).attachments as unknown[]).length > 0 && (
                        <div>
                          <p className="text-[11px] font-semibold text-stone-500">
                            Extracted Attachments
                          </p>
                          <ul className="mt-1 list-disc space-y-1 pl-4 text-xs text-stone-800">
                            {((s as Record<string, unknown>).attachments as Record<string, unknown>[]).map(
                              (a, i) => (
                                <li key={i}>
                                  {String(a.filename ?? "attachment")} ({String(a.extraction_method ?? "text")},{" "}
                                  {String(a.page_count ?? 1)}p)
                                </li>
                              )
                            )}
                          </ul>
                        </div>
                      )}
                  </div>

                  <div className="rounded-md border border-amber-200/80 bg-amber-50/40 p-4 space-y-3">
                    <h3 className="flex items-center gap-1.5 text-xs font-semibold uppercase tracking-wide text-amber-950">
                      <AlertTriangle className="h-3.5 w-3.5 text-amber-700" />
                      Inferred Risks &amp; Proposed Human Actions
                    </h3>

                    {conflicts.length > 0 && (
                      <div className="rounded border border-amber-200 bg-white p-2.5 text-xs text-amber-950 space-y-1">
                        <p className="font-semibold">Conflicting Evidence</p>
                        {conflicts.map((cf, i) => (
                          <p key={i}>{itemText(cf)}</p>
                        ))}
                      </div>
                    )}

                    {risks.length > 0 && (
                      <div>
                        <p className="text-[11px] font-semibold text-amber-900">
                          Inferred Delivery Risks
                        </p>
                        <ul className="mt-1 list-disc space-y-1 pl-4 text-xs text-stone-800">
                          {risks.map((r, i) => (
                            <li key={i}>{r}</li>
                          ))}
                        </ul>
                      </div>
                    )}

                    {actions.length > 0 && (
                      <div>
                        <p className="text-[11px] font-semibold text-emerald-900">
                          Proposed Human Actions (No Auto-Writeback)
                        </p>
                        <ul className="mt-1 list-disc space-y-1 pl-4 text-xs text-stone-800">
                          {actions.map((a, i) => (
                            <li key={i}>{a}</li>
                          ))}
                        </ul>
                      </div>
                    )}
                  </div>
                </div>

                {/* Historical Timeline */}
                {timeline.length > 0 && (
                  <div className="border-t border-stone-100 pt-3">
                    <p className="mb-2 text-xs font-semibold uppercase tracking-wide text-stone-500">
                      Historical Timeline
                    </p>
                    <ul className="space-y-1.5 text-xs text-stone-700">
                      {timeline.map((ev, i) => (
                        <li key={i} className="flex flex-wrap items-center gap-2">
                          {typeof ev === "object" && ev.time && (
                            <span className="font-mono text-[11px] text-stone-500">
                              {formatTimestamp(ev.time)}
                            </span>
                          )}
                          <span>{itemText(ev)}</span>
                        </li>
                      ))}
                    </ul>
                  </div>
                )}

                {/* Supporting Citations */}
                {ep.evidence.length > 0 && (
                  <div className="border-t border-stone-100 pt-3">
                    <p className="mb-2 text-xs font-semibold uppercase tracking-wide text-stone-500">
                      Supporting Evidence ({ep.evidence.length})
                    </p>
                    <div className="flex flex-wrap gap-2">
                      {ep.evidence.map((ev, idx) => (
                        <button
                          key={`${ev.record_id}-${ev.role}-${idx}`}
                          type="button"
                          onClick={() => onOpenEvidence(ev.record_id)}
                          className="inline-flex items-center gap-2 rounded-md border border-stone-200 bg-white px-2.5 py-1.5 text-xs hover:border-emerald-700/40 hover:bg-emerald-50/50"
                        >
                          <SourceBadge sourceType={ev.source_type} />
                          <span className="max-w-[200px] truncate text-stone-800">
                            {ev.title ?? `${ev.role} evidence`}
                          </span>
                          <ExternalLink className="h-3 w-3 text-stone-400" />
                        </button>
                      ))}
                    </div>
                  </div>
                )}

                <div className="flex items-center gap-1.5 text-[11px] text-stone-500">
                  <ShieldAlert className="h-3.5 w-3.5" />
                  <span>
                    Read-only synthesis · Recomputed {formatTimestamp(ep.recomputed_at)}
                  </span>
                </div>
              </article>
            );
          })}
        </div>
      )}
    </div>
  );
}
