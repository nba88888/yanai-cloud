// 默认走 Next 同源代理 /backend，避免浏览器跨域；如需直连后端可用环境变量覆盖
const BASE = process.env.NEXT_PUBLIC_API_BASE_URL || "/backend";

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

export class ApiError extends Error {
  status: number;
  constructor(status: number, message: string) {
    super(message);
    this.status = status;
  }
}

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
  const headers: Record<string, string> = {
    "Content-Type": "application/json",
    ...(init.headers as Record<string, string> | undefined),
  };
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
  dbHealth: () => request<{ ok: boolean; tables: Record<string, number> | null; error: string | null }>(
    "/api/v1/health/db", {}, false),
  listConversations: () => request<Conversation[]>("/api/v1/conversations"),
  createConversation: (title?: string) =>
    request<Conversation>("/api/v1/conversations", { method: "POST", body: JSON.stringify({ title }) }),
  getConversation: (id: number) => request<ConversationDetail>(`/api/v1/conversations/${id}`),
  deleteConversation: (id: number) => request<void>(`/api/v1/conversations/${id}`, { method: "DELETE" }),
  sendMessage: (id: number, content: string) =>
    request<MessageWriteResult>(`/api/v1/conversations/${id}/messages`, {
      method: "POST",
      body: JSON.stringify({ content }),
    }),
};
