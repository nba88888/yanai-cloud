// 第十阶段补充：恢复逻辑的健壮性端到端
// 覆盖：StrictMode 不重复请求、localStorage 被禁用仍能恢复、打开对话 404 / 401 的状态处理
// 真浏览器（chromium headless + CDP）+ 真实 Page.reload + 真实 PostgreSQL；不触发任何模型调用
import { spawn } from "node:child_process";
import { writeFileSync, mkdirSync } from "node:fs";

const WEB = "http://127.0.0.1:3000";
const OUT = "evidence/phase10-restore";
mkdirSync(OUT, { recursive: true });
mkdirSync("shots", { recursive: true });

const CH = "/usr/local/bin/chromium";
const p = spawn(CH, ["--headless=new", "--no-sandbox", "--disable-gpu", "--hide-scrollbars",
  "--remote-debugging-port=9591", "--user-data-dir=/tmp/e2e-p10b", "--window-size=1440,980", "about:blank"],
  { stdio: "ignore" });
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

let url;
for (let i = 0; i < 80; i++) {
  try {
    const l = await (await fetch("http://127.0.0.1:9591/json/list")).json();
    const t = l.find((x) => x.type === "page");
    if (t) { url = t.webSocketDebuggerUrl; break; }
  } catch {}
  await sleep(250);
}
if (!url) { console.error("chromium 启动失败"); process.exit(1); }

const ws = new WebSocket(url);
await new Promise((r) => (ws.onopen = r));
let id = 0;
const pend = new Map();
const requests = [];            // 页面发出的 /api/v1 请求（用于统计重复请求）
let fault = null;               // null | '404' | '401'：对“打开单个对话”的请求注入故障
const DETAIL_RE = /\/api\/v1\/conversations\/\d+$/;

ws.onmessage = (e) => {
  const m = JSON.parse(e.data);
  if (m.id && pend.has(m.id)) { pend.get(m.id)(m.result); pend.delete(m.id); return; }
  if (m.method === "Network.requestWillBeSent") {
    const u = m.params.request.url;
    if (u.includes("/api/v1/")) requests.push({ url: u, method: m.params.request.method });
  }
  if (m.method === "Fetch.requestPaused") {
    const { requestId, request } = m.params;
    const hit = fault && DETAIL_RE.test(request.url.split("?")[0]);
    if (hit) {
      const code = fault === "401" ? 401 : 404;
      const body = Buffer.from(JSON.stringify({ detail: code === 401 ? "登录状态已失效" : "对话不存在" })).toString("base64");
      cmd("Fetch.fulfillRequest", {
        requestId, responseCode: code,
        responseHeaders: [
          { name: "Content-Type", value: "application/json" },
          { name: "Access-Control-Allow-Origin", value: WEB },
        ],
        body,
      });
    } else {
      cmd("Fetch.continueRequest", { requestId });
    }
  }
};

const cmd = (method, params = {}) => {
  const i = ++id;
  ws.send(JSON.stringify({ id: i, method, params }));
  return new Promise((r) => pend.set(i, r));
};
const evaluate = async (expr) => {
  const r = await cmd("Runtime.evaluate", { expression: expr, awaitPromise: true, returnByValue: true });
  if (r.exceptionDetails) throw new Error(r.exceptionDetails.exception?.description || JSON.stringify(r.exceptionDetails));
  return r.result?.value;
};
const shot = async (name) => {
  const { data } = await cmd("Page.captureScreenshot", { format: "png", captureBeyondViewport: false });
  writeFileSync(`shots/${name}`, Buffer.from(data, "base64"));
  writeFileSync(`${OUT}/${name}`, Buffer.from(data, "base64"));
};
const waitFor = async (expr, ms = 20000, label = "") => {
  const t0 = Date.now();
  while (Date.now() - t0 < ms) {
    if (await evaluate(expr)) return true;
    await sleep(200);
  }
  console.error("waitFor 超时:", label || expr);
  return false;
};
const setInput = async (sel, value) => evaluate(`(() => { const el=document.querySelector(${JSON.stringify(sel)}); if(!el) return false;
  const proto = el.tagName === 'TEXTAREA' ? HTMLTextAreaElement.prototype : HTMLInputElement.prototype;
  Object.getOwnPropertyDescriptor(proto,'value').set.call(el, ${JSON.stringify(value)});
  el.dispatchEvent(new Event('input',{bubbles:true})); return true; })()`);

const results = [];
const assert = (name, cond, extra = "") => {
  results.push(`${cond ? "✅ PASS" : "❌ FAIL"}  ${name}${extra ? "  ·  " + extra : ""}`);
  if (!cond) console.error("FAILED:", name, extra);
};
const currentC = () => evaluate(`(() => { const m = location.search.match(/[?&]c=(\\d+)/); return m ? Number(m[1]) : null; })()`);
const storedId = () => evaluate(`(() => { try { return localStorage.getItem('yanai.lastConversationId'); } catch (e) { return 'THROW'; } })()`);
const markRequests = () => { requests.length = 0; };
const countRequests = (suffix) => requests.filter((r) => r.url.split("?")[0].endsWith(suffix)).length;
const countPath = (re) => requests.filter((r) => re.test(r.url.split("?")[0])).length;

await cmd("Page.enable");
await cmd("Runtime.enable");
await cmd("Network.enable");
await cmd("Emulation.setDeviceMetricsOverride", { width: 1440, height: 980, deviceScaleFactor: 1, mobile: false });

// ---------- 准备：登录一个新账号，建两个对话，最后停在 A ----------
await cmd("Page.navigate", { url: `${WEB}/` });
await sleep(1800);
if (await evaluate(`!!document.querySelector('.logoutButton')`)) {
  await evaluate(`document.querySelector('.logoutButton').click(); 'logout'`);
  await sleep(1200);
}
assert("登录页出现", await waitFor(`!!document.querySelector('.authCard')`, 15000, "authCard"));
await evaluate(`document.querySelector('.linkButton')?.click(); 'reg'`);
await sleep(400);
const email = `p10b.${Date.now().toString(36)}@example.com`;
const password = "Yanai2026pass";
await evaluate(`(() => { const els=document.querySelectorAll('.field input'); const set=(el,v)=>{Object.getOwnPropertyDescriptor(HTMLInputElement.prototype,'value').set.call(el,v);el.dispatchEvent(new Event('input',{bubbles:true}))};
  set(els[0], ${JSON.stringify(email)}); set(els[1], ${JSON.stringify(password)}); return 'filled'; })()`);
await evaluate(`document.querySelector('.primaryButton')?.click(); 'submit'`);
assert("注册后进入工作台", await waitFor(`!!document.querySelector('.shell')`, 25000, "shell"));
await sleep(1200);

await evaluate(`document.querySelector('.newChat')?.click(); 'newA'`);
await waitFor(`!!document.querySelector('.messages')`, 15000, "A");
await sleep(900);
const convA = await currentC();

await evaluate(`document.querySelector('.newChat')?.click(); 'newB'`);
await sleep(1500);
const convB = await currentC();
assert("准备完成：两个对话，最后停在 A", convA > 0 && convB > 0 && convA !== convB, `A=${convA} B=${convB}`);

// 从 B 切回 A，让“最后打开的对话”= A
await evaluate(`(() => { const items=[...document.querySelectorAll('.convItem')]; const t=items[1]; if(!t) return false; t.click(); return true; })()`);
await waitFor(`!!document.querySelector('.messages')`, 12000, "back-to-A");
await sleep(800);
assert("切回 A 后 URL 指向 A", (await currentC()) === convA, `c=${await currentC()}`);

// ---------- 1. StrictMode：一次刷新只应各发一次请求 ----------
markRequests();
await cmd("Page.reload", { ignoreCache: true });
await sleep(4500);
const meCount = countRequests("/api/v1/auth/me");
const listCount = countPath(/\/api\/v1\/conversations$/);
const detailCount = countPath(new RegExp(`/api/v1/conversations/${convA}$`));
assert("刷新后 /api/v1/me 只请求 1 次", meCount === 1, `count=${meCount}`);
assert("刷新后对话列表只请求 1 次", listCount === 1, `count=${listCount}`);
assert("刷新后打开对话只请求 1 次（无重复打开）", detailCount === 1, `count=${detailCount}`);
await shot("p10b-01-single-request.png");

// ---------- 2. localStorage 被禁用：仍能从 URL 恢复 ----------
const disableStorage = await cmd("Page.addScriptToEvaluateOnNewDocument", {
  source: `Object.defineProperty(window, 'localStorage', { configurable: true, get() { throw new Error('SecurityError: storage disabled'); } });`,
});
const disableStorageId = disableStorage?.identifier;
markRequests();
await cmd("Page.reload", { ignoreCache: true });
await sleep(4500);
assert("存储被禁用时刷新不报错", await evaluate(`!document.querySelector('.errorBar')`));
assert("存储被禁用时仍恢复到对话 A（靠 URL ?c=）", await evaluate(`!!document.querySelector('.messages')`) && (await currentC()) === convA,
  `c=${await currentC()}`);
assert("存储被禁用时页面没有崩成欢迎页", await evaluate(`!document.querySelector('.welcome')`));
await shot("p10b-02-storage-disabled-url-restore.png");

// ---------- 3. localStorage 被禁用且 URL 不带 ?c=：回落到列表最新一条 ----------
markRequests();
await cmd("Page.navigate", { url: `${WEB}/` });
await sleep(4500);
assert("无 ?c= 且无存储时仍打开对话（不是欢迎页）", await evaluate(`!!document.querySelector('.messages')`));
assert("无 ?c= 且无存储时回落到最新一条对话 B", (await currentC()) === convB, `c=${await currentC()} expect B=${convB}`);
await shot("p10b-03-storage-disabled-fallback.png");

// 解除存储禁用（只影响新文档），刷新让当前页恢复正常的 localStorage
await cmd("Page.removeScriptToEvaluateOnNewDocument", { identifier: disableStorageId });
await cmd("Page.reload", { ignoreCache: true });
await sleep(4000);
assert("解除存储禁用后 localStorage 可正常使用", (await storedId()) !== "THROW", `stored=${await storedId()}`);

// ---------- 4. 打开对话 404：清记忆、不卡在错误上 ----------
await cmd("Fetch.enable", { patterns: [{ urlPattern: "*/api/v1/conversations/*", requestStage: "Request" }] });
fault = "404";
markRequests();
await evaluate(`(() => { const items=[...document.querySelectorAll('.convItem')]; const t=items[1]; if(!t) return false; t.click(); return true; })()`);
await sleep(2500);
assert("404 时页面出现错误提示", await evaluate(`!!document.querySelector('.errorBar')`));
assert("404 后清掉 localStorage 记忆", (await storedId()) === null, `stored=${await storedId()}`);
assert("404 后 URL 不再指向失效对话", (await currentC()) === null, `c=${await currentC()}`);
fault = null;
markRequests();
await cmd("Page.reload", { ignoreCache: true });
await sleep(4500);
const retried404 = countPath(new RegExp(`/api/v1/conversations/${convA}$`));
assert("404 之后刷新不会再去请求失效对话（无循环）", retried404 === 0, `count=${retried404}`);
assert("404 之后刷新回到可用对话", await evaluate(`!!document.querySelector('.messages')`) && (await currentC()) !== null);
await shot("p10b-04-after-404.png");

// ---------- 5. 打开对话 401：保留记忆，重新登录后回到原对话 ----------
// 先确定当前停留在某个对话上（记下 id），再注入 401
const convNow = await currentC();
fault = "401";
markRequests();
await evaluate(`(() => {
  const items=[...document.querySelectorAll('.convItem')];
  const t = items.find(e => e.classList.contains('active')) || items[0];
  if(!t) return false; t.click(); return true; })()`);
await sleep(2500);
assert("401 后回到登录页", await waitFor(`!!document.querySelector('.authCard')`, 12000, "auth-after-401"));
assert("401 后 localStorage 仍保留对话 id（不清有效会话）", String(await storedId()) === String(convNow), `stored=${await storedId()} expect=${convNow}`);
assert("401 后 URL 仍保留 ?c=（重新登录可回到原处）", (await currentC()) === convNow, `c=${await currentC()}`);
await shot("p10b-05-after-401-login-page.png");

fault = null;
// 重新登录，应自动回到原对话
await setInput(".field input", email);
await evaluate(`(() => { const els=document.querySelectorAll('.field input'); const set=(el,v)=>{Object.getOwnPropertyDescriptor(HTMLInputElement.prototype,'value').set.call(el,v);el.dispatchEvent(new Event('input',{bubbles:true}))}; set(els[0], ${JSON.stringify(email)}); set(els[1], ${JSON.stringify(password)}); return true; })()`);
await evaluate(`document.querySelector('.primaryButton')?.click(); 'login'`);
assert("重新登录后进入工作台", await waitFor(`!!document.querySelector('.shell')`, 25000, "shell-after-relogin"));
assert("重新登录后自动回到 401 之前的对话", await waitFor(`!!document.querySelector('.messages')`, 20000, "restore-after-relogin") && (await currentC()) === convNow,
  `c=${await currentC()} expect=${convNow}`);
await shot("p10b-06-restored-after-relogin.png");

// ---------- 汇总 ----------
const pass = results.filter((r) => r.startsWith("✅")).length;
const fail = results.filter((r) => r.startsWith("❌")).length;
const report = [
  "盐AI 第十阶段补充 · 恢复健壮性端到端（真实 chromium + 真实 reload + 真实 PostgreSQL，无任何模型调用）",
  `时间：${new Date().toISOString()}`,
  `测试账号：${email}`,
  `对话 A id=${convA}　对话 B id=${convB}`,
  "",
  ...results,
  "",
  `合计：${pass} 通过 / ${fail} 失败`,
].join("\n");
writeFileSync(`${OUT}/e2e-restore-robustness.txt`, report + "\n");
console.log("\n" + report);
try { p.kill(); } catch {}
process.exit(fail ? 1 : 0);
