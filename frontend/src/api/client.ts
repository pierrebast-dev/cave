import type { Project, ProjectCreate, ProjectUpdate } from "../types/project";
import type { Entity, EntityCreate, EntityUpdate, EntityTypeDocumentation, EntityTypeMeta } from "../types/entity";
import type { Edge, EdgeCreate, EdgeUpdate } from "../types/edge";
import type { GraphData } from "../types/graph";
import type { Cluster, ClusterCreate, ClusterUpdate } from "../types/cluster";
import type { MatchList, MergeResponse, SearchResponse } from "../types/resolution";
import type { TransformDocumentation, TransformInfo, TransformRun, TransformConfig, TransformSettingsResponse } from "../types/transform";
import type { AuditLogEntry, LocationAggregate, ProjectEventsResponse } from "../types/eventing";
import type { TimelineResponse } from "../types/timeline";
import type { MapPointsResponse, MapRoutesResponse } from "../types/map";
import type { LocationSuggestResponse } from "../types/location";
import type {
  AgentModelCatalog,
  AgentRun,
  AgentSettings,
  AgentSettingsTestResult,
  AgentStep,
  StartAgentRunRequest,
} from "../types/agent";

interface GraphStats {
  entity_count: number;
  edge_count: number;
  density: number;
  avg_degree: number;
  connected_components: number;
}

interface AnalysisResult {
  scores?: Record<string, number>;
  communities?: string[][];
}

interface ImportSummary {
  entities_added: number;
  entities_merged: number;
  entities_skipped: number;
  edges_added: number;
  edges_skipped: number;
}

interface PersonImageUploadResponse {
  image_url: string;
  storage_backend: string;
  entity: Entity;
}

interface CapabilitiesResponse {
  version: string;
  database: string;
  api_token_required: boolean;
  llm_configured: boolean;
}

class ApiError extends Error {
  status: number;
  code: string | null;
  details: unknown;
  retryAfterSeconds: number | null;

  constructor(
    message: string,
    options: {
      status: number;
      code?: string | null;
      details?: unknown;
      retryAfterSeconds?: number | null;
    },
  ) {
    super(message);
    this.name = "ApiError";
    this.status = options.status;
    this.code = options.code ?? null;
    this.details = options.details;
    this.retryAfterSeconds = options.retryAfterSeconds ?? null;
  }
}

const BASE_URL = "/api/v1";

export const API_TOKEN_STORAGE_KEY = "ogi.apiToken";

/** Optional local API token (single-user mode). Sent as a Bearer header when set. */
export function getApiToken(): string | null {
  try {
    const token = typeof localStorage !== "undefined" ? localStorage.getItem(API_TOKEN_STORAGE_KEY) : null;
    return token && token.trim().length > 0 ? token.trim() : null;
  } catch {
    return null;
  }
}

function getAuthHeaders(): Record<string, string> {
  const token = getApiToken();
  return token ? { Authorization: "Bearer " + token } : {};
}

/** Append the optional API token as a `token` query param (WebSocket URLs can't carry headers). */
export function withApiToken(url: string): string {
  const token = getApiToken();
  if (!token) return url;
  return `${url}${url.includes("?") ? "&" : "?"}token=${encodeURIComponent(token)}`;
}

async function request<T>(path: string, options?: RequestInit): Promise<T> {
  const authHeaders = getAuthHeaders();
  const res = await fetch(`${BASE_URL}${path}`, {
    ...options,
    headers: {
      "Content-Type": "application/json",
      ...authHeaders,
      ...options?.headers,
    },
  });
  if (res.status === 401) {
    throw new ApiError("Unauthorized — check the API token (localStorage 'ogi.apiToken')", { status: 401 });
  }
  if (!res.ok) {
    const body = await res.text();
    let message = body || `API error ${res.status}`;
    let code: string | null = null;
    let details: unknown;
    try {
      const parsed = JSON.parse(body) as {
        error?: { code?: string; message?: string; details?: unknown };
      };
      if (parsed.error?.message) {
        message = parsed.error.message;
      }
      code = parsed.error?.code ?? null;
      details = parsed.error?.details;
    } catch {
      // Keep the raw body as the error message.
    }
    const retryAfterRaw = res.headers.get("Retry-After");
    const retryAfterSeconds = retryAfterRaw ? Number.parseInt(retryAfterRaw, 10) : null;
    throw new ApiError(message, {
      status: res.status,
      code,
      details,
      retryAfterSeconds: Number.isFinite(retryAfterSeconds) ? retryAfterSeconds : null,
    });
  }
  if (res.status === 204) return undefined as T;
  return res.json() as Promise<T>;
}

async function requestBlob(path: string, options?: RequestInit): Promise<Blob> {
  const authHeaders = getAuthHeaders();
  const res = await fetch(`${BASE_URL}${path}`, {
    ...options,
    headers: {
      ...authHeaders,
      ...options?.headers,
    },
  });
  if (res.status === 401) {
    throw new Error("Unauthorized — check the API token");
  }
  if (!res.ok) {
    const body = await res.text();
    throw new Error(`API error ${res.status}: ${body}`);
  }
  return res.blob();
}

// Projects
export const api = {
  settings: {
    capabilities: () => request<CapabilitiesResponse>("/settings/capabilities"),
  },

  projects: {
    list: () => request<Project[]>("/projects"),
    get: (id: string) => request<Project>(`/projects/${id}`),
    create: (data: ProjectCreate) =>
      request<Project>("/projects", { method: "POST", body: JSON.stringify(data) }),
    update: (id: string, data: ProjectUpdate) =>
      request<Project>(`/projects/${id}`, {
        method: "PATCH",
        body: JSON.stringify(data),
      }),
    delete: (id: string) =>
      request<void>(`/projects/${id}`, { method: "DELETE" }),
  },

  entities: {
    list: (projectId: string) =>
      request<Entity[]>(`/projects/${projectId}/entities`),
    get: (projectId: string, entityId: string) =>
      request<Entity>(`/projects/${projectId}/entities/${entityId}`),
    create: (projectId: string, data: EntityCreate) =>
      request<Entity>(`/projects/${projectId}/entities`, {
        method: "POST",
        body: JSON.stringify(data),
      }),
    update: (projectId: string, entityId: string, data: EntityUpdate) =>
      request<Entity>(`/projects/${projectId}/entities/${entityId}`, {
        method: "PATCH",
        body: JSON.stringify(data),
      }),
    delete: (projectId: string, entityId: string) =>
      request<void>(`/projects/${projectId}/entities/${entityId}`, {
        method: "DELETE",
      }),
    bulkDelete: (projectId: string, entityIds: string[]) =>
      request<{ deleted_entity_ids: string[]; deleted_count: number }>(
        `/projects/${projectId}/entities/bulk-delete`,
        {
          method: "POST",
          body: JSON.stringify({ entity_ids: entityIds }),
        }
      ),
    uploadPersonImage: async (projectId: string, entityId: string, file: File) => {
      const authHeaders = getAuthHeaders();
      const formData = new FormData();
      formData.append("file", file);
      const res = await fetch(`${BASE_URL}/projects/${projectId}/entities/${entityId}/person-image`, {
        method: "POST",
        headers: { ...authHeaders },
        body: formData,
      });
      if (res.status === 401) {
        throw new Error("Unauthorized — check the API token");
      }
      if (!res.ok) {
        const body = await res.text();
        throw new Error(`API error ${res.status}: ${body}`);
      }
      return res.json() as Promise<PersonImageUploadResponse>;
    },
    fetchPersonImage: (projectId: string, entityId: string) =>
      requestBlob(`/projects/${projectId}/entities/${entityId}/person-image`),
  },

  edges: {
    list: (projectId: string) =>
      request<Edge[]>(`/projects/${projectId}/edges`),
    create: (projectId: string, data: EdgeCreate) =>
      request<Edge>(`/projects/${projectId}/edges`, {
        method: "POST",
        body: JSON.stringify(data),
      }),
    update: (projectId: string, edgeId: string, data: EdgeUpdate) =>
      request<Edge>(`/projects/${projectId}/edges/${edgeId}`, {
        method: "PATCH",
        body: JSON.stringify(data),
      }),
    delete: (projectId: string, edgeId: string) =>
      request<void>(`/projects/${projectId}/edges/${edgeId}`, {
        method: "DELETE",
      }),
  },

  // Step 6: entity resolution (docs/STEP6-SPEC.md §1).
  resolution: {
    matches: (projectId: string, minScore?: number) =>
      request<MatchList>(
        `/projects/${projectId}/resolution/matches${minScore !== undefined ? `?min_score=${minScore}` : ""}`,
      ),
    dismiss: (projectId: string, entityIds: [string, string]) =>
      request<void>(`/projects/${projectId}/resolution/dismissals`, {
        method: "POST",
        body: JSON.stringify({ entity_ids: entityIds }),
      }),
    clearDismissals: (projectId: string) =>
      request<void>(`/projects/${projectId}/resolution/dismissals`, { method: "DELETE" }),
    merge: (projectId: string, keepId: string, mergeIds: string[]) =>
      request<MergeResponse>(`/projects/${projectId}/resolution/merge`, {
        method: "POST",
        body: JSON.stringify({ keep_id: keepId, merge_ids: mergeIds }),
      }),
  },

  // Step 6: full-text search (docs/STEP6-SPEC.md §2).
  search: {
    project: (projectId: string, q: string, options: { limit?: number; kinds?: string[]; signal?: AbortSignal } = {}) => {
      const params = new URLSearchParams({ q, limit: String(options.limit ?? 20) });
      if (options.kinds?.length) params.set("kinds", options.kinds.join(","));
      return request<SearchResponse>(`/projects/${projectId}/search?${params}`, { signal: options.signal });
    },
  },

  // Step 4 clusters (docs/STEP4-SPEC.md §1)
  clusters: {
    list: (projectId: string) => request<Cluster[]>(`/projects/${projectId}/clusters`),
    create: (projectId: string, data: ClusterCreate) =>
      request<Cluster>(`/projects/${projectId}/clusters`, { method: "POST", body: JSON.stringify(data) }),
    update: (projectId: string, clusterId: string, data: ClusterUpdate) =>
      request<Cluster>(`/projects/${projectId}/clusters/${clusterId}`, { method: "PATCH", body: JSON.stringify(data) }),
    delete: (projectId: string, clusterId: string) =>
      request<void>(`/projects/${projectId}/clusters/${clusterId}`, { method: "DELETE" }),
    addMembers: (projectId: string, clusterId: string, entityIds: string[]) =>
      request<Cluster>(`/projects/${projectId}/clusters/${clusterId}/members`, {
        method: "POST",
        body: JSON.stringify({ entity_ids: entityIds }),
      }),
    removeMembers: (projectId: string, clusterId: string, entityIds: string[]) =>
      request<Cluster>(`/projects/${projectId}/clusters/${clusterId}/members`, {
        method: "DELETE",
        body: JSON.stringify({ entity_ids: entityIds }),
      }),
  },

  graph: {
    get: (projectId: string, refresh = false) =>
      request<GraphData>(`/projects/${projectId}/graph${refresh ? "?refresh=true" : ""}`),
    window: (projectId: string, fromTs?: string, toTs?: string) => {
      const params = new URLSearchParams();
      if (fromTs) params.set("from", fromTs);
      if (toTs) params.set("to", toTs);
      const qs = params.toString();
      return request<GraphData>(`/projects/${projectId}/graph/window${qs ? `?${qs}` : ""}`);
    },
    neighbors: (projectId: string, entityId: string) =>
      request<GraphData>(`/projects/${projectId}/graph/neighbors/${entityId}`),
    stats: (projectId: string) =>
      request<GraphStats>(`/projects/${projectId}/graph/stats`),
    analyze: (projectId: string, algorithm: string) =>
      request<AnalysisResult>(`/projects/${projectId}/graph/analyze`, {
        method: "POST",
        body: JSON.stringify({ algorithm }),
      }),
  },

  export: {
    json: (projectId: string) =>
      `${BASE_URL}/projects/${projectId}/export/json`,
    csv: (projectId: string) =>
      `${BASE_URL}/projects/${projectId}/export/csv`,
    graphml: (projectId: string) =>
      `${BASE_URL}/projects/${projectId}/export/graphml`,
    download: (projectId: string, format: "json" | "csv" | "graphml") =>
      requestBlob(`/projects/${projectId}/export/${format}`),
  },

  import: {
    json: async (projectId: string, file: File) => {
      const authHeaders = getAuthHeaders();
      const formData = new FormData();
      formData.append("file", file);
      const res = await fetch(`${BASE_URL}/projects/${projectId}/import/json`, {
        method: "POST",
        headers: { ...authHeaders },
        body: formData,
      });
      if (!res.ok) throw new Error(`Import failed: ${res.status}`);
      return res.json() as Promise<ImportSummary>;
    },
    csv: async (projectId: string, file: File) => {
      const authHeaders = getAuthHeaders();
      const formData = new FormData();
      formData.append("file", file);
      const res = await fetch(`${BASE_URL}/projects/${projectId}/import/csv`, {
        method: "POST",
        headers: { ...authHeaders },
        body: formData,
      });
      if (!res.ok) throw new Error(`Import failed: ${res.status}`);
      return res.json() as Promise<ImportSummary>;
    },
    graphml: async (projectId: string, file: File) => {
      const authHeaders = getAuthHeaders();
      const formData = new FormData();
      formData.append("file", file);
      const res = await fetch(`${BASE_URL}/projects/${projectId}/import/graphml`, {
        method: "POST",
        headers: { ...authHeaders },
        body: formData,
      });
      if (!res.ok) throw new Error(`Import failed: ${res.status}`);
      return res.json() as Promise<ImportSummary>;
    },
    maltego: async (projectId: string, file: File) => {
      const authHeaders = getAuthHeaders();
      const formData = new FormData();
      formData.append("file", file);
      const res = await fetch(`${BASE_URL}/projects/${projectId}/import/maltego`, {
        method: "POST",
        headers: { ...authHeaders },
        body: formData,
      });
      if (!res.ok) throw new Error(`Import failed: ${res.status}`);
      return res.json() as Promise<ImportSummary>;
    },
  },

  transforms: {
    list: () => request<TransformInfo[]>("/transforms"),
    entityTypes: () => request<EntityTypeMeta[]>("/transforms/entity-types"),
    entityTypeDocumentation: (entityType: string) =>
      request<EntityTypeDocumentation>(
        `/transforms/entity-types/${encodeURIComponent(entityType)}/documentation`,
      ),
    forEntity: (entityId: string) =>
      request<TransformInfo[]>(`/transforms/for-entity/${entityId}`),
    run: (name: string, entityId: string, projectId: string, config?: TransformConfig) =>
      request<TransformRun>(`/transforms/${name}/run`, {
        method: "POST",
        body: JSON.stringify({
          entity_id: entityId,
          project_id: projectId,
          config: config ?? { settings: {} },
        }),
      }),
    getDocumentation: (name: string) =>
      request<TransformDocumentation>(`/transforms/${name}/documentation`),
    getSettings: (name: string) =>
      request<TransformSettingsResponse>(`/transforms/${name}/settings`),
    saveUserSettings: (name: string, settings: Record<string, string>) =>
      request<TransformSettingsResponse>(`/transforms/${name}/settings/user`, {
        method: "PUT",
        body: JSON.stringify({ settings }),
      }),
    saveGlobalSettings: (name: string, settings: Record<string, string>) =>
      request<TransformSettingsResponse>(`/transforms/${name}/settings/global`, {
        method: "PUT",
        body: JSON.stringify({ settings }),
      }),
    getRun: (runId: string) => request<TransformRun>(`/transforms/runs/${runId}`),
    cancel: (runId: string) =>
      request<{ status: string; run_id: string }>(`/transforms/runs/${runId}/cancel`, { method: "POST" }),
  },

  apiKeys: {
    list: () => request<{ service_name: string }[]>("/settings/api-keys"),
    save: (serviceName: string, key: string) =>
      request<{ service_name: string }>("/settings/api-keys", {
        method: "POST",
        body: JSON.stringify({ service_name: serviceName, key }),
      }),
    delete: (serviceName: string) =>
      request<void>(`/settings/api-keys/${serviceName}`, { method: "DELETE" }),
  },

  eventing: {
    events: (projectId: string) =>
      request<ProjectEventsResponse>(`/projects/${projectId}/events`),
    locations: (projectId: string) =>
      request<LocationAggregate[]>(`/projects/${projectId}/locations`),
    auditLogs: (projectId: string) =>
      request<AuditLogEntry[]>(`/projects/${projectId}/audit-logs`),
  },

  timeline: {
    get: (projectId: string, interval: "minute" | "hour" | "day" | "week" = "day") =>
      request<TimelineResponse>(`/projects/${projectId}/timeline?interval=${interval}`),
  },

  agent: {
    getSettings: (projectId: string) =>
      request<AgentSettings>(`/projects/${projectId}/agent/settings`),
    saveSettings: (projectId: string, data: { provider: string; model: string }) =>
      request<AgentSettings>(`/projects/${projectId}/agent/settings`, {
        method: "PUT",
        body: JSON.stringify(data),
      }),
    listModels: (projectId: string, provider: string) =>
      request<AgentModelCatalog>(
        `/projects/${projectId}/agent/settings/models?provider=${encodeURIComponent(provider)}`
      ),
    testSettings: (projectId: string, data: { provider: string; model: string }) =>
      request<AgentSettingsTestResult>(`/projects/${projectId}/agent/settings/test`, {
        method: "POST",
        body: JSON.stringify(data),
      }),
    start: (projectId: string, data: StartAgentRunRequest) =>
      request<AgentRun>(`/projects/${projectId}/agent/start`, {
        method: "POST",
        body: JSON.stringify(data),
      }),
    listRuns: (projectId: string, statuses?: string[], limit?: number) => {
      const params = new URLSearchParams();
      if (statuses && statuses.length > 0) {
        params.set("statuses", statuses.join(","));
      }
      if (limit) params.set("limit", String(limit));
      const qs = params.toString();
      return request<AgentRun[]>(`/projects/${projectId}/agent/runs${qs ? `?${qs}` : ""}`);
    },
    getRun: (projectId: string, runId: string) =>
      request<AgentRun>(`/projects/${projectId}/agent/runs/${runId}`),
    listSteps: (projectId: string, runId: string) =>
      request<AgentStep[]>(`/projects/${projectId}/agent/runs/${runId}/steps`),
    cancel: (projectId: string, runId: string) =>
      request<AgentRun>(`/projects/${projectId}/agent/runs/${runId}/cancel`, { method: "POST" }),
    retry: (projectId: string, runId: string) =>
      request<AgentRun>(`/projects/${projectId}/agent/runs/${runId}/retry`, { method: "POST" }),
    approveStep: (projectId: string, runId: string, stepId: string, note?: string, approveAll = false) =>
      request<AgentStep>(`/projects/${projectId}/agent/runs/${runId}/steps/${stepId}/approve`, {
        method: "POST",
        body: JSON.stringify({ note, approve_all: approveAll }),
      }),
    rejectStep: (projectId: string, runId: string, stepId: string, note?: string) =>
      request<AgentStep>(`/projects/${projectId}/agent/runs/${runId}/steps/${stepId}/reject`, {
        method: "POST",
        body: JSON.stringify({ note }),
      }),
  },

  map: {
    points: (projectId: string, zoom = 3, cluster = true) =>
      request<MapPointsResponse>(`/projects/${projectId}/map/points?zoom=${zoom}&cluster=${cluster}`),
    routes: (projectId: string) =>
      request<MapRoutesResponse>(`/projects/${projectId}/map/routes`),
  },

  locations: {
    suggest: (projectId: string, q: string, limit = 5) =>
      request<LocationSuggestResponse>(
        `/projects/${projectId}/locations/suggest?q=${encodeURIComponent(q)}&limit=${limit}`
      ),
  },

};

export type { CapabilitiesResponse };
export { ApiError };
