/**
 * 正式 API 地址配置。
 *
 * 规则：
 * 1. 正式安装包必须通过构建期环境变量 EXPO_PUBLIC_API_BASE 注入真实服务器地址；
 * 2. 未注入时只允许本机调试地址，且该地址会被标记为 loopback，登录页会显著提示"当前未连接正式服务器"；
 * 3. release 构建若仍是 loopback 地址，直接判定为配置缺失（fail closed），不做静默降级。
 */
import { Platform } from "react-native";

export type ApiBaseSource = "env" | "runtime" | "loopback-default" | "unset";

export type ApiBaseInfo = {
  baseUrl: string;
  source: ApiBaseSource;
  isLoopback: boolean;
  warning: string | null;
};

const LOOPBACK_HOSTS = new Set([
  "localhost",
  "127.0.0.1",
  "0.0.0.0",
  "10.0.2.2",
  "10.0.3.2",
  "::1",
]);

export function hostOf(url: string): string {
  const withoutScheme = url.replace(/^[a-zA-Z][\w+.-]*:\/\//, "");
  const hostPort = withoutScheme.split("/")[0] ?? "";
  if (hostPort.startsWith("[")) {
    const end = hostPort.indexOf("]");
    return end > 0 ? hostPort.slice(1, end) : hostPort;
  }
  return hostPort.split(":")[0] ?? "";
}

export function isLoopbackUrl(url: string): boolean {
  const host = hostOf(url).toLowerCase();
  return host === "" || LOOPBACK_HOSTS.has(host) || host.endsWith(".localhost");
}

export function normalizeBase(raw: string): string {
  return raw.trim().replace(/\/+$/, "");
}

function defaultLoopback(): string {
  return Platform.select({
    android: "http://10.0.2.2:8000",
    ios: "http://127.0.0.1:8000",
    default: "http://127.0.0.1:8000",
  }) as string;
}

/**
 * 决定“当前实际使用的服务器地址”。
 * 优先级：运行时配置（用户在首屏填写并存入 SecureStore）> 构建期注入 > 开发环境兜底。
 * 非开发环境且两者都没有时返回空字符串 —— release 包绝不隐式退回回环地址。
 */
export function resolveRuntimeBase(
  runtimeBase: string | null,
  envBase: string,
  isDev: boolean,
  devFallback: () => string = defaultLoopback,
): string {
  if (runtimeBase) return normalizeBase(runtimeBase);
  const buildBase = normalizeBase(envBase ?? "");
  if (buildBase) return buildBase;
  if (isDev) return devFallback();
  return "";
}

export function resolveApiBase(env: Record<string, string | undefined>): ApiBaseInfo {
  const raw = env.EXPO_PUBLIC_API_BASE ?? "";
  if (raw.trim()) {
    const baseUrl = normalizeBase(raw);
    const loopback = isLoopbackUrl(baseUrl);
    return {
      baseUrl,
      source: "env",
      isLoopback: loopback,
      warning: loopback
        ? "当前 API 地址是本机回环地址，只能连到开发机，真机无法使用。"
        : null,
    };
  }
  const baseUrl = defaultLoopback();
  return {
    baseUrl,
    source: "loopback-default",
    isLoopback: true,
    warning: "未配置 EXPO_PUBLIC_API_BASE，当前使用本机调试地址，不是正式服务器。",
  };
}

export class ApiBaseConfigError extends Error {
  constructor(message: string) {
    super(message);
    this.name = "ApiBaseConfigError";
  }
}

/** release 安装包禁止使用 loopback 地址。 */
export function assertProductionReady(info: ApiBaseInfo, isDev: boolean): void {
  if (isDev) return;
  if (info.isLoopback) {
    throw new ApiBaseConfigError(
      "release 构建缺少正式 API 地址：请在构建时注入 EXPO_PUBLIC_API_BASE，例如 https://api.example.com。",
    );
  }
}

/** 带重试的连接探测参数。默认 3 次，退避 0.8s / 1.6s。 */
export type RetryProbeOptions = {
  attempts?: number;
  delaysMs?: number[];
  timeoutMs?: number;
  sleep?: (ms: number) => Promise<void>;
  onAttempt?: (info: { attempt: number; total: number; error: string }) => void;
};

export type RetryProbeResult = ConnectionProbeResult & { attempts: number };

const defaultSleep = (ms: number) => new Promise<void>((resolve) => setTimeout(resolve, ms));

/**
 * 启动时连接正式服务器：失败按退避重试，全部失败才判定离线。
 * 每次失败都通过 onAttempt 回报中文原因，界面据此显示"第 N/M 次连接失败：…"。
 */
export async function probeWithRetry(
  baseUrl: string,
  doFetch: (url: string, init?: { signal?: AbortSignal }) => Promise<{ ok: boolean; status: number; json: () => Promise<unknown> }>,
  options: RetryProbeOptions = {},
): Promise<RetryProbeResult> {
  const attempts = Math.max(1, options.attempts ?? 3);
  const delays = options.delaysMs ?? [800, 1600];
  const sleep = options.sleep ?? defaultSleep;
  let lastError = "未知错误";
  for (let attempt = 1; attempt <= attempts; attempt += 1) {
    const result = await probeConnection(baseUrl, doFetch, options.timeoutMs);
    if (result.ok) return { ...result, attempts: attempt };
    lastError = result.error;
    options.onAttempt?.({ attempt, total: attempts, error: result.error });
    if (attempt < attempts) {
      await sleep(delays[Math.min(attempt - 1, delays.length - 1)] ?? 0);
    }
  }
  return { ok: false, error: lastError, attempts };
}

export type ConnectionProbeResult =
  | { ok: true; latencyMs: number; status: string }
  | { ok: false; error: string };

/** 探测 /health，用于登录页的连接检测。 */
export async function probeConnection(
  baseUrl: string,
  doFetch: (url: string, init?: { signal?: AbortSignal }) => Promise<{ ok: boolean; status: number; json: () => Promise<unknown> }>,
  timeoutMs = 6000,
): Promise<ConnectionProbeResult> {
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), timeoutMs);
  const startedAt = Date.now();
  try {
    const response = await doFetch(`${normalizeBase(baseUrl)}/health`, { signal: controller.signal });
    const latencyMs = Date.now() - startedAt;
    if (!response.ok) {
      return { ok: false, error: `服务器返回 HTTP ${response.status}` };
    }
    const body = (await response.json()) as { status?: string };
    return { ok: true, latencyMs, status: body?.status ?? "unknown" };
  } catch (error) {
    const message = error instanceof Error ? error.message : String(error);
    return { ok: false, error: controller.signal.aborted ? `连接超时（${timeoutMs}ms）` : message };
  } finally {
    clearTimeout(timer);
  }
}

/** 校验用户填写的服务器地址（纯函数，便于单测）。返回规范化地址，非法则抛错。 */
export function validateServerBase(raw: string): string {
  const base = normalizeBase(raw);
  if (!base) throw new ApiBaseConfigError("服务器地址不能为空");
  if (!/^https?:\/\//i.test(base)) throw new ApiBaseConfigError("地址需以 http:// 或 https:// 开头");
  if (isLoopbackUrl(base)) throw new ApiBaseConfigError("不能使用 localhost / 127.0.0.1 等回环地址");
  return base;
}
