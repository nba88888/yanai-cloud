// 第六阶段端到端：注册 → 上传多格式文件 → 列表/检索/预览/注入告警/未连模型提示
import { spawn } from "node:child_process";
import { writeFileSync, mkdirSync } from "node:fs";

const CH = "/usr/local/bin/chromium";
mkdirSync("shots", { recursive: true });
const p = spawn(CH, ["--headless=new", "--no-sandbox", "--disable-gpu", "--hide-scrollbars",
  "--remote-debugging-port=9581", "--user-data-dir=/tmp/e2e-p6", "--window-size=1440,980", "about:blank"],
  { stdio: "ignore" });
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
let url;
for (let i = 0; i < 60; i++) {
  try {
    const l = await (await fetch("http://127.0.0.1:9581/json/list")).json();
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
const waitFor = async (sel, ms = 15000) => {
  const t0 = Date.now();
  while (Date.now() - t0 < ms) {
    if (await evaluate(`!!document.querySelector(${JSON.stringify(sel)})`)) return true;
    await sleep(250);
  }
  return false;
};

await cmd("Page.enable"); await cmd("Runtime.enable"); await cmd("DOM.enable");
await cmd("Emulation.setDeviceMetricsOverride", { width: 1440, height: 980, deviceScaleFactor: 1, mobile: false });
await cmd("Page.navigate", { url: "http://127.0.0.1:3000/" });
await sleep(1500);
if (await evaluate(`!!document.querySelector('.logoutButton')`)) {
  await evaluate(`document.querySelector('.logoutButton').click(); 'logout'`);
  await sleep(1200);
}
console.log("登录页:", await waitFor(".authCard"));
await evaluate(`document.querySelector('.linkButton')?.click(); 'reg'`);
console.log("输入框数量:", await evaluate(`document.querySelectorAll('.field input').length`));
await sleep(500);
const email = `p6e2e.${Date.now().toString(36)}@example.com`;
await evaluate(`(() => { const els=document.querySelectorAll('.field input'); const set=(el,v)=>{Object.getOwnPropertyDescriptor(HTMLInputElement.prototype,'value').set.call(el,v);el.dispatchEvent(new Event('input',{bubbles:true}))}; set(els[0], ${JSON.stringify(email)}); set(els[1],'Yanai2026pass'); return 'filled'; })()`);
await evaluate(`document.querySelector('.primaryButton')?.click(); 'submit'`);
await waitFor(".shell", 20000);
console.log("进入工作台:", await evaluate(`!!document.querySelector('.shell')`));

// 打开文件知识库
await evaluate(`(() => { const it=[...document.querySelectorAll('.sideItem')].find(e=>e.textContent.includes('文件与知识库')); it?.click(); return !!it; })()`);
await waitFor(".kbPanel");
await sleep(800);
await shot("p6-00-empty.png");

// 通过 CDP 设置隐藏 input 的文件（等同用户选文件）
const { root } = await cmd("DOM.getDocument", { depth: -1 });
for (const f of ["/tmp/p6-e2e/季度说明.txt", "/tmp/p6-e2e/会议纪要.md", "/tmp/p6-e2e/可疑文档.txt"]) {
  const { nodeId } = await cmd("DOM.querySelector", { nodeId: root.nodeId, selector: 'input[type="file"]' });
  await cmd("DOM.setFileInputFiles", { nodeId, files: [f] });
  await sleep(2200);
}
console.log("上传后文件:", await evaluate(`[...document.querySelectorAll('.kbCardTop b')].map(e=>e.textContent)`));
await shot("p6-01-file-list.png");

// 内容检索
await evaluate(`(() => { const el=document.querySelector('.kbSearch input'); Object.getOwnPropertyDescriptor(HTMLInputElement.prototype,'value').set.call(el,'季度收入'); el.dispatchEvent(new Event('input',{bubbles:true})); return 'typed'; })()`);
await evaluate(`(() => { const b=[...document.querySelectorAll('.memMiniBtn')].find(e=>e.textContent.includes('检索内容')); b?.click(); return !!b; })()`);
await sleep(1500);
console.log("检索结果:", await evaluate(`[...document.querySelectorAll('.kbHitFile')].map(e=>e.textContent)`));
await shot("p6-02-search.png");

// 打开第一个文件详情
await evaluate(`(() => { const c=[...document.querySelectorAll('.kbCard')].find(e=>e.textContent.includes('季度说明')); c?.click(); return !!c; })()`);
await sleep(1400);
console.log("预览:", await evaluate(`document.querySelector('.kbPreview pre')?.textContent?.slice(0,60)`));
await shot("p6-03-detail-preview.png");

// 打开可疑文档：注入告警 + 未连模型提示
await evaluate(`(() => { const c=[...document.querySelectorAll('.kbCard')].find(e=>e.textContent.includes('可疑文档')); c?.click(); return !!c; })()`);
await sleep(1400);
console.log("注入告警:", await evaluate(`document.querySelector('.kbWarnBox')?.textContent`));
console.log("未连模型提示:", await evaluate(`document.querySelector('.kbNoModel')?.textContent?.replace(/\\s+/g,' ').slice(0,80)`));
await shot("p6-04-injection-warning.png");

console.log("账号:", await evaluate(`document.querySelector('.accountMail')?.textContent`));
ws.close(); p.kill();
