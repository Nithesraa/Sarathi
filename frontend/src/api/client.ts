export type SourceType = "github" | "teams" | "jira";

export interface ReadinessResponse {
  status: string;
  mode: string;
  hardware_profile: string;
  database: {
    connected: boolean;
    pgvector_installed: boolean;
    pgvector_version?: string | null;
    runtime_role?: string | null;
    role_is_safe?: boolean;
    detail?: string | null;
  };
  llm: {
    provider: string;
    model: string;
    status: string;
    synthetic_only_guard?: boolean;
    detail?: string | null;
  };
}

export interface WorkspaceOut {
  id: string;
  name: string;
  is_synthetic: boolean;
}

export interface DemoSessionResponse {
  token: string;
  username: string;
  workspaces: WorkspaceOut[];
}

export interface SourceStatusOut {
  source_type: SourceType;
  mode: string;
  record_count: number;
  last_success_at: string | null;
  last_error: string | null;
  enabled?: boolean;
  interval_seconds?: number;
  next_run_at?: string | null;
}

export interface JobOut {
  job_id: string;
  workspace_id: string;
  job_type: string;
  status: string;
  total_items: number;
  processed_items: number;
  error_message: string | null;
  started_at: string | null;
  finished_at: string | null;
}

export interface OverviewOut {
  workspace_id: string;
  is_synthetic: boolean;
  source_counts: {
    github: number;
    teams_conversations: number;
    teams_messages: number;
    jira: number;
  };
  chunk_counts: {
    total: number;
    ready: number;
    pending: number;
    failed: number;
  };
  episode_count: number;
  runtime_config: {
    app_mode: string;
    hardware_profile: string;
    dense_model: string;
    dense_dimension: number;
    reranker_model: string;
    reranker_enabled: boolean;
    reranker_max_length: number;
    dense_top_k: number;
    lexical_top_k: number;
    rerank_top_n: number;
    evidence_top_k: number;
    llm_provider: string;
    llm_model: string;
  };
  recent_jobs: JobOut[];
}

export interface IngestionJobSummary {
  job_id: string;
  source_type: SourceType;
  mode: string;
  is_synthetic: boolean;
  status: string;
  total_records: number;
  new_revisions: number;
  tombstoned_records: number;
}

export interface IngestionResponse {
  workspace_id: string;
  jobs: IngestionJobSummary[];
}

export interface ChunkOut {
  chunk_id: string;
  parent_chunk_id: string | null;
  record_id: string;
  revision_id: string;
  workspace_id: string;
  source_type: SourceType;
  chunk_type: string;
  chunk_index: number;
  raw_text: string;
  embedding_text: string;
  token_count: number;
  source_locator: Record<string, unknown>;
  entity_keys: string[];
  chunking_version: string;
  index_state: string;
  is_parent: boolean;
}

export interface ChunkListOut {
  workspace_id: string;
  total: number;
  limit: number;
  offset: number;
  items: ChunkOut[];
}

export interface EpisodeEvidenceItem {
  record_id: string;
  revision_id: string;
  source_type: SourceType;
  title?: string;
  role: string;
  excerpt: string;
  event_time: string | null;
}

export type EpisodeTextOrObject =
  | string
  | {
      text?: string;
      description?: string;
      title?: string;
      excerpt?: string;
      source?: string;
      record_id?: string;
      type?: string;
      target_key?: string;
      time?: string | null;
      field?: string;
      from?: string | null;
      to?: string | null;
      actor?: string | null;
      event?: string;
    };

export interface EpisodeSummary {
  issue_key?: string;
  recorded_state?: {
    status: string;
    priority: string | null;
    assignee: string | null;
    due_date: string | null;
    summary?: string;
  };
  intended_requirements?: EpisodeTextOrObject[];
  explicit_commitments?: EpisodeTextOrObject[];
  requirements?: EpisodeTextOrObject[];
  commitments?: EpisodeTextOrObject[];
  deadlines?: EpisodeTextOrObject[];
  reported_blockers?: EpisodeTextOrObject[];
  dependencies?: EpisodeTextOrObject[];
  historical_changes?: EpisodeTextOrObject[];
  timeline?: EpisodeTextOrObject[];
  conflicts?: EpisodeTextOrObject[];
  inferred_risks?: string[];
  proposed_actions?: string[];
  proposed_human_actions?: string[];
  limitations?: string[];
}

export interface EpisodeOut {
  episode_id: string;
  workspace_id: string;
  project_key: string;
  issue_key: string;
  title: string;
  status: string;
  owner: string;
  due_date: string | null;
  verification_state: string;
  is_synthetic: boolean;
  as_of: string | null;
  recomputed_at: string;
  summary: EpisodeSummary;
  evidence: EpisodeEvidenceItem[];
}

export interface ClaimItem {
  kind: "fact" | "reported" | "inference" | "proposed_action";
  text: string;
  evidence_ids: string[];
}

export interface CitationOut {
  id: string;
  source_type: SourceType;
  record_id: string;
  revision_id: string;
  title: string;
  excerpt: string;
  timestamp: string | null;
  origin_url: string | null;
  source_locator: Record<string, unknown>;
  verification_state: string;
}

export interface DiagnosticCandidate {
  chunk_id: string;
  record_id: string;
  source_type: SourceType;
  chunk_type?: string;
  raw_text?: string;
  parent_text?: string | null;
  source_locator?: Record<string, unknown>;
  entity_keys?: string[];
  dense_rank?: number | null;
  dense_score?: number | null;
  lexical_rank?: number | null;
  lexical_score?: number | null;
  rrf_rank?: number;
  rrf_score?: number;
  rerank_score?: number | null;
  final_rank?: number;
}

export interface RetrievalDiagnosticsOut {
  route?: string;
  bypassed_retrieval?: boolean;
  reranking_used?: boolean;
  fallback_reason?: string | null;
  dense_candidates?: DiagnosticCandidate[];
  lexical_candidates?: DiagnosticCandidate[];
  rrf_candidates?: DiagnosticCandidate[];
  reranked_candidates?: DiagnosticCandidate[];
  selected_evidence?: DiagnosticCandidate[];
  timings_ms?: Record<string, number>;
}

export interface QueryResponseOut {
  query_id: string;
  status:
    | "answered"
    | "insufficient_evidence"
    | "evidence_changed"
    | "blocked_provenance"
    | "provider_unavailable"
    | "quota_exhausted"
    | "generation_failed";
  stage: string;
  route: string;
  claims: ClaimItem[];
  citations: CitationOut[];
  limitations: string[];
  proposed_actions: string[];
  freshness: Record<string, string>;
  generation: {
    provider?: string;
    model?: string;
    input_tokens?: number | null;
    output_tokens?: number | null;
  };
  timings_ms: Record<string, number>;
  diagnostics?: RetrievalDiagnosticsOut | null;
}

export interface QueryPollOut {
  query_id: string;
  stage: string;
  completed: boolean;
  result: QueryResponseOut | null;
}

export interface EvidenceOut {
  record_id: string;
  revision_id: string;
  workspace_id: string;
  source_type: SourceType;
  external_id: string;
  project_key: string;
  title: string;
  origin_url: string | null;
  normalized_text: string;
  content_hash: string;
  revision_number: number;
  event_time: string | null;
  ingested_at: string | null;
  author: string | null;
  source_locator: Record<string, unknown>;
  is_synthetic: boolean;
}

export class ApiError extends Error {
  readonly status: number;
  readonly detail: string;

  constructor(status: number, detail: string) {
    super(detail);
    this.name = "ApiError";
    this.status = status;
    this.detail = detail;
  }
}

const API_BASE = import.meta.env.VITE_API_BASE_URL ?? "http://127.0.0.1:8000";

async function requestJson<T>(
  path: string,
  options: {
    method?: string;
    token?: string | null;
    body?: unknown;
    signal?: AbortSignal;
  } = {}
): Promise<T> {
  const headers: Record<string, string> = {};
  if (options.token) {
    headers["Authorization"] = `Bearer ${options.token}`;
  }
  if (options.body !== undefined) {
    headers["Content-Type"] = "application/json";
  }

  let response: Response;
  try {
    response = await fetch(`${API_BASE}${path}`, {
      method: options.method ?? "GET",
      headers,
      body: options.body !== undefined ? JSON.stringify(options.body) : undefined,
      signal: options.signal,
    });
  } catch (err) {
    if (err instanceof DOMException && err.name === "AbortError") {
      throw err;
    }
    throw new ApiError(
      0,
      "Backend service is unreachable. Verify the FastAPI server is running on 127.0.0.1:8000."
    );
  }

  if (!response.ok) {
    let detail = `Request failed (HTTP ${response.status})`;
    try {
      const data = (await response.json()) as { detail?: string };
      if (typeof data.detail === "string" && data.detail.trim()) {
        detail = data.detail;
      }
    } catch {
      // ignore non-JSON error bodies
    }
    throw new ApiError(response.status, detail);
  }

  return (await response.json()) as T;
}

export function fetchReadiness(): Promise<ReadinessResponse> {
  return requestJson<ReadinessResponse>("/health/ready");
}

export function createDemoSession(username: string): Promise<DemoSessionResponse> {
  return requestJson<DemoSessionResponse>("/api/v1/demo/session", {
    method: "POST",
    body: { username },
  });
}

export function fetchWorkspaces(token: string): Promise<WorkspaceOut[]> {
  return requestJson<WorkspaceOut[]>("/api/v1/workspaces", { token });
}

export function fetchOverview(token: string, workspaceId: string): Promise<OverviewOut> {
  const qs = new URLSearchParams({ workspace_id: workspaceId });
  return requestJson<OverviewOut>(`/api/v1/overview?${qs.toString()}`, { token });
}

export function fetchSources(token: string, workspaceId: string): Promise<SourceStatusOut[]> {
  const qs = new URLSearchParams({ workspace_id: workspaceId });
  return requestJson<SourceStatusOut[]>(`/api/v1/sources?${qs.toString()}`, { token });
}

export function startIngestion(
  token: string,
  workspaceId: string,
  sourceTypes: SourceType[]
): Promise<IngestionResponse> {
  return requestJson<IngestionResponse>("/api/v1/ingestions", {
    method: "POST",
    token,
    body: { workspace_id: workspaceId, source_types: sourceTypes },
  });
}

export function fetchJobStatus(
  token: string,
  workspaceId: string,
  jobId: string
): Promise<JobOut> {
  const qs = new URLSearchParams({ workspace_id: workspaceId });
  return requestJson<JobOut>(`/api/v1/jobs/${encodeURIComponent(jobId)}?${qs.toString()}`, {
    token,
  });
}

export function fetchChunks(
  token: string,
  params: {
    workspaceId: string;
    sourceType?: SourceType | "";
    chunkType?: string;
    issueKey?: string;
    projectKey?: string;
    includeParents?: boolean;
    limit?: number;
    offset?: number;
  }
): Promise<ChunkListOut> {
  const qs = new URLSearchParams({ workspace_id: params.workspaceId });
  if (params.sourceType) qs.set("source_type", params.sourceType);
  if (params.chunkType?.trim()) qs.set("chunk_type", params.chunkType.trim());
  if (params.issueKey?.trim()) qs.set("issue_key", params.issueKey.trim());
  if (params.projectKey?.trim()) qs.set("project_key", params.projectKey.trim());
  if (params.includeParents) qs.set("include_parents", "true");
  if (params.limit !== undefined) qs.set("limit", String(params.limit));
  if (params.offset !== undefined) qs.set("offset", String(params.offset));
  return requestJson<ChunkListOut>(`/api/v1/chunks?${qs.toString()}`, { token });
}

export function fetchEpisodes(
  token: string,
  params: {
    workspaceId: string;
    issueKey?: string;
    projectKey?: string;
    sourceType?: SourceType | "";
  }
): Promise<EpisodeOut[]> {
  const qs = new URLSearchParams({ workspace_id: params.workspaceId });
  if (params.issueKey?.trim()) qs.set("issue_key", params.issueKey.trim());
  if (params.projectKey?.trim()) qs.set("project_key", params.projectKey.trim());
  if (params.sourceType) qs.set("source_type", params.sourceType);
  return requestJson<EpisodeOut[]>(`/api/v1/episodes?${qs.toString()}`, { token });
}

export function submitQuery(
  token: string,
  body: {
    workspace_id: string;
    question: string;
    source_types?: SourceType[] | null;
    include_debug?: boolean;
    async_mode?: boolean;
  },
  signal?: AbortSignal
): Promise<QueryResponseOut | QueryPollOut> {
  return requestJson<QueryResponseOut | QueryPollOut>("/api/v1/query", {
    method: "POST",
    token,
    body,
    signal,
  });
}

export function pollQuery(
  token: string,
  queryId: string,
  workspaceId: string,
  signal?: AbortSignal
): Promise<QueryPollOut> {
  const qs = new URLSearchParams({ workspace_id: workspaceId });
  return requestJson<QueryPollOut>(
    `/api/v1/queries/${encodeURIComponent(queryId)}?${qs.toString()}`,
    { token, signal }
  );
}

export function fetchEvidence(
  token: string,
  recordId: string,
  workspaceId: string
): Promise<EvidenceOut> {
  const qs = new URLSearchParams({ workspace_id: workspaceId });
  return requestJson<EvidenceOut>(
    `/api/v1/evidence/${encodeURIComponent(recordId)}?${qs.toString()}`,
    { token }
  );
}
