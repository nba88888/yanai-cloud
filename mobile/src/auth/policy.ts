/**
 * 认证相关的纯逻辑（不碰原生 API），便于单元测试覆盖。
 * 目标：界面极简、门槛最低、全中文文案，不出现"注册流程"这种压力词。
 */
import type { User } from "../api/types";

const EMAIL_RE = /^[^\s@]+@[^\s@]+\.[^\s@]{2,}$/;

export function isGuest(user: User | null): boolean {
  if (!user) return false;
  if (typeof user.is_guest === "boolean") return user.is_guest;
  return !user.email;
}

export function accountTitle(user: User | null): string {
  if (!user) return "未登录";
  if (isGuest(user)) return "访客模式";
  return user.email ?? user.display_name ?? "已登录";
}

/** 访客状态下的提示：不打扰，只说清"绑定后能同步什么"。 */
export function guestHint(user: User | null): string | null {
  if (!isGuest(user)) return null;
  return "现在是访客模式，聊天和记忆只保存在这台设备关联的访客身份里。绑定邮箱后可在多设备同步，已有内容不会丢。";
}

export function validateEmail(raw: string): string | null {
  const value = raw.trim();
  if (!value) return "请填写邮箱地址";
  if (!EMAIL_RE.test(value)) return "邮箱格式看起来不对，请再检查一下";
  if (value.length > 254) return "邮箱地址过长";
  return null;
}

export function normalizeCode(raw: string): string {
  return raw.replace(/\D+/g, "").slice(0, 6);
}

export function codeProblem(codeRaw: string): string | null {
  const code = normalizeCode(codeRaw);
  if (!code) return "请填写收到的 6 位验证码";
  if (code.length !== 6) return "验证码是 6 位数字";
  return null;
}

/** 绑定/登录按钮文案：访客场景说"绑定"，普通场景说"登录"，都不提"注册"。 */
export function primaryActionLabel(isGuestUser: boolean): string {
  return isGuestUser ? "绑定邮箱并保留现有内容" : "登录";
}

export function bindSuccessMessage(email: string): string {
  return `已绑定 ${email}，聊天记录、个人记忆和文件都已保留，可以在其他设备登录同步。`;
}

/** 从一次性登录链接里取出 token；兼容 hash 与 query 两种写法。 */
export function parseMagicToken(url: string | null | undefined): string | null {
  if (!url) return null;
  const match = /[?&#]token=([A-Za-z0-9_-]{8,})/.exec(url);
  return match ? match[1] : null;
}

/** 生物识别解锁的开关只影响"本机要不要再确认一次"，不影响服务端会话有效期。 */
export function shouldPromptBiometric(enabled: boolean, hasSession: boolean): boolean {
  return enabled && hasSession;
}
