/**
 * 第十阶段：刷新恢复相关纯函数单元测试。
 * 运行：node --test frontend/tests/session-restore.test.ts
 */
import test from "node:test";
import assert from "node:assert/strict";

import {
  LAST_CONVERSATION_KEY,
  parseConversationId,
  pickRestoreConversationId,
  readConversationIdFromSearch,
  readStoredConversationId,
  safeLocalStorage,
  shouldForgetConversationOnError,
  withConversationId,
  writeStoredConversationId,
  type StorageLike,
} from "../lib/session-restore.ts";

test("parseConversationId 只接受正整数", () => {
  assert.equal(parseConversationId("12"), 12);
  assert.equal(parseConversationId(" 7 "), 7);
  assert.equal(parseConversationId(null), null);
  assert.equal(parseConversationId(""), null);
  assert.equal(parseConversationId("abc"), null);
  assert.equal(parseConversationId("0"), null);
  assert.equal(parseConversationId("-3"), null);
  assert.equal(parseConversationId("1.5"), null);
  assert.equal(parseConversationId("12abc"), null);
});

test("readConversationIdFromSearch 从 ?c= 读 id，且不误读别的参数", () => {
  assert.equal(readConversationIdFromSearch("?c=12"), 12);
  assert.equal(readConversationIdFromSearch("c=12"), 12);
  assert.equal(readConversationIdFromSearch("?tab=stats&c=9"), 9);
  assert.equal(readConversationIdFromSearch("?tab=stats"), null);
  assert.equal(readConversationIdFromSearch("?c="), null);
  assert.equal(readConversationIdFromSearch("?c=abc"), null);
  assert.equal(readConversationIdFromSearch("?foo=c%3D1"), null);
  assert.equal(readConversationIdFromSearch(""), null);
  assert.equal(readConversationIdFromSearch(null), null);
});

test("withConversationId 写入/替换/移除 ?c=", () => {
  assert.equal(withConversationId("", 5), "?c=5");
  assert.equal(withConversationId("?c=5", 6), "?c=6");
  assert.equal(withConversationId("?tab=stats&c=5", 6), "?tab=stats&c=6");
  assert.equal(withConversationId("?tab=stats&c=5", null), "?tab=stats");
  assert.equal(withConversationId("?c=5", null), "");
  assert.equal(withConversationId("", null), "");
});

test("pickRestoreConversationId：URL 优先", () => {
  assert.equal(pickRestoreConversationId([4, 3, 2], 3, 2), 3);
});

test("pickRestoreConversationId：URL 无效时回落 localStorage", () => {
  assert.equal(pickRestoreConversationId([4, 3, 2], 99, 2), 2);
});

test("pickRestoreConversationId：URL 与 localStorage 都不在列表里时取最新一条", () => {
  assert.equal(pickRestoreConversationId([4, 3, 2], null, null), 4);
  assert.equal(pickRestoreConversationId([4, 3, 2], 88, 77), 4);
});

test("pickRestoreConversationId：没有历史对话时返回 null（此时才显示欢迎页）", () => {
  assert.equal(pickRestoreConversationId([], 3, 2), null);
});

test("pickRestoreConversationId：绝不返回不属于当前用户的 id（防越权/404 循环）", () => {
  const mine = [11, 12];
  assert.equal(pickRestoreConversationId(mine, 999, 998), 11);
  assert.equal(pickRestoreConversationId(mine, 12, 999), 12);
});

test("localStorage key 保持稳定，避免升级后丢失恢复能力", () => {
  assert.equal(LAST_CONVERSATION_KEY, "yanai.lastConversationId");
});

// ---------- 存储被禁用/写不进去时的健壮性 ----------

/** 一个读写都抛异常的内存存储，模拟浏览器禁用 localStorage（隐私模式/企业策略）。 */
const throwingStorage: StorageLike = {
  getItem() { throw new Error("SecurityError: storage disabled"); },
  setItem() { throw new Error("SecurityError: storage disabled"); },
  removeItem() { throw new Error("SecurityError: storage disabled"); },
};

/** 只读存储：读正常、写抛异常（如配额满 / 只读策略）。 */
function makeMemoryStorage(initial: Record<string, string> = {}): StorageLike & { dump(): Record<string, string> } {
  const data: Record<string, string> = { ...initial };
  return {
    getItem: (k) => (k in data ? data[k] : null),
    setItem: (k, v) => { data[k] = v; },
    removeItem: (k) => { delete data[k]; },
    dump: () => ({ ...data }),
  };
}

test("readStoredConversationId：存储抛异常时返回 null，不向上抛", () => {
  assert.equal(readStoredConversationId(throwingStorage), null);
  assert.equal(readStoredConversationId(null), null);
  assert.equal(readStoredConversationId(undefined), null);
});

test("readStoredConversationId：读出合法 id，脏数据当没有", () => {
  assert.equal(readStoredConversationId(makeMemoryStorage({ [LAST_CONVERSATION_KEY]: "42" })), 42);
  assert.equal(readStoredConversationId(makeMemoryStorage({ [LAST_CONVERSATION_KEY]: "abc" })), null);
  assert.equal(readStoredConversationId(makeMemoryStorage({})), null);
});

test("writeStoredConversationId：正常写入/清除，并返回是否成功", () => {
  const store = makeMemoryStorage();
  assert.equal(writeStoredConversationId(store, 7), true);
  assert.deepEqual(store.dump(), { [LAST_CONVERSATION_KEY]: "7" });
  assert.equal(writeStoredConversationId(store, null), true);
  assert.deepEqual(store.dump(), {});
});

test("writeStoredConversationId：存储被禁用时返回 false，不抛异常", () => {
  assert.equal(writeStoredConversationId(throwingStorage, 7), false);
  assert.equal(writeStoredConversationId(throwingStorage, null), false);
  assert.equal(writeStoredConversationId(null, 7), false);
});

test("safeLocalStorage：访问 localStorage 属性本身抛异常时返回 null", () => {
  const globalAny = globalThis as Record<string, unknown>;
  const had = "localStorage" in globalAny;
  const prev = globalAny.localStorage;
  try {
    Object.defineProperty(globalAny, "localStorage", {
      configurable: true,
      get() { throw new Error("SecurityError: access denied"); },
    });
    assert.equal(safeLocalStorage(), null);
  } finally {
    if (had) Object.defineProperty(globalAny, "localStorage", { configurable: true, value: prev });
    else delete globalAny.localStorage;
  }
});

test("safeLocalStorage：存储可用时原样返回，且能读回记住的 id（禁存储下仍可降级到 URL）", () => {
  const globalAny = globalThis as Record<string, unknown>;
  const store = makeMemoryStorage({ [LAST_CONVERSATION_KEY]: "9" });
  Object.defineProperty(globalAny, "localStorage", { configurable: true, value: store });
  try {
    assert.equal(safeLocalStorage(), store);
    assert.equal(readStoredConversationId(safeLocalStorage()), 9);
  } finally {
    delete globalAny.localStorage;
  }
});

// ---------- 打开对话失败时的状态处理 ----------

test("shouldForgetConversationOnError：只有 404 才清记忆", () => {
  assert.equal(shouldForgetConversationOnError(404), true);
  assert.equal(shouldForgetConversationOnError(401), false);
  assert.equal(shouldForgetConversationOnError(0), false);
  assert.equal(shouldForgetConversationOnError(500), false);
  assert.equal(shouldForgetConversationOnError(403), false);
  assert.equal(shouldForgetConversationOnError(null), false);
  assert.equal(shouldForgetConversationOnError(undefined), false);
});
