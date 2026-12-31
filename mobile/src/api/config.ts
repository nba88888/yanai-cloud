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
