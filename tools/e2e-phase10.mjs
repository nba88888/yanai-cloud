// 第十阶段端到端：刷新后自动恢复上次打开的对话
// 真浏览器（chromium headless + CDP）真实 Page.reload，消息从真实后端 PostgreSQL 重新拉取
import { spawn } from "node:child_process";
import { writeFileSync, mkdirSync } from "node:fs";

const WEB = "http://127.0.0.1:3000";
const OUT = "evidence/phase10-restore";
mkdirSync(OUT, { recursive: true });
mkdirSync("shots", { recursive: true });

const CH = "/usr/local/bin/chromium";
const p = spawn(CH, ["--headless=new", "--no-sandbox", "--disable-gpu", "--hide-scrollbars",
  "--remote-debugging-port=9590", "--user-data-dir=/tmp/e2e-p10", "--window-size=1440,980", "about:blank"],
  { stdio: "ignore" });
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
let url;
for (let i = 0; i < 80; i++) {
  try {
    const l = await (await fetch("http://127.0.0.1:9590/json/list")).json();
    const t = l.find((x) => x.type === "page");
    if (t) { url = t.webSocketDebuggerUrl; break; }
  } catch {}
  await sleep(250);
}
if (!url) { console.error("chromium 启动失败"); process.exit(1); }

const ws = new WebSocket(url);
await new Promise((r) => (ws.onopen = r));
let id = 0; const pend = new Map();
ws.onmessage = (e) => { const m = JSON.parse(e.data); if (m.id && pend.has(m.id)) { pend.get(m.id)(m.result); pend.delete(m.id); } };
const cmd = (method, params = {}) => { const i = ++id; ws.send(JSON.stringify({ id: i, method, params })); return new Promise((r) => pend.set(i, r)); };
const evaluate = async (expr) => {
  const r = await cmd("Runtime.evaluate", { expression: expr, awaitPromise: true, returnByValue: true });
  if (r.exceptionDetails) throw new Error(r.exceptionDetails.exception?.description || JSON.stringify(r.exceptionDetails));
  return r.result?.value;
};
const shot = async (name) => {
  const { data } = await cmd("Page.captureScreenshot", { format: "png", captureBeyondViewport: false });
  writeFileSync(`shots/${name}`, Buffer.from(data, "base64"));
  writeFileSync(`${OUT}/${name}`, Buffer.from(data, "base64"));
  console.log("shot:", name);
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
const hasMsg = (t) => `[...document.querySelectorAll('.message p')].some(e=>e.textContent.includes(${JSON.stringify(t)}))`;

const results = [];
const assert = (name, cond, extra = "") => {
  results.push(`${cond ? "✅ PASS" : "❌ FAIL"}  ${name}${extra ? "  ·  " + extra : ""}`);
  if (!cond) console.error("FAILED:", name, extra);
};

// 云端数据核对：在页面内用真实登录 Cookie 走后端接口（/backend 是 next 的反代）
const cloudConversations = () => evaluate(
  `fetch('/backend/api/v1/conversations',{credentials:'include'}).then(r=>r.json()).catch(e=>null)`);
const cloudMessages = (cid) => evaluate(
  `fetch('/backend/api/v1/conversations/${cid}',{credentials:'include'}).then(r=>r.json()).then(j=>j.messages||[]).catch(()=>[])`);

await cmd("Page.enable"); await cmd("Runtime.enable");
await cmd("Emulation.setDeviceMetricsOverride", { width: 1440, height: 980, deviceScaleFactor: 1, mobile: false });

// ---------- 1. 全新用户：没有历史对话 -> 只有此时显示欢迎页 ----------
await cmd("Page.navigate", { url: `${WEB}/` });
await sleep(1800);
if (await evaluate(`!!document.querySelector('.logoutButton')`)) {
  await evaluate(`document.querySelector('.logoutButton').click(); 'logout'`);
  await sleep(1200);
}
assert("登录页出现", await waitFor(`!!document.querySelector('.authCard')`, 15000, "authCard"));
await evaluate(`document.querySelector('.linkButton')?.click(); 'reg'`);
await sleep(400);
const email = `p10e2e.${Date.now().toString(36)}@example.com`;
await evaluate(`(() => { const els=document.querySelectorAll('.field input'); const set=(el,v)=>{Object.getOwnPropertyDescriptor(HTMLInputElement.prototype,'value').set.call(el,v);el.dispatchEvent(new Event('input',{bubbles:true}))};
  set(els[0], ${JSON.stringify(email)}); set(els[1],'Yanai2026pass'); return 'filled'; })()`);
await evaluate(`document.querySelector('.primaryButton')?.click(); 'submit'`);
assert("注册后进入工作台", await waitFor(`!!document.querySelector('.shell')`, 25000, "shell"));
await sleep(1500);
assert("无历史对话时显示欢迎页", await waitFor(`!!document.querySelector('.welcome')`, 8000, "welcome"));
assert("此时没有消息区", await evaluate(`!document.querySelector('.messages')`));
assert("此时 URL 不带 ?c=", await evaluate(`!location.search.includes('c=')`));
await shot("p10-01-no-history-welcome.png");

// ---------- 2. 新建对话 A，发一条真实消息（落库）----------
await evaluate(`document.querySelector('.newChat')?.click(); 'new'`);
assert("新建对话后进入消息区", await waitFor(`!!document.querySelector('.messages')`, 15000, "messages"));
await sleep(800);
const MSG_A = `刷新恢复测试消息 ${Date.now().toString(36)}`;
await setInput(".composer textarea", MSG_A);
await sleep(300);
await evaluate(`document.querySelector('.sendButton')?.click(); 'send'`);
assert("消息 A 出现在页面", await waitFor(hasMsg(MSG_A), 30000, "msgA"));
await sleep(1500);
await shot("p10-02-conversation-a-sent.png");

const convA = await evaluate(`(() => { const m = location.search.match(/[?&]c=(\\d+)/); return m ? Number(m[1]) : null; })()`);
assert("打开对话后 URL 带上 ?c=", typeof convA === "number" && convA > 0, `c=${convA}`);
const storeA = await evaluate(`localStorage.getItem('yanai.lastConversationId')`);
assert("打开对话后 localStorage 记住 id", String(storeA) === String(convA), `stored=${storeA}`);
const listA = await cloudConversations();
assert("云端对话列表里存在该对话", Array.isArray(listA) && listA.some((c) => c.id === convA), `count=${listA?.length}`);
const msgsA = await cloudMessages(convA);
assert("云端已入库这条消息（刷新能取回的前提）",
  msgsA.some((m) => m.role === "user" && m.content === MSG_A), `messages=${msgsA.length}`);

// ---------- 3. 真实刷新：自动回到对话 A，并从云端重新加载完整消息 ----------
await cmd("Page.reload", { ignoreCache: true });
await sleep(4000);
assert("刷新后不再显示欢迎页", await evaluate(`!document.querySelector('.welcome')`));
assert("刷新后自动回到对话 A（消息区出现）", await waitFor(`!!document.querySelector('.messages')`, 20000, "messages-after-reload"));
assert("刷新后消息 A 仍在页面（从云端重新拉取，不是内存残留）", await waitFor(hasMsg(MSG_A), 20000, "msgA-after-reload"));
const afterCount = await evaluate(`document.querySelectorAll('.message').length`);
const cloudCount = (await cloudMessages(convA)).length;
assert("刷新后页面消息条数 == 云端消息条数", afterCount === cloudCount, `page=${afterCount} cloud=${cloudCount}`);
assert("刷新后 URL 仍是 ?c=" + convA, await evaluate(`location.search.includes('c=${convA}')`));
await shot("p10-03-after-reload-restored.png");

// ---------- 4. 再建对话 B（更新，但最后打开的仍是 A）：刷新必须回到 A 而不是最新一条 ----------
await evaluate(`document.querySelector('.newChat')?.click(); 'newB'`);
assert("创建对话 B", await waitFor(`!!document.querySelector('.messages')`, 15000, "B"));
await sleep(1200);
const convB = await evaluate(`(() => { const m = location.search.match(/[?&]c=(\\d+)/); return m ? Number(m[1]) : null; })()`);
assert("B 是另一个对话 id", typeof convB === "number" && convB > 0 && convB !== convA, `A=${convA} B=${convB}`);
const listB = await cloudConversations();
assert("B 排在云端列表最前面（比 A 更新）", Array.isArray(listB) && listB[0]?.id === convB, `top=${listB?.[0]?.id}`);

// 列表里 B 在最前、A 在第二（两条标题都是默认「新对话」），按顺序点第二条
const clickedA = await evaluate(`(() => {
  const items=[...document.querySelectorAll('.convItem')];
  const target=items[1];
  if(!target) return false; target.click(); return true; })()`);
assert("在侧栏点回对话 A", clickedA);
assert("A 的消息重新出现", await waitFor(hasMsg(MSG_A), 15000, "A-again"));
await sleep(600);

await cmd("Page.reload", { ignoreCache: true });
await sleep(4000);
assert("刷新后恢复到『最后打开的 A』而不是最新的 B", await waitFor(hasMsg(MSG_A), 20000, "A-after-second-reload"));
assert("刷新后 URL 指向 A（不是 B）", await evaluate(`location.search.includes('c=${convA}') && !location.search.includes('c=${convB}')`), `expect c=${convA}`);
await shot("p10-04-restore-last-opened-not-newest.png");

// ---------- 5. 删除当前对话：清记忆，刷新后回落列表第一条，且不报 404/错误 ----------
const deleted = await evaluate(`(() => {
  const items=[...document.querySelectorAll('.convItem')];
  const target=items[1];
  if(!target) return false;
  const btn=target.querySelector('button');
  if(!btn) return false; btn.click(); return true; })()`);
assert("删除对话 A", deleted);
await sleep(1600);
const storeAfterDelete = await evaluate(`localStorage.getItem('yanai.lastConversationId')`);
assert("删除后 localStorage 不再指向被删对话", storeAfterDelete !== String(convA), `stored=${storeAfterDelete}`);
await cmd("Page.reload", { ignoreCache: true });
await sleep(4000);
const listAfterDelete = await cloudConversations();
assert("云端 A 已被删除（历史按用户操作如实生效）", Array.isArray(listAfterDelete) && !listAfterDelete.some((c) => c.id === convA));
assert("刷新后回落到剩余对话（B），无错误条", await waitFor(`!document.querySelector('.errorBar')`, 12000, "no-error")
  && (await evaluate(`!!document.querySelector('.messages')`)), `top=${listAfterDelete?.[0]?.id}`);
await shot("p10-05-after-delete-fallback.png");

// ---------- 6. 登出后刷新：不残留对话 ----------
await evaluate(`document.querySelector('.logoutButton')?.click(); 'logout'`);
await sleep(2200);
await cmd("Page.reload", { ignoreCache: true });
await sleep(3000);
const storeAfterLogout = await evaluate(`localStorage.getItem('yanai.lastConversationId')`);
assert("登出后刷新回到登录页", await waitFor(`!!document.querySelector('.authCard')`, 15000, "auth-after-logout"));
assert("登出后 localStorage 已清空", storeAfterLogout === null, `stored=${storeAfterLogout}`);
assert("登出后没有残留消息区", await evaluate(`!document.querySelector('.messages')`));
await shot("p10-06-after-logout.png");

// ---------- 汇总 ----------
const pass = results.filter((r) => r.startsWith("✅")).length;
const fail = results.filter((r) => r.startsWith("❌")).length;
const report = [
  "盐AI 第十阶段 · 刷新恢复端到端测试（真实 chromium + 真实 Page.reload + 真实 PostgreSQL）",
  `时间：${new Date().toISOString()}`,
  `被测前端：${WEB}（后端数据经 /backend 反向代理取自真实库）`,
  `测试账号：${email}`,
  `对话 A id=${convA}　对话 B id=${convB}`,
  "",
  ...results,
  "",
  `合计：${pass} 通过 / ${fail} 失败`,
].join("\n");
writeFileSync(`${OUT}/e2e-refresh-restore.txt`, report + "\n");
console.log("\n" + report);
try { p.kill(); } catch {}
process.exit(fail ? 1 : 0);
