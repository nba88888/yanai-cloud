/**
 * 盐AI 原生客户端 API 客户端。
 *
 * 认证：登录后把 access_token 存进 SecureStore，之后所有请求带 Authorization: Bearer。
 * 这样手机上不依赖 Cookie 罐，也不受 Web 的 CSRF 双提交约束（后端对 Bearer 请求豁免）。
 */
import { fetch as expoFetch } from "expo/fetch";
import * as SecureStore from "expo-secure-store";
import {
  ApiBaseConfigError as ConfigError,
  isLoopbackUrl,
  validateProductionApiBase,
  normalizeBase,
  validateServerBase,
  probeConnection,
  probeWithRetry,
  resolveApiBase,
  resolveRuntimeBase,
  type ApiBaseInfo,
  type ConnectionProbeResult,
} from "./config";

import type {
  AuthResult,
  Conversation,
  ConversationDetail,
  ConversationTruthItem,
  KnowledgeFile,
  Message,
  ModelCatalog,
  User,
} from "./types";
import { SseDecoder, type ChatEvent } from "./sse";

const TOKEN_KEY = "yanai.access_token";
const SERVER_KEY = "yanai.api_base";

const BUILD_BASE = normalizeBase(process.env.EXPO_PUBLIC_API_BASE ?? "");
const IS_DEV = typeof __DEV__ !== "undefined" ? __DEV__ : true;

let runtimeBase: string | null = null;

/** 当前生效的服务器地址：运行时配置优先，其次构建期注入；开发环境才允许回环兜底。 */
export function apiBase(): string {
  return resolveRuntimeBase(runtimeBase, BUILD_BASE, IS_DEV, () => resolveApiBase({}).baseUrl);
}

export function apiBaseInfo(): ApiBaseInfo {
  const base = apiBase();
  if (base) {
    const loopback = isLoopbackUrl(base);
    return {
      baseUrl: base,
      source: BUILD_BASE === base ? "env" : "runtime",
      isLoopback: loopback,
      warning: loopback ? "当前服务器地址是回环地址，真机无法连接。" : null,
    };
  }
  return {
    baseUrl: "",
    source: "unset",
    isLoopback: false,
    warning: "尚未配置服务器地址，请先填写正式 HTTPS 地址。",
  };
}

/** 从安全存储恢复用户配置的服务器地址。 */
export async function loadServerBase(): Promise<string | null> {
  const stored = (await SecureStore.getItemAsync(SERVER_KEY)) ?? "";
  runtimeBase = stored ? normalizeBase(stored) : null;
  return runtimeBase;
}

/** 保存用户填写的正式服务器地址（拒绝回环地址）。 */
export async function saveServerBase(raw: string): Promise<void> {
  const base = validateServerBase(raw);
  runtimeBase = base;
  await SecureStore.setItemAsync(SERVER_KEY, base);
}

export async function clearServerBase(): Promise<void> {
  runtimeBase = null;
  await SecureStore.deleteItemAsync(SERVER_KEY);
}

/** 启动校验：没有可用服务器地址时返回 false（fail closed，不进入登录流程）。 */
export function hasServerBase(): boolean {
  return apiBase().length > 0;
}

/** 启动时连接正式服务器（带重试）；没有内置地址时直接判定为配置缺失。 */
export async function connectWithRetry(
  onAttempt?: (info: { attempt: number; total: number; error: string }) => void,
): Promise<{ ok: boolean; error?: string; attempts: number; latencyMs?: number; status?: string }> {
  const base = apiBase();
  if (!base) {
    return { ok: false, attempts: 0, error: "安装包未内置服务器地址" };
  }
  if (!IS_DEV) {
    // 正式包：地址必须是 https 公网域名，否则判定为构建配置错误，不发请求
    try {
      validateProductionApiBase(base);
    } catch (error) {
      const message = error instanceof Error ? error.message : String(error);
      return { ok: false, attempts: 0, error: `服务器地址配置无效：${message}` };
    }
  }
  return probeWithRetry(base, (url, init) => expoFetch(url, init) as unknown as Promise<{
    ok: boolean;
    status: number;
    json: () => Promise<unknown>;
  }>, { onAttempt });
}

/** 登录页/设置页用的连接检测：真实请求 /health。 */
export async function checkServer(): Promise<ConnectionProbeResult> {
  const base = apiBase();
  if (!base) return { ok: false, error: "尚未配置服务器地址" };
  return probeConnection(base, (url, init) => expoFetch(url, init) as unknown as Promise<{
    ok: boolean;
    status: number;
    json: () => Promise<unknown>;
  }>);
}

export { ConfigError as ApiBaseConfigError };

export class ApiError extends Error {
  status: number;
  detail: unknown;
  constructor(status: number, message: string, detail?: unknown) {
    super(message);
    this.status = status;
    this.detail = detail;
  }
}

let memoryToken: string | null = null;
let onUnauthorized: (() => void) | null = null;

export function setUnauthorizedHandler(fn: (() => void) | null): void {
  onUnauthorized = fn;
}

export async function loadToken(): Promise<string | null> {
  if (memoryToken) return memoryToken;
  memoryToken = (await SecureStore.getItemAsync(TOKEN_KEY)) ?? null;
  return memoryToken;
}

export async function saveToken(token: string): Promise<void> {
  memoryToken = token;
  await SecureStore.setItemAsync(TOKEN_KEY, token);
}

export async function clearToken(): Promise<void> {
  memoryToken = null;
  await SecureStore.deleteItemAsync(TOKEN_KEY);
}

async function authHeaders(extra: Record<string, string> = {}): Promise<Record<string, string>> {
  const token = await loadToken();
  return token ? { ...extra, Authorization: `Bearer ${token}` } : extra;
}

async function parseError(res: Response): Promise<ApiError> {
  const text = await res.text().catch(() => "");
  let message = `请求失败（HTTP ${res.status}）`;
  let detail: unknown = undefined;
  try {
    const parsed = JSON.parse(text);
    detail = parsed.detail ?? parsed;
    if (typeof parsed.detail === "string") message = parsed.detail;
    else if (parsed.detail?.message) message = parsed.detail.message;
  } catch {
    if (text.trim()) message = text.slice(0, 200);
  }
  if (res.status === 401) onUnauthorized?.();
  return new ApiError(res.status, message, detail);
}

async function request<T>(
  path: string,
  init: { method?: string; body?: string; headers?: Record<string, string> } = {},
): Promise<T> {
  const headers = await authHeaders({ "Content-Type": "application/json", ...(init.headers ?? {}) });
  const res = await expoFetch(`${apiBase()}${path}`, { method: init.method, body: init.body, headers });
  if (!res.ok) throw await parseError(res);
  if (res.status === 204) return undefined as T;
  return (await res.json()) as T;
}

export const api = {
  login: async (email: string, password: string): Promise<AuthResult> => {
    const body = await request<AuthResult>("/api/v1/auth/login", {
      method: "POST",
      body: JSON.stringify({ email, password }),
    });
    await saveToken(body.access_token);
    return body;
  },
  register: async (email: string, password: string, displayName?: string): Promise<AuthResult> => {
    const body = await request<AuthResult>("/api/v1/auth/register", {
      method: "POST",
      body: JSON.stringify({ email, password, display_name: displayName || null }),
    });
    await saveToken(body.access_token);
    return body;
  },
  me: () => request<User>("/api/v1/auth/me"),
  logout: async (): Promise<void> => {
    try {
      await request("/api/v1/auth/logout", { method: "POST" });
    } finally {
      await clearToken();
    }
  },

  conversations: () => request<Conversation[]>("/api/v1/conversations"),
  createConversation: (title?: string) =>
    request<Conversation>("/api/v1/conversations", {
      method: "POST",
      body: JSON.stringify({ title: title ?? "新对话" }),
    }),
  conversation: (id: number) => request<ConversationDetail>(`/api/v1/conversations/${id}`),
  deleteConversation: (id: number) => request<void>(`/api/v1/conversations/${id}`, { method: "DELETE" }),

  // 真实性：历史消息的证据与等级（刷新/重装后仍可看到）
  messageTruth: (messageId: number) =>
    request<{ message_id: number; truth_verdict: string | null; verdict_label: string; evidence: unknown[]; claims: unknown[] }>(
      `/api/v1/chat/messages/${messageId}/truth`,
    ),
  conversationTruth: (conversationId: number) =>
    request<{ conversation_id: number; items: ConversationTruthItem[] }>(
      `/api/v1/chat/conversations/${conversationId}/truth`,
    ),

  models: () => request<ModelCatalog>("/api/v1/models"),

  knowledgeFiles: () => request<KnowledgeFile[]>("/api/v1/knowledge/files"),
  uploadKnowledge: async (file: { uri: string; name: string; mimeType: string }): Promise<KnowledgeFile> => {
    const token = await loadToken();
    const form = new FormData();
    form.append("file", { uri: file.uri, name: file.name, type: file.mimeType } as unknown as Blob);
    const res = await expoFetch(`${apiBase()}/api/v1/knowledge/files`, {
      method: "POST",
      headers: token ? { Authorization: `Bearer ${token}` } : undefined,
      body: form,
    });
    if (!res.ok) throw await parseError(res);
    return (await res.json()) as KnowledgeFile;
  },

  /** 流式对话：真实 SSE，逐事件回调；返回时本轮结束。 */
  streamChat: async (
    conversationId: number,
    content: string,
    modelSlug: string | null,
    onEvent: (event: ChatEvent) => void,
    opts: { confirmPaid?: boolean; maxCostUsd?: number; signal?: AbortSignal } = {},
  ): Promise<void> => {
    const token = await loadToken();
    const res = await expoFetch(`${apiBase()}/api/v1/chat/stream`, {
      method: "POST",
      headers: {
        "Content-Type": "application/json",
        ...(token ? { Authorization: `Bearer ${token}` } : {}),
      },
      body: JSON.stringify({
        conversation_id: conversationId,
        content,
        model_slug: modelSlug,
        confirm_paid: opts.confirmPaid ?? false,
        max_cost_usd: opts.maxCostUsd ?? null,
      }),
      signal: opts.signal,
    });
    if (!res.ok) throw await parseError(res);
    if (!res.body) throw new ApiError(500, "服务端没有返回流式响应");

    const decoder = new SseDecoder();
    const reader = res.body.getReader();
    const textDecoder = new TextDecoder();
    // eslint-disable-next-line no-constant-condition
    while (true) {
      const { value, done } = await reader.read();
      if (done) break;
      decoder.push(textDecoder.decode(value, { stream: true }), onEvent);
    }
    decoder.flush(onEvent);
  },

  sendOffline: (id: number, content: string) =>
    request<{ message: Message; notice: string }>(`/api/v1/conversations/${id}/messages`, {
      method: "POST",
      body: JSON.stringify({ content }),
    }),
};

export type { ChatEvent };
