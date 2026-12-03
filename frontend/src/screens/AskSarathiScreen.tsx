import { useEffect, useRef, useState } from "react";
import {
  AlertCircle,
  Check,
  CheckCircle2,
  Circle,
  Copy,
  Loader2,
  SearchCode,
  Send,
  ShieldAlert,
  Square,
} from "lucide-react";
import {
  ApiError,
  pollQuery,
  submitQuery,
  type OverviewOut,
  type QueryPollOut,
  type QueryResponseOut,
  type SourceType,
} from "../api/client";
import { formatTimestamp } from "../utils/sanitize";
import { SourceBadge } from "../components/SourceBadge";

const SUGGESTED_QUESTIONS: Array<{
  label: string;
  question: string;
  sources: SourceType[];
}> = [
  {
    label: "Cross-source: PAY-104 Friday release risk",
    question:
      "Why is PAY-104's Friday release at risk even though Jira says In Progress?",
    sources: [],
  },
  {
    label: "GitHub only: QA acceptance conditions",
    question: "What are the QA acceptance conditions in the release policy?",
    sources: ["github"],
  },
  {
    label: "Teams only: Aarav commitment & Priya blocker",
    question: "What did Aarav commit to in Teams and what blocker did Priya report?",
    sources: ["teams"],
  },
  {
    label: "Jira only: PAY-104 assignee & status changes",
    question: "What changed in PAY-104 assignee and status?",
    sources: ["jira"],
  },
  {
    label: "Exact Jira lookup (bypasses LLM): PAY-104",
    question: "What is the current status of PAY-104?",
    sources: ["jira"],
  },
  {
    label: "Abstention check: Production approval",
    question: "Who approved the production release for PAY-104?",
    sources: [],
  },
];

const PIPELINE_STAGES: Array<{ id: string; label: string }> = [
  { id: "routing", label: "Routing" },
  { id: "retrieving", label: "Retrieving" },
  { id: "reranking", label: "Reranking" },
  { id: "generating", label: "Generating" },
  { id: "validating", label: "Validating" },
  { id: "completed", label: "Completed" },
];

function stageIndex(stage: string): number {
  const idx = PIPELINE_STAGES.findIndex((s) => s.id === stage);
  return idx >= 0 ? idx : 0;
}

interface AskSarathiScreenProps {
  token: string;
  workspaceId: string;
  overview: OverviewOut | null;
  lastResult: QueryResponseOut | null;
  onResult: (question: string, res: QueryResponseOut) => void;
  onOpenEvidence: (recordId: string) => void;
  onOpenInspector: () => void;
  onAuthExpired: () => void;
}

export function AskSarathiScreen({
  token,
  workspaceId,
  overview,
  lastResult,
  onResult,
  onOpenEvidence,
  onOpenInspector,
  onAuthExpired,
}: AskSarathiScreenProps) {
  const [question, setQuestion] = useState(
    "Why is PAY-104's Friday release at risk even though Jira says In Progress?"
  );
  const [selectedSources, setSelectedSources] = useState<SourceType[]>([]);
  const [activeStage, setActiveStage] = useState<string>(
    lastResult ? "completed" : ""
  );
  const [running, setRunning] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [copied, setCopied] = useState(false);
  const abortRef = useRef<AbortController | null>(null);
  const runIdRef = useRef(0);

  useEffect(() => {
    return () => {
      abortRef.current?.abort();
    };
  }, []);

  const toggleSource = (src: SourceType) => {
    setSelectedSources((prev) =>
      prev.includes(src) ? prev.filter((s) => s !== src) : [...prev, src]
    );
  };

  const handleCancel = () => {
    runIdRef.current += 1;
    abortRef.current?.abort();
    setRunning(false);
    setActiveStage("");
  };

  const handleSubmit = async (e?: React.FormEvent) => {
    e?.preventDefault();
    const trimmed = question.trim();
    if (!trimmed) return;

    abortRef.current?.abort();
    const controller = new AbortController();
    abortRef.current = controller;
    const myRunId = ++runIdRef.current;

    setRunning(true);
    setError(null);
    setActiveStage("routing");

    try {
      const initial = await submitQuery(
        token,
        {
          workspace_id: workspaceId,
          question: trimmed,
          source_types: selectedSources.length > 0 ? selectedSources : null,
          include_debug: true,
          async_mode: true,
        },
        controller.signal
      );

      if (myRunId !== runIdRef.current) return;

      if ("completed" in initial) {
        let pollState: QueryPollOut = initial;
        setActiveStage(pollState.stage || "routing");

        while (!pollState.completed) {
          await new Promise<void>((resolve, reject) => {
            const t = window.setTimeout(resolve, 300);
            controller.signal.addEventListener(
              "abort",
              () => {
                window.clearTimeout(t);
                reject(new DOMException("Aborted", "AbortError"));
              },
              { once: true }
            );
          });
          if (myRunId !== runIdRef.current) return;
          pollState = await pollQuery(
            token,
            pollState.query_id,
            workspaceId,
            controller.signal
          );
          if (myRunId !== runIdRef.current) return;
          setActiveStage(pollState.stage || "completed");
        }

        if (pollState.result) {
          setActiveStage("completed");
          onResult(trimmed, pollState.result);
        }
      } else {
        setActiveStage("completed");
        onResult(trimmed, initial);
      }
    } catch (err) {
      if (err instanceof DOMException && err.name === "AbortError") {
        return;
      }
      if (err instanceof ApiError && err.status === 401) {
        onAuthExpired();
      }
      setActiveStage("");
      setError(
        err instanceof Error ? err.message : "Query execution failed unexpectedly."
      );
    } finally {
      if (myRunId === runIdRef.current) {
        setRunning(false);
      }
    }
  };

  const handleCopy = async () => {
    if (!lastResult) return;
    const lines = [
      ...lastResult.claims.map((c) => `[${c.kind}] ${c.text} (${c.evidence_ids.join(", ")})`),
      ...(lastResult.limitations.length > 0
        ? ["Limitations:", ...lastResult.limitations.map((l) => `- ${l}`)]
        : []),
    ];
    await navigator.clipboard.writeText(lines.join("\n"));
    setCopied(true);
    window.setTimeout(() => setCopied(false), 1800);
  };

  const facts = lastResult?.claims.filter((c) => c.kind === "fact") ?? [];
  const reported = lastResult?.claims.filter((c) => c.kind === "reported") ?? [];
  const inferences = lastResult?.claims.filter((c) => c.kind === "inference") ?? [];
  const actions = lastResult?.proposed_actions ?? [];
  const citationById = new Map(
    (lastResult?.citations ?? []).map((c) => [c.id, c])
  );

  const currentStageIdx = stageIndex(activeStage || (lastResult ? "completed" : ""));

  return (
    <div className="space-y-5">
      <div>
        <h1 className="text-2xl font-semibold tracking-tight text-stone-900">
          Ask Sarathi
        </h1>
        <p className="mt-1 text-sm text-stone-600">
          Understand delivery risks across your connected synthetic sources.
        </p>
      </div>

      {/* Source count pills */}
      <div className="grid gap-3 sm:grid-cols-3">
        <div className="rounded-lg border border-stone-200 bg-white px-4 py-3">
          <div className="flex items-center gap-2 text-xs font-semibold text-stone-900">
            <span className="h-2 w-2 rounded-full bg-emerald-700" />
            GitHub
          </div>
          <p className="mt-1 text-xs text-stone-600">
            {overview ? `${overview.source_counts.github} documents` : "Loading..."}
          </p>
        </div>
        <div className="rounded-lg border border-stone-200 bg-white px-4 py-3">
          <div className="flex items-center gap-2 text-xs font-semibold text-stone-900">
            <span className="h-2 w-2 rounded-full bg-emerald-700" />
            Teams
          </div>
          <p className="mt-1 text-xs text-stone-600">
            {overview
              ? `${overview.source_counts.teams_conversations} conversations · ${overview.source_counts.teams_messages} chunks`
              : "Loading..."}
          </p>
        </div>
        <div className="rounded-lg border border-stone-200 bg-white px-4 py-3">
          <div className="flex items-center gap-2 text-xs font-semibold text-stone-900">
            <span className="h-2 w-2 rounded-full bg-emerald-700" />
            Jira
          </div>
          <p className="mt-1 text-xs text-stone-600">
            {overview ? `${overview.source_counts.jira} issues` : "Loading..."}
          </p>
        </div>
      </div>

      <div className="grid gap-5 lg:grid-cols-3">
        {/* Left 2 cols: Question + Answer */}
        <div className="space-y-4 lg:col-span-2">
          {/* Suggested questions */}
          <div className="rounded-lg border border-stone-200 bg-white p-4">
            <p className="mb-2 text-xs font-semibold uppercase tracking-wide text-stone-500">
              Approved Synthetic Demo Questions
            </p>
            <div className="flex flex-wrap gap-2">
              {SUGGESTED_QUESTIONS.map((sq) => (
                <button
                  key={sq.label}
                  type="button"
                  onClick={() => {
                    setQuestion(sq.question);
                    setSelectedSources(sq.sources);
                  }}
                  className="rounded-md border border-stone-200 bg-stone-50 px-2.5 py-1 text-xs font-medium text-stone-700 hover:border-emerald-700/40 hover:bg-emerald-50 hover:text-emerald-950 focus:outline-none focus:ring-2 focus:ring-emerald-700"
                >
                  {sq.label}
                </button>
              ))}
            </div>
          </div>

          {/* Question form */}
          <form
            onSubmit={(e) => void handleSubmit(e)}
            className="rounded-lg border border-stone-200 bg-white p-4 space-y-3"
          >
            <div className="flex flex-wrap items-center justify-between gap-2">
              <span className="text-xs font-medium text-stone-600">
                Source filter (optional):
              </span>
              <div className="flex flex-wrap items-center gap-2">
                {(["github", "teams", "jira"] as SourceType[]).map((src) => {
                  const active = selectedSources.includes(src);
                  return (
                    <button
                      key={src}
                      type="button"
                      onClick={() => toggleSource(src)}
                      aria-pressed={active}
                      className={`rounded-md border px-2.5 py-1 text-xs font-medium capitalize transition-colors ${
                        active
                          ? "border-emerald-800 bg-emerald-900 text-white"
                          : "border-stone-300 bg-white text-stone-700 hover:bg-stone-50"
                      }`}
                    >
                      {src}
                    </button>
                  );
                })}
              </div>
            </div>

            <div className="flex gap-2">
              <label htmlFor="ask-question-input" className="sr-only">
                Ask Sarathi a question
              </label>
              <input
                id="ask-question-input"
                type="text"
                value={question}
                onChange={(e) => setQuestion(e.target.value)}
                placeholder="Ask about a commitment, blocker or delivery risk..."
                maxLength={500}
                className="min-w-0 flex-1 rounded-md border border-stone-300 bg-[#faf9f5] px-3 py-2 text-sm text-stone-900 placeholder:text-stone-400 focus:border-emerald-700 focus:bg-white focus:outline-none focus:ring-2 focus:ring-emerald-700/20"
              />
              {running ? (
                <button
                  type="button"
                  onClick={handleCancel}
                  className="inline-flex items-center gap-1.5 rounded-md border border-red-300 bg-red-50 px-3.5 py-2 text-xs font-semibold text-red-800 hover:bg-red-100"
                >
                  <Square className="h-3.5 w-3.5" />
                  Cancel
                </button>
              ) : (
                <button
                  type="submit"
                  disabled={!question.trim()}
                  aria-label="Submit question"
                  className="inline-flex items-center gap-1.5 rounded-md bg-[#122b23] px-4 py-2 text-xs font-semibold text-white hover:bg-emerald-900 disabled:opacity-50 focus:outline-none focus:ring-2 focus:ring-emerald-700"
                >
                  <Send className="h-3.5 w-3.5" />
                  Ask
                </button>
              )}
            </div>

            <p className="text-[11px] text-stone-500">
              Synthetic-only provenance guard active: confidential or live company
              queries are blocked server-side before any Gemini API call.
            </p>
          </form>

          {error && (
            <div
              role="alert"
              className="flex items-start gap-2.5 rounded-lg border border-red-200 bg-red-50 p-4 text-sm text-red-900"
            >
              <AlertCircle className="mt-0.5 h-4 w-4 shrink-0 text-red-700" />
              <div>
                <p className="font-medium">Request failed</p>
                <p className="mt-0.5 text-xs">{error}</p>
              </div>
            </div>
          )}

          {/* Grounded answer card */}
          {lastResult && !running && (
            <div className="rounded-lg border border-stone-200 bg-white p-5 space-y-4">
              <div className="flex flex-wrap items-center justify-between gap-2 border-b border-stone-100 pb-3">
                <div className="flex flex-wrap items-center gap-2">
                  <span
                    className={`rounded-full px-2.5 py-0.5 text-xs font-medium ${
                      lastResult.status === "answered"
                        ? "bg-emerald-50 text-emerald-900 border border-emerald-200"
                        : lastResult.status === "insufficient_evidence"
                        ? "bg-amber-50 text-amber-900 border border-amber-200"
                        : "bg-red-50 text-red-900 border border-red-200"
                    }`}
                  >
                    {lastResult.status.replace(/_/g, " ")}
                  </span>
                  {lastResult.route === "exact_jira_lookup" && (
                    <span className="rounded-full border border-stone-200 bg-stone-100 px-2.5 py-0.5 text-xs font-medium text-stone-700">
                      Exact SQL Lookup (LLM bypassed)
                    </span>
                  )}
                  {lastResult.generation?.model &&
                    lastResult.route !== "exact_jira_lookup" && (
                    <span className="text-xs font-mono text-stone-500">
                      {lastResult.generation.provider}:{lastResult.generation.model}
                    </span>
                  )}
                </div>

                <div className="flex items-center gap-2">
                  <button
                    type="button"
                    onClick={() => void handleCopy()}
                    className="inline-flex items-center gap-1 rounded border border-stone-200 bg-white px-2.5 py-1 text-xs font-medium text-stone-700 hover:bg-stone-50"
                  >
                    {copied ? (
                      <>
                        <Check className="h-3.5 w-3.5 text-emerald-700" />
                        Copied
                      </>
                    ) : (
                      <>
                        <Copy className="h-3.5 w-3.5" />
                        Copy
                      </>
                    )}
                  </button>
                  <button
                    type="button"
                    onClick={onOpenInspector}
                    className="inline-flex items-center gap-1 rounded border border-emerald-800/30 bg-emerald-50 px-2.5 py-1 text-xs font-medium text-emerald-900 hover:bg-emerald-100"
                  >
                    <SearchCode className="h-3.5 w-3.5" />
                    Retrieval Inspector
                  </button>
                </div>
              </div>

              {(lastResult.status === "blocked_provenance" ||
                lastResult.status === "evidence_changed" ||
                lastResult.status === "quota_exhausted" ||
                lastResult.status === "provider_unavailable" ||
                lastResult.status === "generation_failed") && (
                <div
                  role="alert"
                  className="flex items-start gap-2 rounded-md border border-amber-200 bg-amber-50 p-3 text-xs text-amber-950"
                >
                  <ShieldAlert className="mt-0.5 h-4 w-4 shrink-0 text-amber-700" />
                  <div>
                    <p className="font-semibold">
                      {lastResult.status.replace(/_/g, " ")}
                    </p>
                    {lastResult.limitations.map((lim, i) => (
                      <p key={i} className="mt-1">
                        {lim}
                      </p>
                    ))}
                  </div>
                </div>
              )}

              {[
                { title: "Recorded Facts", items: facts },
                { title: "Reported Statements", items: reported },
                { title: "Inferred Delivery Risks", items: inferences },
              ].map(
                (group) =>
                  group.items.length > 0 && (
                    <div key={group.title} className="space-y-2">
                      <h3 className="text-xs font-semibold uppercase tracking-wide text-stone-500">
                        {group.title}
                      </h3>
                      <ul className="space-y-2">
                        {group.items.map((claim, idx) => (
                          <li
                            key={idx}
                            className="rounded-md border border-stone-100 bg-[#faf9f5] px-3 py-2 text-sm text-stone-800"
                          >
                            <span>{claim.text}</span>
                            {claim.evidence_ids.length > 0 && (
                              <span className="ml-2 inline-flex flex-wrap gap-1 align-middle">
                                {claim.evidence_ids.map((eid) => {
                                  const cit = citationById.get(eid);
                                  if (!cit) return null;
                                  return (
                                    <button
                                      key={eid}
                                      type="button"
                                      onClick={() => onOpenEvidence(cit.record_id)}
                                      className="inline-flex items-center gap-1 rounded border border-emerald-800/25 bg-emerald-900/10 px-1.5 py-0.5 text-[11px] font-semibold text-emerald-950 hover:bg-emerald-900/20 focus:outline-none focus:ring-2 focus:ring-emerald-700"
                                    >
                                      {eid}
                                    </button>
                                  );
                                })}
                              </span>
                            )}
                          </li>
                        ))}
                      </ul>
                    </div>
                  )
              )}

              {actions.length > 0 && (
                <div className="space-y-1.5">
                  <h3 className="text-xs font-semibold uppercase tracking-wide text-stone-500">
                    Proposed Human Actions (Advisory Only)
                  </h3>
                  <ul className="list-disc space-y-1 pl-5 text-xs text-stone-700">
                    {actions.map((act, idx) => (
                      <li key={idx}>{act}</li>
                    ))}
                  </ul>
                </div>
              )}

              {lastResult.limitations.length > 0 &&
                (lastResult.status === "answered" ||
                  lastResult.status === "insufficient_evidence") && (
                  <div className="rounded-md border border-stone-200 bg-stone-50 p-3 text-xs text-stone-700">
                    <span className="font-semibold">Limitations: </span>
                    {lastResult.limitations.join(" ")}
                  </div>
                )}

              {lastResult.citations.length > 0 && (
                <div className="space-y-2 border-t border-stone-100 pt-3">
                  <h3 className="text-xs font-semibold uppercase tracking-wide text-stone-500">
                    {lastResult.citations.length} Source Citations · Click to verify
                  </h3>
                  <div className="flex flex-wrap gap-2">
                    {lastResult.citations.map((cit) => (
                      <button
                        key={cit.id}
                        type="button"
                        onClick={() => onOpenEvidence(cit.record_id)}
                        className="inline-flex items-center gap-2 rounded-md border border-stone-200 bg-white px-2.5 py-1.5 text-left text-xs hover:border-emerald-700/40 hover:bg-emerald-50/50 focus:outline-none focus:ring-2 focus:ring-emerald-700"
                      >
                        <span className="font-mono font-semibold text-emerald-900">
                          {cit.id}
                        </span>
                        <SourceBadge sourceType={cit.source_type} />
                        <span className="max-w-[200px] truncate text-stone-700">
                          {cit.title}
                        </span>
                      </button>
                    ))}
                  </div>
                </div>
              )}

              <div className="flex flex-wrap items-center justify-between gap-2 border-t border-stone-100 pt-2 text-[11px] text-stone-500">
                <span>
                  Freshness: {lastResult.freshness?.mode ?? "fixture"} · as of{" "}
                  {formatTimestamp(lastResult.freshness?.as_of)}
                </span>
                <span>
                  End-to-end:{" "}
                  {lastResult.timings_ms?.total_ms !== undefined
                    ? `${(lastResult.timings_ms.total_ms / 1000).toFixed(2)} s`
                    : "—"}
                </span>
              </div>
            </div>
          )}
        </div>

        {/* Right col: Live Retrieval Pipeline stages */}
        <aside className="rounded-lg border border-stone-200 bg-white p-5 h-fit space-y-4">
          <h2 className="text-sm font-semibold text-stone-900">
            Retrieval pipeline
          </h2>
          <ol className="space-y-3" aria-label="Backend query pipeline stages">
            {PIPELINE_STAGES.map((st, idx) => {
              const hasStarted = Boolean(activeStage);
              const isDone =
                hasStarted &&
                (!running || idx < currentStageIdx || activeStage === "completed");
              const isActive = running && idx === currentStageIdx;

              return (
                <li key={st.id} className="flex items-center gap-2.5 text-xs">
                  {isActive ? (
                    <Loader2 className="h-4 w-4 animate-spin text-emerald-800" />
                  ) : isDone ? (
                    <CheckCircle2 className="h-4 w-4 text-emerald-700" />
                  ) : (
                    <Circle className="h-4 w-4 text-stone-300" />
                  )}
                  <span
                    className={
                      isActive || isDone
                        ? "font-medium text-stone-900"
                        : "text-stone-400"
                    }
                  >
                    {st.label}
                  </span>
                </li>
              );
            })}
          </ol>

          <div className="border-t border-stone-100 pt-3 text-xs text-stone-600 space-y-1">
            <div>
              Response time:{" "}
              <span className="font-semibold text-emerald-900">
                {lastResult?.timings_ms?.total_ms !== undefined
                  ? `${(lastResult.timings_ms.total_ms / 1000).toFixed(2)} s`
                  : "—"}
              </span>
            </div>
            {lastResult?.timings_ms?.generation_ms !== undefined && (
              <div className="text-[11px] text-stone-500">
                Generation: {(lastResult.timings_ms.generation_ms / 1000).toFixed(2)} s
              </div>
            )}
          </div>
        </aside>
      </div>
    </div>
  );
}
