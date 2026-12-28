import { spawn } from "node:child_process";
import { writeFileSync, mkdirSync } from "node:fs";
const CH = "/usr/local/bin/chromium";
mkdirSync("shots", { recursive: true });
const p = spawn(CH, ["--headless=new","--no-sandbox","--disable-gpu","--hide-scrollbars",
  "--remote-debugging-port=9567","--user-data-dir=/tmp/e2e-prof2","--window-size=1440,900","about:blank"], { stdio: "ignore" });
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
let url;
for (let i = 0; i < 50; i++) {
  try { const l = await (await fetch("http://127.0.0.1:9567/json/list")).json();
    const t = l.find((x) => x.type === "page"); if (t) { url = t.webSocketDebuggerUrl; break; } } catch {}
  await sleep(250);
}
const ws = new WebSocket(url); await new Promise((r) => (ws.onopen = r));
let id = 0; const pend = new Map();
ws.onmessage = (e) => { const m = JSON.parse(e.data); if (m.id && pend.has(m.id)) { pend.get(m.id)(m.result); pend.delete(m.id); } };
const cmd = (method, params = {}) => { const i = ++id; ws.send(JSON.stringify({ id: i, method, params })); return new Promise((r) => pend.set(i, r)); };
const evaluate = async (expr) => {
  const r = await cmd("Runtime.evaluate", { expression: expr, awaitPromise: true, returnByValue: true });
  if (r.exceptionDetails) throw new Error(r.exceptionDetails.exception?.description || JSON.stringify(r.exceptionDetails));
  return r.result?.value;
};
const shot = async (name) => { const { data } = await cmd("Page.captureScreenshot", { format: "png" }); writeFileSync(`shots/${name}`, Buffer.from(data, "base64")); console.log("shot:", name); };

await cmd("Page.enable"); await cmd("Runtime.enable");
await cmd("Emulation.setDeviceMetricsOverride", { width: 1440, height: 900, deviceScaleFactor: 1, mobile: false });
await cmd("Page.navigate", { url: "http://127.0.0.1:3000/" });
await sleep(4000);
await shot("p2-01-login.png");

const email = `e2e.${Date.now().toString(36)}@example.com`;

// 切到注册
await evaluate(`document.querySelector('.linkButton')?.click(); 'switch'`);
await sleep(900);

const fill = (selector, value) => `(() => {
  const el = document.querySelector(${JSON.stringify(selector)});
  if (!el) return 'MISSING:' + ${JSON.stringify(selector)};
  const proto = el instanceof HTMLTextAreaElement ? HTMLTextAreaElement.prototype : HTMLInputElement.prototype;
  Object.getOwnPropertyDescriptor(proto, 'value').set.call(el, ${JSON.stringify(value)});
  el.dispatchEvent(new Event('input', { bubbles: true }));
  return 'ok';
})()`;

console.log("填邮箱:", await evaluate(`(() => { const els = document.querySelectorAll('.field input'); return els.length; })()`));
await evaluate(`(() => {
  const els = document.querySelectorAll('.field input');
  const set = (el, v) => { Object.getOwnPropertyDescriptor(HTMLInputElement.prototype,'value').set.call(el, v); el.dispatchEvent(new Event('input',{bubbles:true})); };
  if (els[0]) set(els[0], ${JSON.stringify(email)});
  if (els[1]) set(els[1], 'yanai2026pass');
  return els.length;
})()`);
await sleep(400);
await evaluate(`document.querySelector('.primaryButton')?.click(); 'submit'`);
await sleep(3500);
console.log("是否进入工作台:", await evaluate(`!!document.querySelector('.shell')`), "| 错误:", await evaluate(`document.querySelector('.errorBar')?.textContent || null`));
await shot("p2-02-workbench.png");

await evaluate(`document.querySelector('.newChat')?.click(); 'clicked'`);
await sleep(2500);
console.log("输入框存在:", await evaluate(`!!document.querySelector('.composer textarea')`));

const text = "第二阶段联调：这条消息应该被写入 PostgreSQL";
console.log("输入消息:", await evaluate(fill(".composer textarea", text)));
await sleep(400);
await evaluate(`document.querySelector('.sendButton')?.click(); 'sent'`);
await sleep(4000);
await shot("p2-03-message.png");

const state = await evaluate(`(() => ({
  account: document.querySelector('.accountMail')?.textContent || null,
  convs: [...document.querySelectorAll('.convItem .convTitle')].map(e => e.textContent),
  messages: [...document.querySelectorAll('.message p')].map(e => e.textContent),
  notice: document.querySelector('.noticeRow')?.textContent || null,
  error: document.querySelector('.errorBar')?.textContent || null,
}))()`);
console.log(JSON.stringify({ email, ...state }, null, 1));
console.log("token 已存浏览器:", await evaluate(`!!localStorage.getItem('yanai.token')`));

await cmd("Emulation.setDeviceMetricsOverride", { width: 390, height: 844, deviceScaleFactor: 2, mobile: true });
await sleep(1800);
await shot("p2-04-mobile.png");
ws.close(); p.kill();
