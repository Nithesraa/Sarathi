import { useEffect, useRef, useState } from "react";
import {
  AlertCircle,
  ExternalLink,
  Link2,
  Loader2,
  ShieldAlert,
  User,
  X,
} from "lucide-react";
import { ApiError, fetchEvidence, type EvidenceOut } from "../api/client";
import { formatTimestamp, sanitizeExternalUrl } from "../utils/sanitize";
import { SourceBadge } from "./SourceBadge";

interface EvidenceDrawerProps {
  recordId: string | null;
  workspaceId: string;
  token: string | null;
  onClose: () => void;
  onAuthExpired?: () => void;
}

export function EvidenceDrawer({
  recordId,
  workspaceId,
  token,
  onClose,
  onAuthExpired,
}: EvidenceDrawerProps) {
  const [evidence, setEvidence] = useState<EvidenceOut | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const closeBtnRef = useRef<HTMLButtonElement | null>(null);

  useEffect(() => {
    if (!recordId) {
      setEvidence(null);
      setError(null);
      return;
    }
    closeBtnRef.current?.focus();
    const handleKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") onClose();
    };
    window.addEventListener("keydown", handleKey);
    return () => window.removeEventListener("keydown", handleKey);
  }, [recordId, onClose]);

  useEffect(() => {
    if (!recordId || !token || !workspaceId) return;
    let cancelled = false;
    setLoading(true);
    setError(null);
    setEvidence(null);

    fetchEvidence(token, recordId, workspaceId)
      .then((res) => {
        if (!cancelled) setEvidence(res);
      })
      .catch((err) => {
        if (cancelled) return;
        if (err instanceof ApiError && err.status === 401) {
          onAuthExpired?.();
        }
        setError(
          err instanceof Error
            ? err.message
            : "Unable to verify and load authorized evidence."
        );
      })
      .finally(() => {
        if (!cancelled) setLoading(false);
      });

    return () => {
      cancelled = true;
    };
  }, [recordId, workspaceId, token, onAuthExpired]);

  if (!recordId) return null;

  const safeUrl = sanitizeExternalUrl(evidence?.origin_url);
  const loc = evidence?.source_locator ?? {};

  return (
    <div
      className="fixed inset-0 z-50 flex justify-end bg-stone-950/40"
      role="presentation"
      onClick={(e) => {
        if (e.target === e.currentTarget) onClose();
      }}
    >
      <aside
        role="dialog"
        aria-modal="true"
        aria-label="Evidence details"
        className="flex h-full w-full max-w-xl flex-col border-l border-stone-200 bg-[#faf9f5] text-stone-900 shadow-lg"
      >
        <div className="flex items-center justify-between border-b border-stone-200 bg-white px-5 py-4">
          <div className="flex items-center gap-2.5">
            {evidence && <SourceBadge sourceType={evidence.source_type} />}
            <h2 className="text-sm font-semibold text-stone-900">
              Authorized Source Evidence
            </h2>
          </div>
          <button
            ref={closeBtnRef}
            type="button"
            onClick={onClose}
            aria-label="Close evidence drawer"
            className="rounded-md p-1.5 text-stone-500 hover:bg-stone-100 hover:text-stone-900 focus:outline-none focus:ring-2 focus:ring-emerald-700"
          >
            <X className="h-4 w-4" />
          </button>
        </div>

        <div className="flex-1 overflow-y-auto p-5 space-y-4">
          {loading && (
            <div
              role="status"
              className="flex items-center gap-2 rounded-lg border border-stone-200 bg-white p-4 text-sm text-stone-600"
            >
              <Loader2 className="h-4 w-4 animate-spin text-emerald-800" />
              <span>Revalidating authorization and loading active revision...</span>
            </div>
          )}

          {error && (
            <div
              role="alert"
              className="flex items-start gap-2.5 rounded-lg border border-red-200 bg-red-50 p-4 text-sm text-red-900"
            >
              <ShieldAlert className="mt-0.5 h-4 w-4 shrink-0 text-red-700" />
              <div>
                <p className="font-medium">Evidence unavailable</p>
                <p className="mt-1 text-xs text-red-800">{error}</p>
              </div>
            </div>
          )}

          {evidence && (
            <>
              <div className="rounded-lg border border-stone-200 bg-white p-4 space-y-3">
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <span className="text-xs font-mono text-stone-500">
                    {evidence.project_key} · {evidence.external_id}
                  </span>
                  <span className="rounded-full border border-emerald-200 bg-emerald-50 px-2.5 py-0.5 text-[11px] font-medium text-emerald-900">
                    {evidence.is_synthetic ? "Synthetic fixture" : "Live record"} · Rev{" "}
                    {evidence.revision_number}
                  </span>
                </div>

                <h3 className="text-base font-semibold text-stone-900">
                  {evidence.title}
                </h3>

                <dl className="grid grid-cols-1 gap-2 border-t border-stone-100 pt-3 text-xs sm:grid-cols-2">
                  <div className="flex items-center gap-1.5 text-stone-600">
                    <User className="h-3.5 w-3.5 text-stone-400" />
                    <dt className="font-medium">Author:</dt>
                    <dd>{evidence.author ?? "Not recorded"}</dd>
                  </div>
                  <div className="text-stone-600">
                    <dt className="inline font-medium">Event time: </dt>
                    <dd className="inline">{formatTimestamp(evidence.event_time)}</dd>
                  </div>
                  <div className="text-stone-600">
                    <dt className="inline font-medium">Ingested: </dt>
                    <dd className="inline">{formatTimestamp(evidence.ingested_at)}</dd>
                  </div>
                  <div className="text-stone-600">
                    <dt className="inline font-medium">Hash: </dt>
                    <dd className="inline font-mono">
                      {evidence.content_hash.slice(0, 12)}
                    </dd>
                  </div>
                </dl>

                {Object.keys(loc).length > 0 && (
                  <div className="rounded border border-stone-200 bg-stone-50 px-3 py-2 text-xs text-stone-700 space-y-1">
                    {typeof loc.repository === "string" && (
                      <div>
                        <span className="font-medium">Repository:</span> {loc.repository}
                      </div>
                    )}
                    {typeof loc.path === "string" && (
                      <div>
                        <span className="font-medium">File path:</span>{" "}
                        <span className="font-mono">{loc.path}</span>
                      </div>
                    )}
                    {typeof loc.line_start === "number" && (
                      <div>
                        <span className="font-medium">Lines:</span> {loc.line_start}
                        {typeof loc.line_end === "number" ? `–${loc.line_end}` : ""}
                      </div>
                    )}
                    {typeof loc.conversation_id === "string" && (
                      <div>
                        <span className="font-medium">Conversation ID:</span>{" "}
                        <span className="font-mono">{loc.conversation_id}</span>
                      </div>
                    )}
                    {typeof loc.channel === "string" && (
                      <div>
                        <span className="font-medium">Channel:</span> {loc.channel}
                      </div>
                    )}
                    {typeof loc.issue_key === "string" && (
                      <div>
                        <span className="font-medium">Jira issue:</span> {loc.issue_key}
                      </div>
                    )}
                  </div>
                )}

                <div className="pt-1">
                  {safeUrl ? (
                    <a
                      href={safeUrl}
                      target="_blank"
                      rel="noopener noreferrer"
                      className="inline-flex items-center gap-1.5 text-xs font-medium text-emerald-800 hover:underline focus:outline-none focus:ring-2 focus:ring-emerald-700"
                    >
                      <ExternalLink className="h-3.5 w-3.5" />
                      Open source reference
                    </a>
                  ) : (
                    <div className="inline-flex items-center gap-1.5 text-xs text-stone-500">
                      <Link2 className="h-3.5 w-3.5" />
                      <span>
                        Internal fixture reference:{" "}
                        <code className="font-mono text-stone-700">
                          sarathi://evidence/{evidence.record_id}
                        </code>
                      </span>
                    </div>
                  )}
                </div>
              </div>

              <div className="rounded-lg border border-stone-200 bg-white p-4">
                <h4 className="mb-2 text-xs font-semibold uppercase tracking-wide text-stone-500">
                  Normalized Active Source Excerpt
                </h4>
                <pre className="whitespace-pre-wrap break-words font-sans text-xs leading-relaxed text-stone-800">
                  {evidence.normalized_text}
                </pre>
              </div>

              <div className="flex items-start gap-2 rounded-md border border-stone-200 bg-stone-50 px-3 py-2 text-[11px] text-stone-600">
                <AlertCircle className="mt-0.5 h-3.5 w-3.5 shrink-0 text-stone-400" />
                <span>
                  Source text is rendered as plain text only (no HTML/script execution)
                  and re-authorized against PostgreSQL Row-Level Security on every open.
                </span>
              </div>
            </>
          )}
        </div>
      </aside>
    </div>
  );
}
