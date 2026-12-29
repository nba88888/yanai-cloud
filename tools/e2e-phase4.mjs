// 第四阶段端到端：模型清单（已连接/未连接）→ 真实 SSE 流式回复 → 用量面板
import { spawn } from "node:child_process";
import { writeFileSync, mkdirSync } from "node:fs";

const CH = "/usr/local/bin/chromium";
mkdirSync("shots", { recursive: true });
const p = spawn(CH, ["--headless=new", "--no-sandbox", "--disable-gpu", "--hide-scrollbars",
  "--remote-debugging-port=9575", "--user-data-dir=/tmp/e2e-p4", "--window-size=1440,960", "about:blank"],
  { stdio: "ignore" });
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
let url;
for (let i = 0; i < 50; i++) {
  try {
    const l = await (await fetch("http://127.0.0.1:9575/json/list")).json();
    const t = l.find((x) => x.type === "page");
    if (t) { url = t.webSocketDebuggerUrl; break; }
  } catch {}
  await sleep(250);
}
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
const shot = async (name) => { const { data } = await cmd("Page.captureScreenshot", { format: "png" }); writeFileSync(`shots/${name}`, Buffer.from(data, "base64")); console.log("shot:", name); };

await cmd("Page.enable"); await cmd("Runtime.enable");
await cmd("Emulation.setDeviceMetricsOverride", { width: 1440, height: 960, deviceScaleFactor: 1, mobile: false });
await cmd("Page.navigate", { url: "http://127.0.0.1:3000/" });
await sleep(3500);
await evaluate(`document.querySelector('.linkButton')?.click(); 'reg'`);
await sleep(700);
const email = `p4e2e.${Date.now().toString(36)}@example.com`;
await evaluate(`(() => { const els=document.querySelectorAll('.field input'); const set=(el,v)=>{Object.getOwnPropertyDescriptor(HTMLInputElement.prototype,'value').set.call(el,v);el.dispatchEvent(new Event('input',{bubbles:true}))}; set(els[0], ${JSON.stringify(email)}); set(els[1],'Yanai2026pass'); return 'filled'; })()`);
await sleep(300);
await evaluate(`document.querySelector('.primaryButton')?.click(); 'submit'`);
await sleep(4000);
console.log("进入工作台:", await evaluate(`!!document.querySelector('.shell')`), "| 模型状态文案:", await evaluate(`document.querySelector('.safeLabel')?.textContent`));

await evaluate(`document.querySelector('.newChat')?.click(); 'new'`);
await sleep(1800);
// 打开模型选择
await evaluate(`document.querySelector('.modelSelect')?.click(); 'pick'`);
await sleep(900);
console.log("模型条目:", await evaluate(`[...document.querySelectorAll('.modelItem b')].map(e=>e.textContent)`));
await shot("p4-01-model-picker.png");
// 选 Groq（stub 已连接）
await evaluate(`(() => { const items=[...document.querySelectorAll('.modelItem')]; const t=items.find(i=>i.textContent.includes('Llama')); t?.click(); return t? t.textContent : 'none'; })()`);
await sleep(600);

await evaluate(`(() => { const el=document.querySelector('.composer textarea'); Object.getOwnPropertyDescriptor(HTMLTextAreaElement.prototype,'value').set.call(el,'用一句话证明你是真实流式输出'); el.dispatchEvent(new Event('input',{bubbles:true})); return 'typed'; })()`);
await sleep(300);
await evaluate(`document.querySelector('.sendButton')?.click(); 'send'`);
await sleep(1200);
await shot("p4-02-streaming.png");
await sleep(3000);
await shot("p4-03-reply.png");
console.log("回复文本:", await evaluate(`[...document.querySelectorAll('.message')].map(m=>m.textContent).slice(-2)`));
console.log("提示:", await evaluate(`document.querySelector('.noticeRow')?.textContent || null`));

// 用量面板
await evaluate(`document.querySelector('.settingsButton')?.click(); 'settings'`);
await sleep(1500);
await evaluate(`(() => { const tabs=[...document.querySelectorAll('.modalTabs .tab')]; tabs[2]?.click(); return 'models-tab'; })()`);
await sleep(2000);
await shot("p4-04-usage.png");
console.log("模型连接数:", await evaluate(`document.querySelector('.modalBody .modalHint')?.textContent`));
console.log("用量行:", await evaluate(`[...document.querySelectorAll('.usageList li')].map(e=>e.textContent)`));

const state = await evaluate(`(() => ({ email: document.querySelector('.accountMail')?.textContent }))()`);
console.log(JSON.stringify({ ...state }, null, 1));
ws.close(); p.kill();
