import type {
  AuthStatus,
  CookieMutationResult,
  CookieSite,
  DiagnosticLogContent,
  DiagnosticLogList,
  EnvironmentRepairResponse,
  EnvironmentStatus,
  HealthResponse,
  ModelFetchRequest,
  ModelFetchResponse,
  OptionsResponse,
  ParseResponse,
  ProviderPresetsResponse,
  ProviderSettings,
  ProviderTestResult,
  SettingsResponse,
  TaskDetail,
  TaskListResponse,
  TaskOptions,
  TaskStatus,
  TestProviderName,
} from "./types";

/** Base path for every backend API route. The SPA and API are served same-origin. */
export const API_BASE = "/api/v1";

/** Error raised for non-2xx responses and transport failures. */
export class ApiError extends Error {
  readonly status: number;
  readonly code: string;

  /**
   * @param status HTTP status (or 0 for a transport failure).
   * @param code Stable machine-readable error code.
   * @param message User-facing message in Chinese.
   */
  constructor(status: number, code: string, message: string) {
    super(message);
    this.name = "ApiError";
    this.status = status;
    this.code = code;
  }
}

const FALLBACK_MESSAGES: Record<number, string> = {
  400: "请求无效，请检查输入后重试",
  401: "需要登录后继续",
  403: "没有权限执行该操作",
  404: "资源不存在或已被删除",
  409: "当前状态不允许该操作",
  422: "请求参数无效，请检查选项",
  429: "操作过于频繁，请稍后再试",
  500: "服务器出错了，请稍后重试",
  502: "上游服务暂时不可用，请稍后重试",
  503: "服务暂时不可用，请稍后重试",
};

let unauthorizedHandler: (() => void) | null = null;

/**
 * Register a callback invoked whenever any API call returns HTTP 401.
 * The app uses it to switch back to the login screen.
 *
 * @param handler Callback, or null to clear it.
 */
export function setUnauthorizedHandler(handler: (() => void) | null): void {
  unauthorizedHandler = handler;
}

/**
 * Extract a readable message and code from an error body produced by FastAPI
 * (`{code, message}`, `{detail: {code, message}}`, `{detail: "..."}` or a
 * validation error list).
 *
 * @param status HTTP status code.
 * @param body Parsed JSON body (or null).
 * @returns Normalised code and Chinese message.
 */
function describeError(status: number, body: unknown): { code: string; message: string } {
  const fallback = FALLBACK_MESSAGES[status] ?? "请求失败，请稍后重试";
  const fallbackCode = `http_${status}`;
  if (!body || typeof body !== "object") {
    return { code: fallbackCode, message: fallback };
  }
  const record = body as Record<string, unknown>;
  if (typeof record.message === "string" && record.message) {
    return { code: typeof record.code === "string" ? record.code : fallbackCode, message: record.message };
  }
  const detail = record.detail;
  if (typeof detail === "string" && detail) {
    return { code: fallbackCode, message: detail };
  }
  if (Array.isArray(detail)) {
    const first = detail[0] as Record<string, unknown> | undefined;
    if (first && typeof first.msg === "string") {
      return { code: "validation_error", message: `请求参数无效：${first.msg}` };
    }
  }
  if (detail && typeof detail === "object") {
    const nested = detail as Record<string, unknown>;
    const message = typeof nested.message === "string" && nested.message ? nested.message : fallback;
    const code = typeof nested.code === "string" ? nested.code : fallbackCode;
    return { code, message };
  }
  return { code: fallbackCode, message: fallback };
}

/** Build a query string, omitting nullish and empty values. */
function buildQuery(params: Record<string, string | number | null | undefined>): string {
  const search = new URLSearchParams();
  for (const [key, value] of Object.entries(params)) {
    if (value !== null && value !== undefined && value !== "") {
      search.set(key, String(value));
    }
  }
  const query = search.toString();
  return query ? `?${query}` : "";
}

/** Perform the common fetch + error handling for JSON endpoints. */
async function request<T>(path: string, init: RequestInit = {}): Promise<T> {
  const headers = new Headers(init.headers);
  headers.set("Accept", "application/json");
  const isForm = typeof FormData !== "undefined" && init.body instanceof FormData;
  if (init.body !== undefined && init.body !== null && !isForm) {
    headers.set("Content-Type", "application/json");
  }
  let response: Response;
  try {
    response = await fetch(`${API_BASE}${path}`, {
      credentials: "same-origin",
      ...init,
      headers,
    });
  } catch {
    throw new ApiError(0, "network_error", "无法连接服务器，请确认 vidtrans 正在运行后重试");
  }
  if (response.status === 401) {
    unauthorizedHandler?.();
  }
  if (!response.ok) {
    let body: unknown;
    try {
      body = await response.json();
    } catch {
      body = null;
    }
    const { code, message } = describeError(response.status, body);
    throw new ApiError(response.status, code, message);
  }
  if (response.status === 204) {
    return undefined as T;
  }
  const text = await response.text();
  if (!text) {
    return undefined as T;
  }
  try {
    return JSON.parse(text) as T;
  } catch {
    throw new ApiError(response.status, "invalid_response", "服务器返回了无法解析的数据");
  }
}

/** Perform a fetch for plain-text endpoints (task logs). */
async function requestText(path: string): Promise<string> {
  let response: Response;
  try {
    response = await fetch(`${API_BASE}${path}`, {
      credentials: "same-origin",
      headers: { Accept: "text/plain" },
    });
  } catch {
    throw new ApiError(0, "network_error", "无法连接服务器，请确认 vidtrans 正在运行后重试");
  }
  if (response.status === 401) {
    unauthorizedHandler?.();
  }
  if (!response.ok) {
    let body: unknown;
    try {
      body = await response.json();
    } catch {
      body = null;
    }
    const { code, message } = describeError(response.status, body);
    throw new ApiError(response.status, code, message);
  }
  return response.text();
}

/** JSON-encoded body helper. */
function jsonBody(value: unknown): string {
  return JSON.stringify(value);
}

/**
 * Resolve a non-Error / ApiError value to a user-facing message.
 *
 * @param error Thrown value.
 * @returns Message suitable for an error notice or toast.
 */
export function getErrorMessage(error: unknown): string {
  if (error instanceof ApiError) {
    return error.message;
  }
  if (error instanceof Error && error.message) {
    return error.message;
  }
  return "发生未知错误，请稍后重试";
}

/** Typed client for all backend endpoints used by the SPA. */
export const api = {
  /** GET /api/v1/health */
  health: (): Promise<HealthResponse> => request<HealthResponse>("/health"),

  /** GET /api/v1/auth/status */
  authStatus: (): Promise<AuthStatus> => request<AuthStatus>("/auth/status"),

  /** POST /api/v1/auth/login */
  login: (password: string): Promise<{ ok: boolean }> =>
    request<{ ok: boolean }>("/auth/login", { method: "POST", body: jsonBody({ password }) }),

  /** POST /api/v1/auth/logout */
  logout: (): Promise<{ ok: boolean }> => request<{ ok: boolean }>("/auth/logout", { method: "POST" }),

  /** GET /api/v1/options */
  getOptions: (): Promise<OptionsResponse> => request<OptionsResponse>("/options"),

  /** POST /api/v1/parse */
  parse: (url: string): Promise<ParseResponse> =>
    request<ParseResponse>("/parse", { method: "POST", body: jsonBody({ url }) }),

  /** POST /api/v1/tasks */
  createTask: (url: string, options: TaskOptions): Promise<TaskDetail> =>
    request<TaskDetail>("/tasks", { method: "POST", body: jsonBody({ url, options }) }),

  /** GET /api/v1/tasks */
  listTasks: (params: { status?: TaskStatus | null; limit?: number; offset?: number } = {}): Promise<TaskListResponse> =>
    request<TaskListResponse>(
      `/tasks${buildQuery({ status: params.status ?? null, limit: params.limit, offset: params.offset })}`,
    ),

  /** GET /api/v1/tasks/{id} */
  getTask: (id: string): Promise<TaskDetail> => request<TaskDetail>(`/tasks/${encodeURIComponent(id)}`),

  /** POST /api/v1/tasks/{id}/cancel */
  cancelTask: (id: string): Promise<TaskDetail> =>
    request<TaskDetail>(`/tasks/${encodeURIComponent(id)}/cancel`, { method: "POST" }),

  /** POST /api/v1/tasks/{id}/retry */
  retryTask: (id: string): Promise<TaskDetail> =>
    request<TaskDetail>(`/tasks/${encodeURIComponent(id)}/retry`, { method: "POST" }),

  /** GET /api/v1/tasks/{id}/logs */
  getLogs: (id: string, tail = 200): Promise<string> =>
    requestText(`/tasks/${encodeURIComponent(id)}/logs${buildQuery({ tail })}`),

  /** GET /api/v1/settings */
  getSettings: (): Promise<SettingsResponse> => request<SettingsResponse>("/settings"),

  /** PUT /api/v1/settings */
  updateSettings: (
    providers: Partial<ProviderSettings> | Record<string, unknown>,
  ): Promise<SettingsResponse> =>
    request<SettingsResponse>("/settings", { method: "PUT", body: jsonBody({ providers }) }),

  /** PUT /api/v1/settings/cookies/{site} (multipart field `file`) */
  uploadCookie: (site: CookieSite, file: File): Promise<CookieMutationResult> => {
    const form = new FormData();
    form.append("file", file);
    return request<CookieMutationResult>(`/settings/cookies/${site}`, { method: "PUT", body: form });
  },

  /** DELETE /api/v1/settings/cookies/{site} */
  deleteCookie: (site: CookieSite): Promise<CookieMutationResult> =>
    request<CookieMutationResult>(`/settings/cookies/${site}`, { method: "DELETE" }),

  /** POST /api/v1/settings/test */
  testProvider: (provider: TestProviderName): Promise<ProviderTestResult> =>
    request<ProviderTestResult>("/settings/test", { method: "POST", body: jsonBody({ provider }) }),

  /** GET /api/v1/settings/presets */
  getPresets: (): Promise<ProviderPresetsResponse> =>
    request<ProviderPresetsResponse>("/settings/presets"),

  /** POST /api/v1/settings/models — discover models/voices for a capability preset. */
  fetchModels: (payload: ModelFetchRequest): Promise<ModelFetchResponse> =>
    request<ModelFetchResponse>("/settings/models", { method: "POST", body: jsonBody(payload) }),

  /** GET /api/v1/environment — runtime tools, checks and local ASR models. `refresh` forces a fresh probe. */
  getEnvironment: (refresh = false): Promise<EnvironmentStatus> =>
    request<EnvironmentStatus>(`/environment${buildQuery({ refresh: refresh ? 1 : undefined })}`),

  /** GET /api/v1/environment/preflight — startup gate status. `refresh` forces a fresh probe. */
  getPreflight: (refresh = false): Promise<EnvironmentStatus> =>
    request<EnvironmentStatus>(`/environment/preflight${buildQuery({ refresh: refresh ? 1 : undefined })}`),

  /** POST /api/v1/environment/repair — one-click required repair (`null`) or a single named check. */
  repairEnvironment: (check?: string | null): Promise<EnvironmentRepairResponse> =>
    request<EnvironmentRepairResponse>("/environment/repair", {
      method: "POST",
      body: jsonBody({ check: check ?? null }),
    }),

  /** POST /api/v1/environment/tools/{tool}/install */
  installTool: (tool: string, version: string): Promise<EnvironmentStatus> =>
    request<EnvironmentStatus>(`/environment/tools/${encodeURIComponent(tool)}/install`, {
      method: "POST",
      body: jsonBody({ version }),
    }),

  /** POST /api/v1/environment/tools/{tool}/activate */
  activateTool: (tool: string, version: string): Promise<EnvironmentStatus> =>
    request<EnvironmentStatus>(`/environment/tools/${encodeURIComponent(tool)}/activate`, {
      method: "POST",
      body: jsonBody({ version }),
    }),

  /** POST /api/v1/environment/tools/{tool}/rollback */
  rollbackTool: (tool: string): Promise<EnvironmentStatus> =>
    request<EnvironmentStatus>(`/environment/tools/${encodeURIComponent(tool)}/rollback`, { method: "POST" }),

  /** DELETE /api/v1/environment/tools/{tool}/versions/{version} */
  deleteToolVersion: (tool: string, version: string): Promise<EnvironmentStatus> =>
    request<EnvironmentStatus>(
      `/environment/tools/${encodeURIComponent(tool)}/versions/${encodeURIComponent(version)}`,
      { method: "DELETE" },
    ),

  /** POST /api/v1/environment/models/{name}/download */
  downloadModel: (name: string): Promise<EnvironmentStatus> =>
    request<EnvironmentStatus>(`/environment/models/${encodeURIComponent(name)}/download`, { method: "POST" }),

  /** DELETE /api/v1/environment/models/{name} */
  deleteModel: (name: string): Promise<EnvironmentStatus> =>
    request<EnvironmentStatus>(`/environment/models/${encodeURIComponent(name)}`, { method: "DELETE" }),

  /** GET /api/v1/diagnostics/logs */
  listDiagnosticLogs: (): Promise<DiagnosticLogList> => request<DiagnosticLogList>("/diagnostics/logs"),

  /** GET /api/v1/diagnostics/logs/{name}?tail=N */
  readDiagnosticLog: (name: string, tail = 500): Promise<DiagnosticLogContent> =>
    request<DiagnosticLogContent>(`/diagnostics/logs/${encodeURIComponent(name)}${buildQuery({ tail })}`),
};

/**
 * SSE endpoint URL for a task's live updates.
 *
 * @param taskId Task id.
 * @returns Same-origin URL for `EventSource`.
 */
export function taskEventsUrl(taskId: string): string {
  return `${API_BASE}/tasks/${encodeURIComponent(taskId)}/events`;
}

/**
 * Download / preview URL for a manifest artifact.
 *
 * @param taskId Task id.
 * @param name Manifest artifact name (path segments are encoded).
 * @returns Same-origin URL.
 */
export function artifactUrl(taskId: string, name: string): string {
  const encodedName = name
    .split("/")
    .map((segment) => encodeURIComponent(segment))
    .join("/");
  return `${API_BASE}/tasks/${encodeURIComponent(taskId)}/artifacts/${encodedName}`;
}

/**
 * Thumbnail proxy URL for a task.
 *
 * @param taskId Task id.
 * @returns Same-origin URL.
 */
export function thumbnailUrl(taskId: string): string {
  return `${API_BASE}/thumbnails/${encodeURIComponent(taskId)}`;
}

/**
 * Download URL for one diagnostic log file.
 *
 * @param name File name listed by `GET /api/v1/diagnostics/logs`.
 * @returns Same-origin URL serving the log as an attachment.
 */
export function diagnosticLogDownloadUrl(name: string): string {
  return `${API_BASE}/diagnostics/logs/${encodeURIComponent(name)}/download`;
}
