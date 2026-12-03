import { useState, type ReactNode } from "react";
import {
  Activity,
  Compass,
  Database,
  GitBranch,
  Layers,
  LogOut,
  Menu,
  MessageSquareText,
  SearchCode,
  ShieldCheck,
  X,
} from "lucide-react";
import type { ReadinessResponse, WorkspaceOut } from "../api/client";

export type NavTab =
  | "overview"
  | "ask"
  | "sources"
  | "chunks"
  | "inspector"
  | "episodes";

const NAV_ITEMS: Array<{ id: NavTab; label: string; icon: typeof Activity }> = [
  { id: "overview", label: "Overview", icon: Activity },
  { id: "ask", label: "Ask Sarathi", icon: MessageSquareText },
  { id: "sources", label: "Data Sources", icon: Database },
  { id: "chunks", label: "Chunk Explorer", icon: Layers },
  { id: "inspector", label: "Retrieval Inspector", icon: SearchCode },
  { id: "episodes", label: "Delivery Episodes", icon: GitBranch },
];

interface AppShellProps {
  activeTab: NavTab;
  onSelectTab: (tab: NavTab) => void;
  workspaces: WorkspaceOut[];
  activeWorkspaceId: string;
  onSelectWorkspace: (workspaceId: string) => void;
  username: string | null;
  onLogout: () => void;
  readiness: ReadinessResponse | null;
  backendError: string | null;
  children: ReactNode;
}

export function AppShell({
  activeTab,
  onSelectTab,
  workspaces,
  activeWorkspaceId,
  onSelectWorkspace,
  username,
  onLogout,
  readiness,
  backendError,
  children,
}: AppShellProps) {
  const [mobileOpen, setMobileOpen] = useState(false);

  const activeWorkspace = workspaces.find((w) => w.id === activeWorkspaceId);
  const systemOnline =
    (readiness?.status === "ready" || readiness?.status === "ok") &&
    readiness.database.connected &&
    readiness.database.pgvector_installed &&
    !backendError;

  const sidebarContent = (
    <div className="flex h-full flex-col bg-[#122b23] text-stone-100">
      <div className="px-5 pt-6 pb-5">
        <div className="flex items-center justify-between">
          <div className="flex items-center gap-2.5">
            <div className="flex h-8 w-8 items-center justify-center rounded-full bg-emerald-200/20 text-emerald-200">
              <Compass className="h-4 w-4" aria-hidden="true" />
            </div>
            <span className="text-xl font-semibold tracking-tight text-white">
              Sarathi
            </span>
          </div>
          <button
            type="button"
            onClick={() => setMobileOpen(false)}
            aria-label="Close navigation menu"
            className="rounded p-1 text-stone-300 hover:bg-white/10 md:hidden"
          >
            <X className="h-5 w-5" />
          </button>
        </div>
        <p className="mt-3 text-[11px] font-medium tracking-[0.14em] text-emerald-200/70 uppercase">
          Delivery Intelligence
        </p>
      </div>

      <nav aria-label="Primary navigation" className="flex-1 space-y-1 px-3">
        {NAV_ITEMS.map((item) => {
          const Icon = item.icon;
          const active = activeTab === item.id;
          return (
            <button
              key={item.id}
              type="button"
              onClick={() => {
                onSelectTab(item.id);
                setMobileOpen(false);
              }}
              aria-current={active ? "page" : undefined}
              className={`flex w-full items-center gap-3 rounded-lg px-3 py-2.5 text-left text-sm font-medium transition-colors focus:outline-none focus:ring-2 focus:ring-emerald-300 ${
                active
                  ? "bg-white/15 text-white"
                  : "text-stone-300 hover:bg-white/8 hover:text-white"
              }`}
            >
              <Icon className="h-4 w-4 shrink-0" aria-hidden="true" />
              <span>{item.label}</span>
            </button>
          );
        })}
      </nav>

      <div className="border-t border-white/10 px-5 py-4">
        <div className="flex items-center gap-2 text-xs">
          <span
            className={`h-2 w-2 rounded-full ${
              systemOnline ? "bg-emerald-400" : "bg-amber-400"
            }`}
            aria-hidden="true"
          />
          <span className="text-stone-200">
            {systemOnline ? "System online" : "System degraded"}
          </span>
        </div>
        {readiness && (
          <p className="mt-1 text-[11px] text-emerald-200/70">
            {readiness.llm.provider} · {readiness.llm.model}
          </p>
        )}
      </div>
    </div>
  );

  return (
    <div className="flex min-h-screen bg-[#f7f6f2] text-stone-900">
      {/* Desktop sidebar */}
      <aside className="hidden w-60 shrink-0 md:block">{sidebarContent}</aside>

      {/* Mobile sidebar overlay */}
      {mobileOpen && (
        <div
          className="fixed inset-0 z-40 flex md:hidden"
          role="dialog"
          aria-modal="true"
          aria-label="Mobile navigation"
        >
          <div className="w-64 shrink-0">{sidebarContent}</div>
          <div
            className="flex-1 bg-stone-950/40"
            onClick={() => setMobileOpen(false)}
          />
        </div>
      )}

      {/* Main area */}
      <div className="flex min-w-0 flex-1 flex-col">
        <header className="border-b border-stone-200 bg-white px-4 py-3 sm:px-6">
          <div className="flex flex-wrap items-center justify-between gap-3">
            <div className="flex items-center gap-3">
              <button
                type="button"
                onClick={() => setMobileOpen(true)}
                aria-label="Open navigation menu"
                className="rounded-md border border-stone-200 p-1.5 text-stone-700 hover:bg-stone-50 focus:outline-none focus:ring-2 focus:ring-emerald-700 md:hidden"
              >
                <Menu className="h-5 w-5" />
              </button>

              {workspaces.length > 0 ? (
                <div className="flex items-center gap-2">
                  <label htmlFor="workspace-select" className="sr-only">
                    Authorized workspace
                  </label>
                  <select
                    id="workspace-select"
                    value={activeWorkspaceId}
                    onChange={(e) => onSelectWorkspace(e.target.value)}
                    className="rounded-md border border-stone-300 bg-white px-3 py-1.5 text-sm font-semibold text-stone-900 focus:border-emerald-700 focus:outline-none focus:ring-2 focus:ring-emerald-700/20"
                  >
                    {workspaces.map((ws) => (
                      <option key={ws.id} value={ws.id}>
                        {ws.name}
                      </option>
                    ))}
                  </select>
                </div>
              ) : (
                <span className="text-sm font-semibold text-stone-800">
                  Sarathi Delivery Intelligence
                </span>
              )}
            </div>

            <div className="flex flex-wrap items-center gap-2.5">
              <span className="inline-flex items-center gap-1.5 rounded-full border border-emerald-800/20 bg-emerald-900/8 px-3 py-1 text-xs font-medium text-emerald-950">
                <ShieldCheck className="h-3.5 w-3.5 text-emerald-800" />
                {activeWorkspace?.is_synthetic !== false
                  ? "Synthetic demo"
                  : "Authorized tenant"}
              </span>

              {username && (
                <div className="flex items-center gap-2">
                  <span className="text-xs font-medium text-stone-600">
                    {username}
                  </span>
                  <button
                    type="button"
                    onClick={onLogout}
                    className="inline-flex items-center gap-1 rounded-md border border-stone-300 bg-white px-2.5 py-1 text-xs font-medium text-stone-700 hover:bg-stone-50 focus:outline-none focus:ring-2 focus:ring-emerald-700"
                  >
                    <LogOut className="h-3.5 w-3.5" />
                    Sign out
                  </button>
                </div>
              )}
            </div>
          </div>
        </header>

        <main className="flex-1 p-4 sm:p-6 lg:p-8">
          <div className="mx-auto max-w-6xl">{children}</div>
        </main>
      </div>
    </div>
  );
}
