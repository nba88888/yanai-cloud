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
  withConversationId,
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
