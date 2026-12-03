export interface DatabaseHealth {
  connected: boolean;
  pgvector_installed: boolean;
  pgvector_version: string | null;
  runtime_role: string | null;
  role_is_safe: boolean;
  detail: string;
}

export interface LlmHealth {
  provider: string;
  model: string;
  status: string;
  synthetic_only_guard: boolean;
  detail: string;
}

export interface ReadinessResponse {
  status: "ready" | "degraded";
  mode: string;
  hardware_profile: string;
  database: DatabaseHealth;
  llm: LlmHealth;
}

export const API_BASE_URL =
  import.meta.env.VITE_API_BASE_URL ?? "http://127.0.0.1:8000";

export async function fetchReadiness(): Promise<ReadinessResponse> {
  const response = await fetch(`${API_BASE_URL}/health/ready`, {
    headers: { Accept: "application/json" },
  });
  if (!response.ok && response.status !== 503) {
    throw new Error(`Unexpected HTTP ${response.status}`);
  }
  return (await response.json()) as ReadinessResponse;
}
