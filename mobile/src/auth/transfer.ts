/**
 * 跨设备迁移的纯逻辑：口令归一化、二维码内容解析、倒计时文案、错误文案。
 * 放在这里是为了能脱离 UI 单测，不在界面里写散落的 if。
 */

// 与后端一致：去掉容易看错的 I、O、0、1
const CODE_ALPHABET = /^[A-HJ-NP-Z2-9]{8}$/;

/** 用户手输或扫码得到的内容 → 标准形式 ABCD-EFGH；不合法返回空串。 */
export function normalizeTransferCode(raw: string | null | undefined): string {
  const cleaned = (raw ?? "").toUpperCase().replace(/[\s-]/g, "");
  if (!CODE_ALPHABET.test(cleaned)) return "";
  return `${cleaned.slice(0, 4)}-${cleaned.slice(4)}`;
}

/** 校验用户输入：返回中文问题描述，合法返回 null。 */
export function transferCodeProblem(raw: string | null | undefined): string | null {
  const value = (raw ?? "").trim();
  if (!value) return "请输入旧设备上显示的 8 位口令";
  if (!normalizeTransferCode(value)) return "口令是 8 位字母数字（不含 0、1、I、O），请对照旧设备重新输入";
  return null;
}

/** 二维码内容可能是 yanai://device-transfer?code=XXXX 也可能只是口令本身，两种都接受。 */
export function parseTransferPayload(raw: string | null | undefined): string {
  const value = (raw ?? "").trim();
  if (!value) return "";
  const direct = normalizeTransferCode(value);
  if (direct) return direct;
  const match = value.match(/[?&]code=([^&]+)/i);
  if (!match) return "";
  try {
    return normalizeTransferCode(decodeURIComponent(match[1]));
  } catch {
    return normalizeTransferCode(match[1]);
  }
}

/** 剩余有效时间的中文文案；<=0 表示已过期。 */
export function countdownText(seconds: number): string {
  if (!Number.isFinite(seconds)) return "口令有效期未知";
  if (seconds <= 0) return "口令已过期";
  const m = Math.floor(seconds / 60);
  const s = Math.floor(seconds % 60);
  return m > 0 ? `还剩 ${m} 分 ${s} 秒` : `还剩 ${s} 秒`;
}

export type TransferFailure = { message: string; retryable: boolean; expired: boolean };

/**
 * 统一把接口错误翻成用户能照着做的一句话。
 * 403 认领密匙不对（本机口令作废，要重新发起）、409 未批准或已用、410 过期、404 不存在。
 */
export function transferFailureText(status: number, detail?: string | null): TransferFailure {
  const fallback = (detail ?? "").trim();
  if (status === 403) {
    return { message: "这台设备的认领凭证不匹配，请点“重新生成”再试一次。", retryable: true, expired: true };
  }
  if (status === 404) {
    return { message: "旧设备上没有这个口令，可能已经失效，请重新生成。", retryable: true, expired: true };
  }
  if (status === 409) {
    return { message: fallback || "旧设备还没有批准，或这个口令已经被用过了。", retryable: false, expired: true };
  }
  if (status === 410) {
    return { message: "口令或授权已过期，请重新生成二维码。", retryable: true, expired: true };
  }
  if (status === 401) {
    return { message: "旧设备需要先登录盐AI 才能授权新设备。", retryable: false, expired: false };
  }
  if (status === 429) {
    return { message: fallback || "操作过于频繁，请稍等一会儿再试。", retryable: true, expired: false };
  }
  if (status <= 0) {
    return { message: "网络连不上服务器，请检查网络后重试。", retryable: true, expired: false };
  }
  return { message: fallback || `操作失败（${status}），请稍后重试。`, retryable: true, expired: false };
}

/** 轮询认领的间隔：批准是人工动作，2 秒一次足够，也不会把服务器打爆。 */
export const CLAIM_POLL_INTERVAL_MS = 2000;
