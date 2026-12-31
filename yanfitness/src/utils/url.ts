/**
 * 服务器地址处理：YAN FITNESS 独立运行时既能直连自己的域名，也能挂在反向代理子路径下（例如 /yanai）。
 * 这里只做纯字符串处理，方便单独测试。
 */

export function normalizeBase(raw: string): string {
  return (raw || "").trim().replace(/\/+$/, "");
}

export function joinUrl(base: string, path: string): string {
  const cleanBase = normalizeBase(base);
  const cleanPath = path.startsWith("/") ? path : `/${path}`;
  return `${cleanBase}${cleanPath}`;
}

export function isLoopback(url: string): boolean {
  return /^https?:\/\/(127\.0\.0\.1|localhost|\[::1\])(:\d+)?$/i.test(normalizeBase(url));
}

/** 正式包地址校验：必须 https，不能回环，不能带查询串或片段。 */
export function assertProdBase(base: string): void {
  const clean = normalizeBase(base);
  if (!clean) throw new Error("这个正式包没有内置服务器地址，无法连接。请使用包含公网 HTTPS 地址的正式构建。");
  if (isLoopback(clean)) throw new Error("正式包的服务器地址不能是本机回环地址，请用公网 HTTPS 地址重新构建。");
  if (!/^https:\/\//i.test(clean)) throw new Error("正式包必须使用 https:// 地址，否则系统会拦截明文请求。");
  if (/[?#]/.test(clean)) throw new Error("服务器地址不能带查询参数或锚点。");
}

/** 训练结束时的默认时长：按开始时间估算，至少 1 分钟。 */
export function elapsedMinutes(startedAt: number | null, now: number = Date.now()): number {
  if (!startedAt) return 0;
  return Math.max(1, Math.round((now - startedAt) / 60000));
}
