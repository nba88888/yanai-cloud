// 默认走 Next 同源代理 /backend，避免浏览器跨域；如需直连后端可用环境变量覆盖
const BASE = process.env.NEXT_PUBLIC_API_BASE_URL || "/backend";
const TOKEN_KEY = "yanai.token";

export type User = { id: number; email: string; display_name: string; created_at: string };
export type TokenOut = { access_token: string; token_type: string; expires_in: number; user: User };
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

export class ApiError extends Error {
  status: number;
  constructor(status: number, message: string) {
    super(message);
    this.status = status;
  }
}

export function getToken(): string | null {
  if (typeof window === "undefined") return null;
  return window.localStorage.getItem(TOKEN_KEY);
}

export function setToken(token: string | null) {
  if (typeof window === "undefined") return;
  if (token) window.localStorage.setItem(TOKEN_KEY, token);
  else window.localStorage.removeItem(TOKEN_KEY);
}

async function request<T>(path: string, init: RequestInit = {}, withAuth = true): Promise<T> {
  const headers: Record<string, string> = {
    "Content-Type": "application/json",
    ...(init.headers as Record<string, string> | undefined),
  };
  if (withAuth) {
    const token = getToken();
    if (token) headers.Authorization = `Bearer ${token}`;
  }
  let res: Response;
  try {
    res = await fetch(`${BASE}${path}`, { ...init, headers, cache: "no-store" });
  } catch {
    throw new ApiError(0, "无法连接后端服务，请确认 FastAPI 已启动（默认 8000 端口）。");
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

export const api = {
  register: (email: string, password: string, display_name?: string) =>
    request<TokenOut>("/api/v1/auth/register", {
      method: "POST",
      body: JSON.stringify({ email, password, display_name }),
      headers: { "X-Device-Name": encodeURIComponent(deviceName()) },
    }, false),
  login: (email: string, password: string) =>
    request<TokenOut>("/api/v1/auth/login", {
      method: "POST",
      body: JSON.stringify({ email, password }),
      headers: { "X-Device-Name": encodeURIComponent(deviceName()) },
    }, false),
  me: () => request<User>("/api/v1/auth/me"),
  dbHealth: () => request<{ ok: boolean; tables: Record<string, number> | null; error: string | null }>(
    "/api/v1/health/db", {}, false),
  listConversations: () => request<Conversation[]>("/api/v1/conversations"),
  createConversation: (title?: string) =>
    request<Conversation>("/api/v1/conversations", { method: "POST", body: JSON.stringify({ title }) }),
  getConversation: (id: number) => request<ConversationDetail>(`/api/v1/conversations/${id}`),
  deleteConversation: (id: number) =>
    request<void>(`/api/v1/conversations/${id}`, { method: "DELETE" }),
  sendMessage: (id: number, content: string) =>
    request<MessageWriteResult>(`/api/v1/conversations/${id}/messages`, {
      method: "POST",
      body: JSON.stringify({ content }),
    }),
};

function deviceName(): string {
  if (typeof navigator === "undefined") return "unknown";
  const ua = navigator.userAgent;
  const mobile = /Mobi|Android|iPhone/i.test(ua);
  return mobile ? "移动端浏览器" : "桌面浏览器";
}
