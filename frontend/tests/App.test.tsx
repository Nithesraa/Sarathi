import { describe, expect, it, vi, beforeEach } from "vitest";
import { render, screen, waitFor, fireEvent } from "@testing-library/react";
import App from "../src/App";
import { sanitizeExternalUrl } from "../src/utils/sanitize";

describe("sanitizeExternalUrl", () => {
  it("allows http/https and rejects javascript/data/file URLs", () => {
    expect(sanitizeExternalUrl("https://github.com/org/repo")).toBe(
      "https://github.com/org/repo"
    );
    expect(sanitizeExternalUrl("http://127.0.0.1:8000/docs")).toBe(
      "http://127.0.0.1:8000/docs"
    );
    expect(sanitizeExternalUrl("javascript:alert(1)")).toBeNull();
    expect(sanitizeExternalUrl("data:text/html,<script>alert(1)</script>")).toBeNull();
    expect(sanitizeExternalUrl("file:///C:/Windows/System32")).toBeNull();
    expect(sanitizeExternalUrl("")).toBeNull();
  });
});

describe("Sarathi App component & API error states", () => {
  beforeEach(() => {
    vi.restoreAllMocks();
  });

  it("shows backend unavailable error when /api/health/ready fails", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn().mockRejectedValue(new TypeError("Failed to fetch"))
    );

    render(<App />);
    await waitFor(() => {
      expect(screen.getByText("Backend unavailable")).toBeInTheDocument();
    });
    expect(screen.getByRole("alert")).toHaveTextContent(/unreachable/i);
  });

  it("authenticates, renders live overview counts, and handles quota exhaustion + XSS safely", async () => {
    const mockFetch = vi.fn(async (input: RequestInfo | URL) => {
      const url = String(input);
      if (url.endsWith("/health/ready")) {
        return new Response(
          JSON.stringify({
            status: "ready",
            mode: "fixture",
            hardware_profile: "C_ULTRA_LITE",
            database: { connected: true, pgvector_installed: true, detail: null },
            llm: {
              provider: "gemini",
              model: "gemini-3.5-flash-lite",
              status: "configured",
            },
          }),
          { status: 200 }
        );
      }
      if (url.endsWith("/api/v1/demo/session")) {
        return new Response(
          JSON.stringify({
            token: "tok-123",
            username: "demo-analyst",
            workspaces: [
              { id: "demo-payment", name: "Payment Gateway v2", is_synthetic: true },
            ],
          }),
          { status: 200 }
        );
      }
      if (url.includes("/api/v1/overview")) {
        return new Response(
          JSON.stringify({
            workspace_id: "demo-payment",
            is_synthetic: true,
            source_counts: {
              github: 2,
              teams_conversations: 2,
              teams_messages: 10,
              jira: 3,
            },
            chunk_counts: { total: 15, ready: 15, pending: 0, failed: 0 },
            episode_count: 2,
            runtime_config: {
              app_mode: "fixture",
              hardware_profile: "C_ULTRA_LITE",
              dense_model: "BAAI/bge-small-en-v1.5",
              dense_dimension: 384,
              reranker_model: "cross-encoder/ms-marco-MiniLM-L-6-v2",
              reranker_enabled: true,
              reranker_max_length: 512,
              dense_top_k: 20,
              lexical_top_k: 20,
              rerank_top_n: 10,
              evidence_top_k: 5,
              llm_provider: "gemini",
              llm_model: "gemini-3.5-flash-lite",
            },
            recent_jobs: [],
          }),
          { status: 200 }
        );
      }
      if (url.includes("/api/v1/episodes")) {
        return new Response(JSON.stringify([]), { status: 200 });
      }
      if (url.endsWith("/api/v1/query")) {
        return new Response(
          JSON.stringify({
            query_id: "q-1",
            status: "quota_exhausted",
            stage: "completed",
            route: "hybrid",
            claims: [
              {
                kind: "fact",
                text: "<script>alert('xss')</script>Safe literal text",
                evidence_ids: [],
              },
            ],
            citations: [],
            limitations: ["Gemini free-tier quota exceeded (no paid fallback)."],
            proposed_actions: [],
            freshness: { mode: "fixture" },
            generation: { provider: "gemini", model: "gemini-3.5-flash-lite" },
            timings_ms: { total_ms: 120 },
          }),
          { status: 200 }
        );
      }
      return new Response(JSON.stringify({ detail: "Not found" }), { status: 404 });
    });

    vi.stubGlobal("fetch", mockFetch);

    render(<App />);
    await waitFor(() => {
      expect(screen.getByText("Demo Analyst")).toBeInTheDocument();
    });

    fireEvent.click(screen.getByText("Demo Analyst"));

    await waitFor(() => {
      expect(screen.getByText("GitHub Documents")).toBeInTheDocument();
    });
    expect(screen.getByText("15")).toBeInTheDocument();

    // Navigate to Ask Sarathi and test quota_exhausted + XSS literal rendering
    fireEvent.click(screen.getByRole("button", { name: "Ask Sarathi" }));
    fireEvent.click(screen.getByRole("button", { name: "Submit question" }));

    await waitFor(() => {
      expect(
        screen.getByText(/Gemini free-tier quota exceeded/i)
      ).toBeInTheDocument();
    });
    expect(
      screen.getByText("<script>alert('xss')</script>Safe literal text")
    ).toBeInTheDocument();
    expect(document.querySelector("script")).toBeNull();
  });
});
