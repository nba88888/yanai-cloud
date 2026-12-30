/**
 * 第十阶段：刷新后自动恢复上次打开的对话。
 *
 * 这里的函数都是纯函数（不碰 DOM、不碰 fetch），便于单元测试：
 * 恢复优先级 —— URL 里的 ?c=<id> > localStorage 里记住的 id > 列表里最新的一条。
 * 无论来源是哪一个，id 必须真实存在于当前用户的对话列表中，避免越权读取或 404 循环。
 */

export const LAST_CONVERSATION_KEY = "yanai.lastConversationId";
export const CONVERSATION_QUERY_PARAM = "c";

/** 把任意字符串解析成合法的对话 id（正整数），非法一律返回 null。 */
export function parseConversationId(raw: string | null | undefined): number | null {
  if (raw === null || raw === undefined) return null;
  const text = String(raw).trim();
  if (text === "") return null;
  if (!/^\d+$/.test(text)) return null;
  const id = Number(text);
  return Number.isSafeInteger(id) && id > 0 ? id : null;
}

/** 从 location.search（如 "?c=12"）里读对话 id。 */
export function readConversationIdFromSearch(search: string | null | undefined): number | null {
  if (!search) return null;
  const query = search.startsWith("?") ? search.slice(1) : search;
  for (const pair of query.split("&")) {
    if (!pair) continue;
    const eq = pair.indexOf("=");
    const key = eq === -1 ? pair : pair.slice(0, eq);
    if (key !== CONVERSATION_QUERY_PARAM) continue;
    const value = eq === -1 ? "" : pair.slice(eq + 1);
    try {
      return parseConversationId(decodeURIComponent(value));
    } catch {
      return null;
    }
  }
  return null;
}

/** 生成带对话 id 的 query string（其他参数保留），id 为 null 时移除该参数。 */
export function withConversationId(search: string | null | undefined, id: number | null): string {
  const query = (search ?? "").startsWith("?") ? (search as string).slice(1) : (search ?? "");
  const kept = query
    .split("&")
    .filter((pair) => pair && pair.split("=")[0] !== CONVERSATION_QUERY_PARAM);
  if (id !== null && Number.isSafeInteger(id) && id > 0) {
    kept.push(`${CONVERSATION_QUERY_PARAM}=${id}`);
  }
  return kept.length ? `?${kept.join("&")}` : "";
}

/**
 * 决定刷新后应该打开哪个对话。
 *
 * @param ids      当前用户可见的对话 id 集合（顺序按后端返回，updated_at 倒序）
 * @param fromUrl  来自 URL 的 id
 * @param fromStore 来自 localStorage 的 id
 * @returns 要打开的 id；没有任何历史对话时返回 null（此时才显示欢迎页）
 */
export function pickRestoreConversationId(
  ids: readonly number[],
  fromUrl: number | null,
  fromStore: number | null,
): number | null {
  if (!ids.length) return null;
  const known = new Set(ids);
  if (fromUrl !== null && known.has(fromUrl)) return fromUrl;
  if (fromStore !== null && known.has(fromStore)) return fromStore;
  return ids[0];
}

/** 只依赖读写三个方法，方便单测用假实现替换（也能塞进会抛异常的桩）。 */
export type StorageLike = {
  getItem(key: string): string | null;
  setItem(key: string, value: string): void;
  removeItem(key: string): void;
};

/**
 * 拿到可用的 localStorage。
 *
 * 浏览器禁用存储（隐私模式、企业策略、“阻止所有 Cookie”）时，连读取
 * `window.localStorage` 这个属性本身都可能抛 SecurityError，
 * 因此这里整体包一层，拿不到就返回 null，调用方按“没有存储”处理。
 */
export function safeLocalStorage(): StorageLike | null {
  try {
    const storage = (globalThis as { localStorage?: StorageLike }).localStorage;
    return storage ?? null;
  } catch {
    return null;
  }
}

/** 读记住的对话 id；存储不可用或写入过非法值时返回 null，绝不抛异常。 */
export function readStoredConversationId(storage: StorageLike | null | undefined): number | null {
  if (!storage) return null;
  try {
    return parseConversationId(storage.getItem(LAST_CONVERSATION_KEY));
  } catch {
    return null;
  }
}

/**
 * 写/清除记住的对话 id。
 * @returns 是否真的写成功（存储被禁用时返回 false，调用方可据此降级到 URL 恢复）
 */
export function writeStoredConversationId(
  storage: StorageLike | null | undefined,
  id: number | null,
): boolean {
  if (!storage) return false;
  try {
    if (id === null) storage.removeItem(LAST_CONVERSATION_KEY);
    else storage.setItem(LAST_CONVERSATION_KEY, String(id));
    return true;
  } catch {
    return false;
  }
}

/**
 * 打开某个对话失败后，是否应该清掉“记住的对话”。
 *
 * 只有 404（对话确实不存在/已删除）才清；
 * 401（登录过期）、网络错误(0)、5xx 都不清——那些情况下对话本身还在，
 * 清掉只会让用户重新登录后丢掉上下文。
 */
export function shouldForgetConversationOnError(status: number | null | undefined): boolean {
  return status === 404;
}
