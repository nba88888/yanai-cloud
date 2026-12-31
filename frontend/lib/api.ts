// 默认走 Next 同源代理 /backend，避免浏览器跨域；如需直连后端可用环境变量覆盖。
// 子路径部署（NEXT_PUBLIC_BASE_PATH=/yanai）时，API 前缀自动拼成 /yanai/backend，
// 由反向代理按前缀转发到后端；不设 BASE_PATH 时保持根路径 /backend 不变。
const BASE_PATH = (process.env.NEXT_PUBLIC_BASE_PATH || "").replace(/\/+$/, "");
const BASE = process.env.NEXT_PUBLIC_API_BASE_URL || (BASE_PATH ? `${BASE_PATH}/backend` : "/backend");

export type User = { id: number; email: string; display_name: string; created_at: string };
export type AuthResult = { user: User; csrf_token: string; expires_in: number; session_id: number };
export type Conversation = { id: number; title: string; created_at: string; updated_at: string };
export type Message = {
  id: number;
  conversation_id: number;
  role: "user" | "assistant" | "system";
  content: string;
  model_slug: string | null;
  created_at: string;
};
export type ConversationDetail = Conversation & { messages: Message[] };
export type MessageWriteResult = { message: Message; conversation_updated_at: string; notice: string };
export type Session = {
  id: number;
  device_name: string;
  platform: string | null;
  ip_address: string | null;
  created_at: string;
  last_active_at: string;
  expires_at: string;
  current: boolean;
};
export type RevokeResult = { revoked: number; message: string };
export type ModelInfo = {
  slug: string;
  label: string;
  provider: string;
  provider_label: string;
  configured: boolean;
  free_tier: boolean;
  note: string;
  docs: string;
  key_env: string;
};
export type ModelCatalog = {
  models: ModelInfo[];
  providers: { id: string; label: string; configured: boolean; key_env: string; models: string[] }[];
  configured_count: number;
  total_count: number;
  note: string;
};
export type UsageSummary = {
  by_model: {
    model_slug: string;
    calls: number;
    prompt_tokens: number;
    completion_tokens: number;
    avg_latency_ms: number | null;
  }[];
  recent: {
    model_slug: string;
    provider: string;
    status: string;
    prompt_tokens: number | null;
    completion_tokens: number | null;
    usage_source: string;
    latency_ms: number | null;
    fallback_from: string | null;
    created_at: string;
    error: string | null;
  }[];
  cost_note: string;
  model_count: number;
};
export type MemoryCategory = "core" | "preference" | "project" | "experience" | "knowledge" | "task";
export type MemoryItem = {
  id: number;
  category: MemoryCategory;
  category_label: string;
  title: string;
  content: string;
  importance: number;
  status: "active" | "pending_consent" | "archived";
  sensitive: boolean;
  sensitive_kind: string | null;
  source_type: string;
  source_conversation_id: number | null;
  source_message_id: number | null;
  source_excerpt: string | null;
  confidence: number;
  merged_count: number;
  retrieval_count: number;
  last_retrieved_at: string | null;
  created_at: string;
  updated_at: string;
};
export type MemoryListResult = {
  memories: MemoryItem[];
  total: number;
  counts_by_category: Partial<Record<MemoryCategory, number>>;
  pending_consent: number;
};
export type MemorySettings = {
  auto_memory_enabled: boolean;
  sensitive_auto_save: boolean;
  max_inject_chars: number;
  updated_at: string;
};
export type MemorySettingsResult = {
  settings: MemorySettings;
  categories: { key: MemoryCategory; label: string }[];
};
export type MemoryAuditItem = { id: number; memory_id: number | null; action: string; detail: string | null; created_at: string };
export type KnowledgeFile = {
  id: number;
  filename: string;
  ext: string;
  mime: string;
  size_bytes: number;
  sha256: string;
  status: "pending" | "ready" | "failed";
  error: string | null;
  text_chars: number;
  chunk_count: number;
  page_count: number | null;
  injection_flags: number;
  injection_note: string | null;
  has_analysis: boolean;
  analyzed_at: string | null;
  created_at: string;
  updated_at: string;
  preview?: string;
  analysis?: string | null;
};
export type KnowledgeList = {
  files: KnowledgeFile[];
  total: number;
  listed_size_bytes: number;
  max_file_bytes: number;
  allowed_ext: string[];
};
export type KnowledgeHit = {
  file_id: number;
  filename: string;
  chunk_idx: number;
  score: number;
  snippet: string;
  date_unknown?: boolean | null;
  source?: SourceBrief | null;
};
export type PaymentEstimate = { available: boolean; usd: number | null; input_tokens: number; output_tokens: number; note: string; source: string | null };
export type PaymentRequired = { type: "payment_required"; message: string; model: string; label: string; estimate: PaymentEstimate; requires: string };
export type StreamHandler = {
  onMeta?: (meta: {
    model: string; label: string; fallback_from: string | null; notice?: string;
    memory_used?: { id: number; title: string }[];
    knowledge_used?: { file_id: number; filename: string; chunk_idx: number; score: number }[];
    knowledge_injected_chars?: number;
  }) => void;
  onDelta?: (text: string) => void;
  onUsage?: (usage: { prompt_tokens: number | null; completion_tokens: number | null; latency_ms: number; memory_count?: number; knowledge_count?: number; memory_saved?: { action: string; title: string; status: string }[] }) => void;
  onWarning?: (message: string) => void;
  onError?: (message: string) => void;
  onPaymentRequired?: (info: PaymentRequired) => void;
  onEvidence?: (ev: EvidenceEvent) => void;
  onTruth?: (ev: TruthEvent) => void;
  onDone?: () => void;
};

// ---- 真实性机制 T1：来源登记与证据读取 ----
export type SourceStatus = "registered" | "reachable" | "identity_verified";
export type SourceBrief = {
  id: number;
  kind: string;
  title: string | null;
  publisher: string | null;
  url: string | null;
  source_status: SourceStatus;
  source_status_label: string;
  trust_level: number;
  trust_level_meaning: string;
};
export type SourceItem = SourceBrief & {
  file_id: number | null;
  visibility: string;
  published_at: string | null;
  valid_days: number | null;
  valid_until: string | null;
  expires_at: string | null;
  stale: boolean;
  date_unknown: boolean;
  status: string;
  note: string | null;
  owned: boolean;
  created_at: string;
  updated_at: string;
};
export type SourcesList = {
  items: SourceItem[];
  disclosure: { source_status_note: string; unregistered_doc_label: string };
};
export type SourceCreateIn = {
  kind: string;
  title?: string | null;
  publisher?: string | null;
  url?: string | null;
  file_id?: number | null;
  published_at?: string | null;
  valid_days?: number | null;
  valid_until?: string | null;
  trust_level?: number;
  note?: string | null;
};
export type MessageEvidence = {
  message_id: number;
  verdict: string | null;
  truth_verdict: string | null;
  claims: {
    idx: number;
    text: string;
    claim_type: string;
    evidence_markers: string[];
    verifier_status: string;
    verifier_note: string | null;
  }[];
  evidence: {
    marker: string;
    quote: string;
    chunk_idx: number | null;
    score: number | null;
    file: { id: number; filename: string; source_label: string } | null;
    source: SourceBrief | null;
  }[];
  disclosure: { literal_match_meaning: string; registered_meaning: string };
};

// ---- 真实性机制 T2：聊天主链路的证据与断言 ----
export type EvidenceEventItem = {
  marker: string;
  title: string;
  filename: string;
  chunk_idx: number;
  publisher: string | null;
  source_status_label: string;
  stale: boolean;
  score: number;
  quote: string;
};
export type EvidenceEvent = {
  status: "ok" | "empty" | "error" | "timeout" | "no_channel";
  elapsed_ms: number;
  error_kind: string | null;
  degraded: boolean;
  note: string;
  injected: boolean;
  items: EvidenceEventItem[];
};
export type TruthClaimView = {
  text: string;
  claim_type?: string;
  claim_type_label?: string;
  evidence_markers: string[];
  verifier_status: string;
  verifier_note: string | null;
};
export type TruthEvent = {
  verdict: string;
  verdict_label: string;
  message_id: number | null;
  claims: TruthClaimView[];
};
export type ConversationTruthItem = {
  message_id: number;
  truth_verdict: string | null;
  verdict_label: string;
  evidence: { marker: string; title: string; source_label: string | null; quote: string }[];
  claims: TruthClaimView[];
};
export type ConversationTruth = { conversation_id: number; items: ConversationTruthItem[] };

export class ApiError extends Error {
  status: number;
  constructor(status: number, message: string) {
    super(message);
    this.status = status;
  }
}


// ---- 第八阶段：设备任务中心 ----
export type DeviceKind = {
  kind: string;
  label: string;
  risk: "read" | "write" | "destructive";
  risk_label?: string;
  required: string[];
  desc: string;
  needs_approval: boolean;
  needs_confirm?: boolean;
};
export type Device = {
  id: number;
  name: string;
  platform: string | null;
  agent_version: string | null;
  capabilities: string[];
  online: boolean;
  revoked: boolean;
  last_seen_at: string | null;
  created_at: string;
  pending_approval: number;
};
export type DeviceExecutor = {
  cloud_protocol: "ready" | "unavailable";
  windows_bridge: "not_implemented" | "ready";
  can_control_computer: boolean;
  explain: string;
};
export type DeviceCommandPolicy = {
  max_chars: number;
  dangerous_capability: string;
  catalog: Record<string, { tier: "read" | "dangerous"; max_args: number; desc: string }>;
  forbidden_chars: string;
  note: string;
};
export type DeviceList = {
  devices: Device[];
  kinds: DeviceKind[];
  online_window_s: number;
  pair_code_ttl_minutes: number;
  risk_labels?: Record<string, string>;
  approval_ttl_minutes?: number;
  max_read_attempts?: number;
  executor?: DeviceExecutor;
  command_policy?: DeviceCommandPolicy;
  note: string;
};
export type PairCode = { code: string; expires_at: string; ttl_minutes: number; note: string };
export type DeviceTask = {
  task_uid: string;
  device_id: number;
  kind: string;
  kind_label: string;
  title: string;
  payload: Record<string, unknown>;
  risk: "read" | "write" | "destructive";
  risk_label?: string;
  status: string;
  status_label: string;
  needs_approval: boolean;
  result: string | null;
  error: string | null;
  exit_code: number | null;
  approval_note: string | null;
  attempts?: number;
  deadline_at?: string | null;
  approval_expires_at?: string | null;
  created_at: string;
  approved_at: string | null;
  started_at: string | null;
  finished_at: string | null;
};
export type DeviceTaskList = { tasks: DeviceTask[]; statuses: Record<string, string> };

// ---- CSRF 双提交：token 在非 HttpOnly cookie 里，写请求必须回填到请求头 ----
export function csrfToken(): string {
  if (typeof document === "undefined") return "";
  const hit = document.cookie.split("; ").find((row) => row.startsWith("yanai_csrf="));
  return hit ? decodeURIComponent(hit.slice("yanai_csrf=".length)) : "";
}

const UNSAFE = new Set(["POST", "PUT", "PATCH", "DELETE"]);

let refreshing: Promise<boolean> | null = null;

async function tryRefresh(): Promise<boolean> {
  if (!refreshing) {
    refreshing = (async () => {
      try {
        const res = await fetch(`${BASE}/api/v1/auth/refresh`, {
          method: "POST",
          credentials: "include",
          headers: { "X-CSRF-Token": csrfToken() },
        });
        return res.ok;
      } catch {
        return false;
      } finally {
        setTimeout(() => {
          refreshing = null;
        }, 0);
      }
    })();
  }
  return refreshing;
}

async function request<T>(path: string, init: RequestInit = {}, withAuth = true, retry = true): Promise<T> {
  const method = (init.method || "GET").toUpperCase();
  const isForm = typeof FormData !== "undefined" && init.body instanceof FormData;
  const headers: Record<string, string> = {
    ...(isForm ? {} : { "Content-Type": "application/json" }),
    ...(init.headers as Record<string, string> | undefined),
  };
  if (isForm) delete headers["Content-Type"];
  if (UNSAFE.has(method)) headers["X-CSRF-Token"] = csrfToken();

  let res: Response;
  try {
    // credentials: include 让浏览器自动携带 HttpOnly 的 access/refresh cookie
    res = await fetch(`${BASE}${path}`, { ...init, headers, cache: "no-store", credentials: "include" });
  } catch {
    throw new ApiError(0, "无法连接后端服务，请确认 FastAPI 已启动（默认 8000 端口）。");
  }

  // access token 过期时自动用 refresh 换新，再重放一次原请求
  if (withAuth && res.status === 401 && retry && !path.startsWith("/api/v1/auth/refresh")) {
    if (await tryRefresh()) return request<T>(path, init, withAuth, false);
  }

  if (res.status === 204) return undefined as T;
  const text = await res.text();
  let payload: unknown = null;
  if (text) {
    try {
      payload = JSON.parse(text);
    } catch {
      payload = { detail: text.slice(0, 200) };
    }
  }
  if (!res.ok) {
    const detail = (payload as { detail?: unknown })?.detail;
    const message =
      typeof detail === "string"
        ? detail
        : Array.isArray(detail)
          ? detail.map((d) => (d as { msg?: string }).msg ?? "").join("；")
          : `请求失败（HTTP ${res.status}）`;
    throw new ApiError(res.status, message);
  }
  return payload as T;
}

function deviceName(): string {
  if (typeof navigator === "undefined") return "unknown";
  const ua = navigator.userAgent;
  if (/iPhone|iPad/i.test(ua)) return "iPhone / iPad";
  if (/Android/i.test(ua)) return "Android 手机";
  if (/Windows/i.test(ua)) return "Windows 电脑";
  if (/Mac OS X/i.test(ua)) return "Mac 电脑";
  if (/Linux/i.test(ua)) return "Linux 电脑";
  return "浏览器";
}

function devicePlatform(): string {
  if (typeof navigator === "undefined") return "Web";
  const ua = navigator.userAgent;
  if (/iPhone|iPad/i.test(ua)) return "iOS";
  if (/Android/i.test(ua)) return "Android";
  if (/Windows/i.test(ua)) return "Windows";
  if (/Mac OS X/i.test(ua)) return "macOS";
  if (/Linux/i.test(ua)) return "Linux";
  return "Web";
}

const deviceHeaders = () => ({
  "X-Device-Name": encodeURIComponent(deviceName()),
  "X-Device-Platform": devicePlatform(),
});


export type ThemeId = "deep-space" | "glass" | "future-blue" | "silver";
export type WallpaperId = "nebula" | "aurora" | "grid" | "none" | "custom";
export type Preferences = {
  theme: ThemeId;
  wallpaper: WallpaperId;
  has_custom_wallpaper: boolean;
  brightness: number;
  blur: number;
  transparency: number;
  sidebar_collapsed: boolean;
  updated_at: string;
  themes: { id: ThemeId; label: string; tone: "dark" | "light" }[];
  wallpapers: { id: WallpaperId; label: string }[];
};
export type PreferencePatch = {
  theme?: ThemeId; wallpaper?: WallpaperId; brightness?: number;
  blur?: number; transparency?: number; sidebar_collapsed?: boolean;
};

export const api = {
  register: (email: string, password: string, display_name?: string) =>
    request<AuthResult>("/api/v1/auth/register", {
      method: "POST",
      body: JSON.stringify({ email, password, display_name }),
      headers: deviceHeaders(),
    }, false),
  login: (email: string, password: string) =>
    request<AuthResult>("/api/v1/auth/login", {
      method: "POST",
      body: JSON.stringify({ email, password }),
      headers: deviceHeaders(),
    }, false),
  logout: () => request<{ ok: boolean; message: string }>("/api/v1/auth/logout", { method: "POST" }),
  me: () => request<User>("/api/v1/auth/me"),
  changePassword: (current_password: string, new_password: string) =>
    request<{ ok: boolean; revoked_others: number; message: string }>("/api/v1/auth/change-password", {
      method: "POST",
      body: JSON.stringify({ current_password, new_password }),
    }),
  listSessions: () => request<Session[]>("/api/v1/sessions"),
  revokeSession: (id: number) => request<RevokeResult>(`/api/v1/sessions/${id}`, { method: "DELETE" }),
  revokeOthers: () => request<RevokeResult>("/api/v1/sessions/revoke-others", { method: "POST" }),
  revokeAll: () => request<RevokeResult>("/api/v1/sessions/revoke-all", { method: "POST" }),
  getPreferences: () => request<Preferences>("/api/v1/preferences"),
  updatePreferences: (patch: PreferencePatch) =>
    request<Preferences>("/api/v1/preferences", { method: "PUT", body: JSON.stringify(patch) }),
  uploadWallpaper: (file: File) => {
    const fd = new FormData();
    fd.append("file", file);
    return request<Preferences>("/api/v1/preferences/wallpaper", { method: "POST", body: fd });
  },
  deleteWallpaper: () => request<Preferences>("/api/v1/preferences/wallpaper", { method: "DELETE" }),
  wallpaperUrl: () => `${BASE}/api/v1/preferences/wallpaper`,
  listDevices: () => request<DeviceList>("/api/v1/devices"),
  createPairCode: () => request<PairCode>("/api/v1/devices/pair-code", { method: "POST" }),
  revokeDevice: (id: number) => request<{ device_id: number; revoked: boolean }>(`/api/v1/devices/${id}`, { method: "DELETE" }),
  listDeviceTasks: (params: { deviceId?: number; status?: string; limit?: number } = {}) => {
    const qs = new URLSearchParams();
    if (params.deviceId) qs.set("device_id", String(params.deviceId));
    if (params.status) qs.set("status", params.status);
    if (params.limit) qs.set("limit", String(params.limit));
    const tail = qs.toString();
    return request<DeviceTaskList>(`/api/v1/devices/tasks${tail ? `?${tail}` : ""}`);
  },
  submitDeviceTask: (deviceId: number, body: { kind: string; title?: string; payload: Record<string, unknown> }) =>
    request<DeviceTask>(`/api/v1/devices/${deviceId}/tasks`, { method: "POST", body: JSON.stringify(body) }),
  approveDeviceTask: (uid: string, note?: string, confirm?: boolean) =>
    request<DeviceTask>(`/api/v1/devices/tasks/${uid}/approve`, {
      method: "POST",
      body: JSON.stringify({ note: note ?? null, confirm: confirm === true }),
    }),
  rejectDeviceTask: (uid: string, note?: string) =>
    request<DeviceTask>(`/api/v1/devices/tasks/${uid}/reject`, { method: "POST", body: JSON.stringify({ note: note ?? null }) }),
  cancelDeviceTask: (uid: string) =>
    request<DeviceTask>(`/api/v1/devices/tasks/${uid}/cancel`, { method: "POST" }),
  listModels: () => request<ModelCatalog>("/api/v1/models"),
  usageSummary: () => request<UsageSummary>("/api/v1/usage/summary"),
  dbHealth: () => request<{ ok: boolean; tables: Record<string, number> | null; error: string | null }>(
    "/api/v1/health/db", {}, false),
  listConversations: () => request<Conversation[]>("/api/v1/conversations"),
  createConversation: (title?: string) =>
    request<Conversation>("/api/v1/conversations", { method: "POST", body: JSON.stringify({ title }) }),
  getConversation: (id: number) => request<ConversationDetail>(`/api/v1/conversations/${id}`),
  deleteConversation: (id: number) => request<void>(`/api/v1/conversations/${id}`, { method: "DELETE" }),
  listMemories: (params: { category?: string; q?: string; status?: string; limit?: number } = {}) => {
    const qs = new URLSearchParams();
    Object.entries(params).forEach(([k, v]) => { if (v !== undefined && v !== "" && v !== null) qs.set(k, String(v)); });
    const tail = qs.toString();
    return request<MemoryListResult>(`/api/v1/memory${tail ? `?${tail}` : ""}`);
  },
  createMemory: (body: { category: string; title: string; content: string; importance?: number }) =>
    request<MemoryItem>("/api/v1/memory", { method: "POST", body: JSON.stringify(body) }),
  getMemory: (id: number) => request<MemoryItem & { source: { conversation_id: number | null; message_id: number | null; excerpt: string | null } }>(`/api/v1/memory/${id}`),
  updateMemory: (id: number, body: { title?: string; content?: string; category?: string; importance?: number }) =>
    request<MemoryItem>(`/api/v1/memory/${id}`, { method: "PATCH", body: JSON.stringify(body) }),
  deleteMemory: (id: number) => request<{ deleted: number; ok: boolean }>(`/api/v1/memory/${id}`, { method: "DELETE" }),
  mergeMemories: (ids: number[], target_id: number) =>
    request<MemoryItem>("/api/v1/memory/merge", { method: "POST", body: JSON.stringify({ ids, target_id }) }),
  approveMemory: (id: number) => request<{ ok: boolean; status: string; memory?: MemoryItem }>(`/api/v1/memory/${id}/approve`, { method: "POST" }),
  rejectMemory: (id: number) => request<{ deleted: number; ok: boolean }>(`/api/v1/memory/${id}/reject`, { method: "POST" }),
  memorySettings: () => request<MemorySettingsResult>("/api/v1/memory/settings"),
  updateMemorySettings: (body: { auto_memory_enabled?: boolean; sensitive_auto_save?: boolean; max_inject_chars?: number }) =>
    request<MemorySettings>("/api/v1/memory/settings", { method: "PATCH", body: JSON.stringify(body) }),
  memoryAudit: () => request<MemoryAuditItem[]>("/api/v1/memory/audit"),
  previewRetrieve: (q: string) => request<{ query: string; injected_chars: number; memory_count: number; used: { id: number; title: string }[]; context: string }>(`/api/v1/memory/retrieve?q=${encodeURIComponent(q)}`),
  listKnowledgeFiles: (params: { q?: string; ext?: string } = {}) => {
    const qs = new URLSearchParams();
    Object.entries(params).forEach(([k, v]) => { if (v) qs.set(k, v); });
    const tail = qs.toString();
    return request<KnowledgeList>(`/api/v1/knowledge/files${tail ? `?${tail}` : ""}`);
  },
  uploadKnowledgeFile: (file: File) => {
    const form = new FormData();
    form.append("file", file);
    return request<KnowledgeFile & { duplicated: boolean; message?: string }>("/api/v1/knowledge/files", {
      method: "POST",
      body: form,
      headers: {}, // 交给浏览器自己带 multipart boundary
    });
  },
  getKnowledgeFile: (id: number) => request<KnowledgeFile>(`/api/v1/knowledge/files/${id}`),
  deleteKnowledgeFile: (id: number) => request<{ deleted: number; ok: boolean; stored_removed: boolean }>(
    `/api/v1/knowledge/files/${id}`, { method: "DELETE" }),
  searchKnowledge: (q: string) => request<{ query: string; count: number; hits: KnowledgeHit[] }>(
    `/api/v1/knowledge/search?q=${encodeURIComponent(q)}`),
  knowledgeDownloadUrl: (id: number) => `${BASE}/api/v1/knowledge/files/${id}/download`,
  listSources: () => request<SourcesList>(`/api/v1/sources`),
  createSource: (body: SourceCreateIn) =>
    request<SourceItem>(`/api/v1/sources`, { method: "POST", body: JSON.stringify(body) }),
  patchSource: (id: number, body: Partial<SourceCreateIn>) =>
    request<SourceItem>(`/api/v1/sources/${id}`, { method: "PATCH", body: JSON.stringify(body) }),
  deleteSource: (id: number) =>
    request<{ id: number; status: string }>(`/api/v1/sources/${id}`, { method: "DELETE" }),
  getMessageEvidence: (messageId: number) =>
    request<MessageEvidence>(`/api/v1/evidence/messages/${messageId}`),
  messageTruth: (messageId: number) =>
    request<MessageEvidence & { verdict_label?: string }>(`/api/v1/chat/messages/${messageId}/truth`),
  conversationTruth: (conversationId: number) =>
    request<ConversationTruth>(`/api/v1/chat/conversations/${conversationId}/truth`),
  sendMessage: (id: number, content: string) =>
    request<MessageWriteResult>(`/api/v1/conversations/${id}/messages`, {
      method: "POST",
      body: JSON.stringify({ content }),
    }),
};

// 流式对话：POST 一次，逐块读 SSE（fetch + ReadableStream），不走 EventSource（需要 POST + 请求头）
export async function streamChat(
  conversationId: number,
  content: string,
  modelSlug: string,
  handlers: StreamHandler,
  opts: { confirmPaid?: boolean; maxCostUsd?: number } = {},
): Promise<void> {
  const res = await fetch(`${BASE}/api/v1/chat/stream`, {
    method: "POST",
    credentials: "include",
    headers: { "Content-Type": "application/json", "X-CSRF-Token": csrfToken() },
    body: JSON.stringify({
      conversation_id: conversationId, content, model_slug: modelSlug,
      confirm_paid: opts.confirmPaid ?? false,
      max_cost_usd: opts.maxCostUsd ?? null,
    }),
  });

  if (!res.ok || !res.body) {
    const text = await res.text().catch(() => "");
    let message = `模型调用失败（HTTP ${res.status}）`;
    try {
      const parsed = JSON.parse(text);
      if (res.status === 402 && parsed.detail && parsed.detail.type === "payment_required") {
        handlers.onPaymentRequired?.(parsed.detail as PaymentRequired);
        return;
      }
      if (parsed.detail && typeof parsed.detail === "object" && parsed.detail.message) message = parsed.detail.message;
      else if (typeof parsed.detail === "string") message = parsed.detail;
    } catch {
      /* 保留默认提示 */
    }
    handlers.onError?.(message);
    return;
  }

  const reader = res.body.getReader();
  const decoder = new TextDecoder();
  let buffer = "";
  while (true) {
    const { value, done } = await reader.read();
    if (done) break;
    buffer += decoder.decode(value, { stream: true });
    const parts = buffer.split("\n\n");
    buffer = parts.pop() ?? "";
    for (const part of parts) {
      const line = part.split("\n").find((l) => l.startsWith("data: "));
      if (!line) continue;
      let evt: Record<string, unknown>;
      try {
        evt = JSON.parse(line.slice(6));
      } catch {
        continue;
      }
      switch (evt.type) {
        case "meta":
          handlers.onMeta?.(evt as never);
          break;
        case "delta":
          handlers.onDelta?.(String(evt.text ?? ""));
          break;
        case "usage":
          handlers.onUsage?.(evt as never);
          break;
        case "evidence":
          handlers.onEvidence?.(evt as never);
          break;
        case "truth":
          handlers.onTruth?.(evt as never);
          break;
        case "warning":
          handlers.onWarning?.(String(evt.message ?? ""));
          break;
        case "error":
          handlers.onError?.(String(evt.message ?? "模型调用失败"));
          break;
        case "done":
          handlers.onDone?.();
          break;
        default:
          break;
      }
    }
  }
}


export type AnalyzeHandler = {
  onMeta?: (meta: { file: string; model: string; label: string; injection_flags?: string[]; notice?: string }) => void;
  onDelta?: (text: string) => void;
  onUsage?: (u: { prompt_tokens: number | null; completion_tokens: number | null; latency_ms: number; memory?: { action: string; id: number } | null }) => void;
  onWarning?: (message: string) => void;
  onError?: (message: string) => void;
  onPaymentRequired?: (info: PaymentRequired) => void;
  onDone?: (partial: boolean) => void;
};

// AI 文档分析：与聊天同款 SSE，但请求体带文件 id 与关注点
export async function analyzeKnowledgeFile(
  fileId: number,
  opts: { modelSlug: string; focus?: string; confirmPaid?: boolean; maxCostUsd?: number; saveToMemory?: boolean },
  handlers: AnalyzeHandler,
): Promise<void> {
  const res = await fetch(`${BASE}/api/v1/knowledge/files/${fileId}/analyze`, {
    method: "POST",
    credentials: "include",
    headers: { "Content-Type": "application/json", "X-CSRF-Token": csrfToken() },
    body: JSON.stringify({
      model_slug: opts.modelSlug,
      focus: opts.focus || null,
      confirm_paid: opts.confirmPaid ?? false,
      max_cost_usd: opts.maxCostUsd ?? null,
      save_to_memory: opts.saveToMemory ?? false,
    }),
  });

  if (!res.ok || !res.body) {
    const text = await res.text().catch(() => "");
    let message = `文档分析失败（HTTP ${res.status}）`;
    try {
      const parsed = JSON.parse(text);
      if (res.status === 402 && parsed.detail?.type === "payment_required") {
        handlers.onPaymentRequired?.(parsed.detail as PaymentRequired);
        return;
      }
      if (typeof parsed.detail === "string") message = parsed.detail;
      else if (parsed.detail?.message) message = parsed.detail.message;
    } catch {
      /* 保留默认提示 */
    }
    handlers.onError?.(message);
    return;
  }

  const reader = res.body.getReader();
  const decoder = new TextDecoder();
  let buffer = "";
  while (true) {
    const { value, done } = await reader.read();
    if (done) break;
    buffer += decoder.decode(value, { stream: true });
    const parts = buffer.split("\n\n");
    buffer = parts.pop() ?? "";
    for (const part of parts) {
      const line = part.split("\n").find((l) => l.startsWith("data: "));
      if (!line) continue;
      let evt: Record<string, unknown>;
      try {
        evt = JSON.parse(line.slice(6));
      } catch {
        continue;
      }
      switch (evt.type) {
        case "meta": handlers.onMeta?.(evt as never); break;
        case "delta": handlers.onDelta?.(String(evt.text ?? "")); break;
        case "usage": handlers.onUsage?.(evt as never); break;
        case "warning": handlers.onWarning?.(String(evt.message ?? "")); break;
        case "error": handlers.onError?.(String(evt.message ?? "")); break;
        case "done": handlers.onDone?.(Boolean(evt.partial)); break;
        default: break;
      }
    }
  }
}
