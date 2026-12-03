import { useCallback, useEffect, useState } from "react";
import {
  AlertCircle,
  Compass,
  Loader2,
  RefreshCw,
  ShieldCheck,
} from "lucide-react";
import {
  ApiError,
  createDemoSession,
  fetchOverview,
  fetchReadiness,
  type OverviewOut,
  type QueryResponseOut,
  type ReadinessResponse,
  type WorkspaceOut,
} from "./api/client";
import { AppShell, type NavTab } from "./components/AppShell";
import { EvidenceDrawer } from "./components/EvidenceDrawer";
import { AskSarathiScreen } from "./screens/AskSarathiScreen";
import { ChunkExplorerScreen } from "./screens/ChunkExplorerScreen";
import { DataSourcesScreen } from "./screens/DataSourcesScreen";
import { DeliveryEpisodesScreen } from "./screens/DeliveryEpisodesScreen";
import { OverviewScreen } from "./screens/OverviewScreen";
import { RetrievalInspectorScreen } from "./screens/RetrievalInspectorScreen";

const DEMO_PRINCIPALS = [
  {
    username: "demo-analyst",
    label: "Demo Analyst",
    description: "Authorized for Payment Gateway v2 workspace (demo-payment)",
  },
  {
    username: "demo-restricted",
    label: "Restricted Security Reader",
    description: "Authorized only for Security & Compliance workspace (demo-restricted)",
  },
];

export default function App() {
  const [readiness, setReadiness] = useState<ReadinessResponse | null>(null);
  const [backendError, setBackendError] = useState<string | null>(null);

  const [token, setToken] = useState<string | null>(null);
  const [username, setUsername] = useState<string | null>(null);
  const [workspaces, setWorkspaces] = useState<WorkspaceOut[]>([]);
  const [activeWorkspaceId, setActiveWorkspaceId] = useState<string>("");

  const [authLoading, setAuthLoading] = useState(false);
  const [authError, setAuthError] = useState<string | null>(null);

  const [activeTab, setActiveTab] = useState<NavTab>("overview");
  const [overview, setOverview] = useState<OverviewOut | null>(null);

  const [lastQuestion, setLastQuestion] = useState<string | null>(null);
  const [lastQueryResult, setLastQueryResult] = useState<QueryResponseOut | null>(
    null
  );
  const [evidenceRecordId, setEvidenceRecordId] = useState<string | null>(null);

  const loadReadiness = useCallback(async () => {
    try {
      const res = await fetchReadiness();
      setReadiness(res);
      setBackendError(null);
    } catch (err) {
      setReadiness(null);
      setBackendError(
        err instanceof Error ? err.message : "Backend service unreachable"
      );
    }
  }, []);

  useEffect(() => {
    void loadReadiness();
  }, [loadReadiness]);

  const refreshOverview = useCallback(async () => {
    if (!token || !activeWorkspaceId) return;
    try {
      const ov = await fetchOverview(token, activeWorkspaceId);
      setOverview(ov);
    } catch (err) {
      if (err instanceof ApiError && err.status === 401) {
        setToken(null);
        setUsername(null);
        setWorkspaces([]);
        setActiveWorkspaceId("");
      }
    }
  }, [token, activeWorkspaceId]);

  useEffect(() => {
    void refreshOverview();
  }, [refreshOverview]);

  const clearCachedWorkspaceData = useCallback(() => {
    setOverview(null);
    setLastQuestion(null);
    setLastQueryResult(null);
    setEvidenceRecordId(null);
  }, []);

  const handleLogin = async (principalName: string) => {
    setAuthLoading(true);
    setAuthError(null);
    clearCachedWorkspaceData();
    try {
      const session = await createDemoSession(principalName);
      setToken(session.token);
      setUsername(session.username);
      setWorkspaces(session.workspaces);
      setActiveWorkspaceId(session.workspaces[0]?.id ?? "");
      setActiveTab("overview");
    } catch (err) {
      setAuthError(
        err instanceof Error ? err.message : "Unable to start demo session"
      );
    } finally {
      setAuthLoading(false);
    }
  };

  const handleLogout = useCallback(() => {
    clearCachedWorkspaceData();
    setToken(null);
    setUsername(null);
    setWorkspaces([]);
    setActiveWorkspaceId("");
  }, [clearCachedWorkspaceData]);

  const handleSelectWorkspace = useCallback(
    (wsId: string) => {
      if (wsId === activeWorkspaceId) return;
      clearCachedWorkspaceData();
      setActiveWorkspaceId(wsId);
    },
    [activeWorkspaceId, clearCachedWorkspaceData]
  );

  // Unauthenticated view
  if (!token || !activeWorkspaceId) {
    return (
      <div className="flex min-h-screen flex-col items-center justify-center bg-[#f7f6f2] px-4 py-10 text-stone-900">
        <div className="w-full max-w-md rounded-xl border border-stone-200 bg-white p-6 space-y-5">
          <div className="flex items-center gap-3">
            <div className="flex h-10 w-10 items-center justify-center rounded-full bg-[#122b23] text-emerald-200">
              <Compass className="h-5 w-5" aria-hidden="true" />
            </div>
            <div>
              <h1 className="text-xl font-semibold tracking-tight text-stone-900">
                Sarathi
              </h1>
              <p className="text-xs text-stone-500">
                Delivery Intelligence · Synthetic Demo Environment
              </p>
            </div>
          </div>

          <div className="flex items-center justify-between rounded-md border border-stone-200 bg-[#faf9f5] px-3 py-2 text-xs">
            <div className="flex items-center gap-2">
              <span
                className={`h-2 w-2 rounded-full ${
                  (readiness?.status === "ready" || readiness?.status === "ok") &&
                  !backendError
                    ? "bg-emerald-700"
                    : "bg-amber-500"
                }`}
              />
              <span className="font-medium text-stone-700">
                {backendError
                  ? "Backend unavailable"
                  : readiness?.status === "ready" || readiness?.status === "ok"
                  ? `Backend ready (${readiness.llm.model})`
                  : "Checking backend..."}
              </span>
            </div>
            <button
              type="button"
              onClick={() => void loadReadiness()}
              aria-label="Retry backend health check"
              className="text-stone-500 hover:text-stone-900"
            >
              <RefreshCw className="h-3.5 w-3.5" />
            </button>
          </div>

          {backendError && (
            <div
              role="alert"
              className="flex items-start gap-2 rounded-md border border-red-200 bg-red-50 p-3 text-xs text-red-900"
            >
              <AlertCircle className="mt-0.5 h-4 w-4 shrink-0 text-red-700" />
              <span>{backendError}</span>
            </div>
          )}

          {authError && (
            <div
              role="alert"
              className="flex items-start gap-2 rounded-md border border-red-200 bg-red-50 p-3 text-xs text-red-900"
            >
              <AlertCircle className="mt-0.5 h-4 w-4 shrink-0 text-red-700" />
              <span>{authError}</span>
            </div>
          )}

          <div className="space-y-2.5">
            <p className="text-xs font-semibold uppercase tracking-wide text-stone-500">
              Select Demo Principal
            </p>
            {DEMO_PRINCIPALS.map((p) => (
              <button
                key={p.username}
                type="button"
                disabled={authLoading}
                onClick={() => void handleLogin(p.username)}
                className="flex w-full items-center justify-between rounded-lg border border-stone-200 bg-white px-4 py-3 text-left hover:border-emerald-800/40 hover:bg-emerald-950/[0.03] disabled:opacity-50 focus:outline-none focus:ring-2 focus:ring-emerald-700"
              >
                <div>
                  <div className="text-sm font-semibold text-stone-900">
                    {p.label}
                  </div>
                  <div className="mt-0.5 text-xs text-stone-500">
                    {p.description}
                  </div>
                </div>
                {authLoading ? (
                  <Loader2 className="h-4 w-4 animate-spin text-emerald-800" />
                ) : (
                  <ShieldCheck className="h-4 w-4 text-emerald-800" />
                )}
              </button>
            ))}
          </div>

          <p className="text-[11px] text-stone-500">
            Server-controlled Row-Level Security (RLS) isolates each principal to its
            authorized synthetic workspace.
          </p>
        </div>
      </div>
    );
  }

  return (
    <AppShell
      activeTab={activeTab}
      onSelectTab={setActiveTab}
      workspaces={workspaces}
      activeWorkspaceId={activeWorkspaceId}
      onSelectWorkspace={handleSelectWorkspace}
      username={username}
      onLogout={handleLogout}
      readiness={readiness}
      backendError={backendError}
    >
      {activeTab === "overview" && (
        <OverviewScreen
          token={token}
          workspaceId={activeWorkspaceId}
          readiness={readiness}
          onAuthExpired={handleLogout}
          onNavigateToEpisodes={() => setActiveTab("episodes")}
        />
      )}

      {activeTab === "ask" && (
        <AskSarathiScreen
          token={token}
          workspaceId={activeWorkspaceId}
          overview={overview}
          lastResult={lastQueryResult}
          onResult={(q, res) => {
            setLastQuestion(q);
            setLastQueryResult(res);
          }}
          onOpenEvidence={(rid) => setEvidenceRecordId(rid)}
          onOpenInspector={() => setActiveTab("inspector")}
          onAuthExpired={handleLogout}
        />
      )}

      {activeTab === "sources" && (
        <DataSourcesScreen
          token={token}
          workspaceId={activeWorkspaceId}
          onAuthExpired={handleLogout}
          onDataUpdated={() => void refreshOverview()}
        />
      )}

      {activeTab === "chunks" && (
        <ChunkExplorerScreen
          token={token}
          workspaceId={activeWorkspaceId}
          overview={overview}
          onOpenEvidence={(rid) => setEvidenceRecordId(rid)}
          onAuthExpired={handleLogout}
        />
      )}

      {activeTab === "inspector" && (
        <RetrievalInspectorScreen
          question={lastQuestion}
          lastResult={lastQueryResult}
          onOpenEvidence={(rid) => setEvidenceRecordId(rid)}
          onGoToAsk={() => setActiveTab("ask")}
        />
      )}

      {activeTab === "episodes" && (
        <DeliveryEpisodesScreen
          token={token}
          workspaceId={activeWorkspaceId}
          onOpenEvidence={(rid) => setEvidenceRecordId(rid)}
          onAuthExpired={handleLogout}
        />
      )}

      <EvidenceDrawer
        recordId={evidenceRecordId}
        workspaceId={activeWorkspaceId}
        token={token}
        onClose={() => setEvidenceRecordId(null)}
        onAuthExpired={handleLogout}
      />
    </AppShell>
  );
}
