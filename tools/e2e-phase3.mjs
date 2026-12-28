// 第三阶段端到端：注册 → 工作台 → 设备管理面板 → 移动视口
import { spawn } from "node:child_process";
import { writeFileSync, mkdirSync } from "node:fs";

const CH = "/usr/local/bin/chromium";
mkdirSync("shots", { recursive: true });
const p = spawn(CH, ["--headless=new", "--no-sandbox", "--disable-gpu", "--hide-scrollbars",
  "--remote-debugging-port=9571", "--user-data-dir=/tmp/e2e-p3", "--window-size=1440,960", "about:blank"],
  { stdio: "ignore" });
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

let url;
for (let i = 0; i < 50; i++) {
  try {
    const l = await (await fetch("http://127.0.0.1:9571/json/list")).json();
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
const shot = async (name) => {
  const { data } = await cmd("Page.captureScreenshot", { format: "png" });
  writeFileSync(`shots/${name}`, Buffer.from(data, "base64"));
  console.log("shot:", name);
};

await cmd("Page.enable"); await cmd("Runtime.enable");
await cmd("Emulation.setDeviceMetricsOverride", { width: 1440, height: 960, deviceScaleFactor: 1, mobile: false });
await cmd("Page.navigate", { url: "http://127.0.0.1:3000/" });
await sleep(3500);
await shot("p3-01-login.png");
console.log("登录页提示:", await evaluate(`document.querySelector('.authFoot')?.textContent.trim()`));

const email = `p3e2e.${Date.now().toString(36)}@example.com`;
await evaluate(`document.querySelector('.linkButton')?.click(); 'switch'`);
await sleep(800);
await evaluate(`(() => {
  const els = document.querySelectorAll('.field input');
  const set = (el, v) => { Object.getOwnPropertyDescriptor(HTMLInputElement.prototype,'value').set.call(el, v); el.dispatchEvent(new Event('input',{bubbles:true})); };
  set(els[0], ${JSON.stringify(email)}); set(els[1], 'Yanai2026pass');
  return els.length;
})()`);
await sleep(300);
await evaluate(`document.querySelector('.primaryButton')?.click(); 'submit'`);
await sleep(4000);
console.log("进入工作台:", await evaluate(`!!document.querySelector('.shell')`),
  "| localStorage 里是否还有 token:", await evaluate(`!!localStorage.getItem('yanai.token')`),
  "| 错误:", await evaluate(`document.querySelector('.errorBar')?.textContent || null`));
await shot("p3-02-workbench.png");

await evaluate(`document.querySelector('.newChat')?.click(); 'new'`);
await sleep(2000);
await evaluate(`(() => {
  const el = document.querySelector('.composer textarea');
  Object.getOwnPropertyDescriptor(HTMLTextAreaElement.prototype,'value').set.call(el, '第三阶段联调：这条消息写入 PostgreSQL');
  el.dispatchEvent(new Event('input',{bubbles:true}));
  return 'ok';
})()`);
await sleep(300);
await evaluate(`document.querySelector('.sendButton')?.click(); 'sent'`);
await sleep(3500);
await shot("p3-03-message.png");

// 设备管理
await evaluate(`document.querySelector('.settingsButton')?.click(); 'open'`);
await sleep(2500);
console.log("设备条目:", await evaluate(`[...document.querySelectorAll('.deviceItem b')].map(e=>e.textContent)`));
await shot("p3-04-devices.png");

// 修改密码页
await evaluate(`(() => { const tabs=[...document.querySelectorAll('.modalTabs .tab')]; tabs[1]?.click(); return 'tab'; })()`);
await sleep(1200);
await shot("p3-05-password.png");
await evaluate(`document.querySelector('.modalHead .iconButton')?.click(); 'close'`);
await sleep(600);

await cmd("Emulation.setDeviceMetricsOverride", { width: 390, height: 844, deviceScaleFactor: 2, mobile: true });
await sleep(1500);
await shot("p3-06-mobile.png");
await evaluate(`document.querySelector('.settingsButton')?.click(); 'open'`);
await sleep(2000);
await shot("p3-07-mobile-devices.png");

const state = await evaluate(`(() => ({
  account: document.querySelector('.accountMail')?.textContent || null,
  cookiesReadable: document.cookie,
  convs: [...document.querySelectorAll('.convItem .convTitle')].map(e => e.textContent),
  messages: [...document.querySelectorAll('.message p')].map(e => e.textContent),
}))()`);
console.log(JSON.stringify({ email, ...state }, null, 1));
ws.close(); p.kill();
