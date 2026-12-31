/**
 * YAN FITNESS 独立 APP 的 API 客户端。
 *
 * * 账号与盐AI 主平台共用：同一套邮箱验证码/匿名访客登录，登录后拿到同一个 user_id；
 * * 正式包必须内置公网 HTTPS 地址（构建期 EXPO_PUBLIC_API_BASE），开发包才允许回环地址；
 * * access_token 存进 SecureStore（iOS Keychain / Android Keystore），不落明文文件。
 */
import { Platform } from "react-native";
import * as SecureStore from "expo-secure-store";

import type {
  Athlete,
  DayNutrition,
  Exercise,
  Food,
  Measurement,
  Overview,
  Plan,
  SessionRow,
  ShareToken,
  WeeklyReview,
} from "./types";

const TOKEN_KEY = "yanfitness.access_token";
const SERVER_KEY = "yanfitness.api_base";

const BUILD_BASE = (process.env.EXPO_PUBLIC_API_BASE ?? "").replace(/\/+$/, "");
const IS_DEV = typeof __DEV__ !== "undefined" ? __DEV__ : true;

let runtimeBase: string | null = null;

export function normalizeBase(raw: string): string {
  return (raw || "").trim().replace(/\/+$/, "");
}

export function isLoopback(url: string): boolean {
  return /^https?:\/\/(127\.0\.0\.1|localhost|\[::1\])(:\d+)?$/i.test(normalizeBase(url));
}

/** 正式构建不允许回环地址：宁可启动时明确报错，也不让用户装上一个连不上的包。 */
export function apiBase(): string {
  const base = runtimeBase || BUILD_BASE;
  if (base) {
    if (!IS_DEV && isLoopback(base)) {
      throw new Error("正式包的服务器地址不能是本机回环地址，请用公网 HTTPS 地址重新构建。");
    }
    return base;
  }
  if (!IS_DEV) {
    throw new Error("这个正式包没有内置服务器地址，无法连接。请使用包含公网 HTTPS 地址的正式构建。");
  }
  // 开发期兜底：Android 模拟器访问宿主机用 10.0.2.2
  return Platform.OS === "android" ? "http://10.0.2.2:8014" : "http://127.0.0.1:8014";
}

export async function setServerBase(url: string): Promise<void> {
  const clean = normalizeBase(url);
  if (!/^https?:\/\/[^\s]+$/i.test(clean)) throw new Error("地址要以 http:// 或 https:// 开头");
  runtimeBase = clean;
  await SecureStore.setItemAsync(SERVER_KEY, clean);
}

export async function loadServerBase(): Promise<string | null> {
  const saved = await SecureStore.getItemAsync(SERVER_KEY);
  if (saved) runtimeBase = saved;
  return saved;
}

export class ApiError extends Error {
  status: number;
  constructor(status: number, message: string) {
    super(message);
    this.status = status;
  }
}

let accessToken: string | null = null;

export function currentToken(): string | null {
  return accessToken;
}

export async function restoreSession(): Promise<boolean> {
  const saved = await SecureStore.getItemAsync(TOKEN_KEY);
  accessToken = saved;
  return Boolean(saved);
}

async function persistToken(token: string | null): Promise<void> {
  accessToken = token;
  if (token) await SecureStore.setItemAsync(TOKEN_KEY, token);
  else await SecureStore.deleteItemAsync(TOKEN_KEY);
}

async function request<T>(path: string, init: RequestInit = {}): Promise<T> {
  const headers: Record<string, string> = {
    "Content-Type": "application/json",
    "X-Device-Platform": Platform.OS === "ios" ? "ios" : "android",
    "X-Device-Name": Platform.OS === "ios" ? "iPhone" : "Android",
    ...(init.headers as Record<string, string> | undefined),
  };
  if (accessToken) headers.Authorization = `Bearer ${accessToken}`;
  let res: Response;
  try {
    res = await fetch(`${apiBase()}${path}`, { ...init, headers });
  } catch (err) {
    throw new ApiError(0, "网络连接失败，请检查网络后重试。");
  }
  const text = await res.text();
  const body = text ? JSON.parse(text) : null;
  if (!res.ok) {
    const detail = body?.detail ?? body?.message ?? `请求失败（${res.status}）`;
    throw new ApiError(res.status, typeof detail === "string" ? detail : "请求失败，请稍后重试。");
  }
  return body as T;
}

type AuthResult = { access_token: string; user: Athlete };

async function finishLogin(result: AuthResult): Promise<Athlete> {
  await persistToken(result.access_token);
  return result.user;
}

export const auth = {
  guest: async () => finishLogin(await request<AuthResult>("/api/v1/auth/guest", { method: "POST" })),
  requestEmailCode: (email: string) =>
    request<{ message: string; dev_code?: string | null }>("/api/v1/auth/email/code", {
      method: "POST",
      body: JSON.stringify({ email, purpose: "login" }),
    }),
  verifyEmailCode: async (email: string, code: string) =>
    finishLogin(
      await request<AuthResult>("/api/v1/auth/email/verify", {
        method: "POST",
        body: JSON.stringify({ email, code }),
      }),
    ),
  me: () => request<Athlete>("/api/v1/auth/me"),
  logout: async () => {
    try {
      await request("/api/v1/auth/logout", { method: "POST" });
    } finally {
      await persistToken(null);
    }
  },
};

export const fitness = {
  overview: () => request<Overview>("/api/v1/fitness/overview"),
  getProfile: () => request<{ profile: import("./types").FitnessProfile | null }>("/api/v1/fitness/profile"),
  saveProfile: (payload: Record<string, unknown>) =>
    request<{ profile: import("./types").FitnessProfile }>("/api/v1/fitness/profile", {
      method: "PUT",
      body: JSON.stringify(payload),
    }),
  addMeasurement: (payload: Record<string, unknown>) =>
    request<{ id: number; message: string }>("/api/v1/fitness/measurements", {
      method: "POST",
      body: JSON.stringify(payload),
    }),
  measurements: () => request<{ items: Measurement[] }>("/api/v1/fitness/measurements"),
  exercises: () => request<{ items: Exercise[] }>("/api/v1/fitness/exercises"),
  createPlan: (days: number) =>
    request<Plan>("/api/v1/fitness/plans", { method: "POST", body: JSON.stringify({ days_per_week: days }) }),
  activePlan: () => request<{ plan: Plan | null; message?: string }>("/api/v1/fitness/plans/active"),
  startSession: (payload: Record<string, unknown>) =>
    request<{ id: number; title: string; message: string }>("/api/v1/fitness/sessions", {
      method: "POST",
      body: JSON.stringify(payload),
    }),
  sessions: () => request<{ items: SessionRow[] }>("/api/v1/fitness/sessions"),
  addSet: (sessionId: number, payload: Record<string, unknown>) =>
    request<{ id: number; set_no: number; exercise_name: string; advice: { action: string; message: string } }>(
      `/api/v1/fitness/sessions/${sessionId}/sets`,
      { method: "POST", body: JSON.stringify(payload) },
    ),
  foods: () => request<{ items: Food[]; note: string }>("/api/v1/fitness/foods"),
  estimate: (items: { slug: string; grams: number }[]) =>
    request<{ items: unknown[]; totals: { kcal: number; protein_g: number; carbs_g: number; fat_g: number }; disclaimer: string }>(
      "/api/v1/fitness/nutrition/estimate",
      { method: "POST", body: JSON.stringify({ items }) },
    ),
  addMeal: (payload: Record<string, unknown>) =>
    request<{ id: number; date: string; totals: DayNutrition["totals"]; target: DayNutrition["target"]; remaining: DayNutrition["remaining"] }>(
      "/api/v1/fitness/meals",
      { method: "POST", body: JSON.stringify(payload) },
    ),
  nutrition: () => request<DayNutrition>("/api/v1/fitness/nutrition"),
  weekly: () => request<WeeklyReview>("/api/v1/fitness/summary/weekly"),
  exportData: () => request<Record<string, unknown>>("/api/v1/fitness/export"),
  deleteAll: (confirm: string) =>
    request<{ ok: boolean; message: string }>("/api/v1/fitness/data", {
      method: "DELETE",
      body: JSON.stringify({ confirm }),
    }),
  shareTokens: () => request<{ items: ShareToken[] }>("/api/v1/fitness/share-tokens"),
  createShareToken: (label: string) =>
    request<{ token: string; label: string; message: string }>("/api/v1/fitness/share-tokens", {
      method: "POST",
      body: JSON.stringify({ label }),
    }),
  revokeShareToken: (id: number) =>
    request<{ ok: boolean; message: string }>(`/api/v1/fitness/share-tokens/${id}`, { method: "DELETE" }),
};
