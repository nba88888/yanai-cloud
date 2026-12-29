// 第五阶段端到端：真实注册 → 发消息自动生成记忆 → 记忆中心 列表/筛选/搜索/详情/编辑/授权/自动开关
import { spawn } from "node:child_process";
import { writeFileSync, mkdirSync } from "node:fs";

const CH = "/usr/local/bin/chromium";
mkdirSync("shots", { recursive: true });
const p = spawn(CH, ["--headless=new", "--no-sandbox", "--disable-gpu", "--hide-scrollbars",
  "--remote-debugging-port=9579", "--user-data-dir=/tmp/e2e-p5", "--window-size=1440,980", "about:blank"],
  { stdio: "ignore" });
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
let url;
for (let i = 0; i < 60; i++) {
  try {
    const l = await (await fetch("http://127.0.0.1:9579/json/list")).json();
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
await cmd("Emulation.setDeviceMetricsOverride", { width: 1440, height: 980, deviceScaleFactor: 1, mobile: false });
const waitFor = async (sel, ms = 15000) => {
  const t0 = Date.now();
  while (Date.now() - t0 < ms) {
    if (await evaluate(`!!document.querySelector(${JSON.stringify(sel)})`)) return true;
    await sleep(250);
  }
  return false;
};

await cmd("Page.navigate", { url: "http://127.0.0.1:3000/" });
// 复用过的浏览器目录可能还带着旧登录态，先退出
await sleep(1500);
if (await evaluate(`!!document.querySelector('.logoutButton')`)) {
  await evaluate(`document.querySelector('.logoutButton').click(); 'logout'`);
  await sleep(1200);
}
console.log("登录页就绪:", await waitFor('.authCard'));
await evaluate(`document.querySelector('.linkButton')?.click(); 'reg'`);
await sleep(500);
console.log("注册表单就绪:", await waitFor('.field input'));
const email = `p5e2e.${Date.now().toString(36)}@example.com`;
await evaluate(`(() => { const els=document.querySelectorAll('.field input'); const set=(el,v)=>{Object.getOwnPropertyDescriptor(HTMLInputElement.prototype,'value').set.call(el,v);el.dispatchEvent(new Event('input',{bubbles:true}))}; set(els[0], ${JSON.stringify(email)}); set(els[1],'Yanai2026pass'); return 'filled'; })()`);
await evaluate(`document.querySelector('.primaryButton')?.click(); 'submit'`);
await sleep(4000);
console.log("进入工作台:", await evaluate(`!!document.querySelector('.shell')`));

// 发消息触发自动抽取（当前没有配置任何真实 Key，走"只存云端 + 自动记忆"路径）
await evaluate(`document.querySelector('.newChat')?.click(); 'new'`);
await sleep(1500);
await evaluate(`(() => { const el=document.querySelector('.composer textarea'); Object.getOwnPropertyDescriptor(HTMLTextAreaElement.prototype,'value').set.call(el,'我叫周杨，在开发盐AI第五阶段。我喜欢极简风格的回答。我的手机号是13900002222。'); el.dispatchEvent(new Event('input',{bubbles:true})); return 'typed'; })()`);
await evaluate(`document.querySelector('.sendButton')?.click(); 'send'`);
await sleep(3200);
console.log("提示:", await evaluate(`document.querySelector('.noticeRow')?.textContent || null`));

// 打开记忆中心
await evaluate(`(() => { const it=[...document.querySelectorAll('.sideItem')].find(e=>e.textContent.includes('长期记忆')); it?.click(); return !!it; })()`);
await sleep(1800);
await shot("p5-01-memory-list.png");
console.log("记忆卡片:", await evaluate(`[...document.querySelectorAll('.memCard')].map(c=>c.querySelector('.memCardTitle')?.textContent)`));
console.log("分类计数:", await evaluate(`[...document.querySelectorAll('.memChip')].map(c=>c.textContent)`));

// 分类筛选：用户偏好
await evaluate(`(() => { const c=[...document.querySelectorAll('.memChip')].find(e=>e.textContent.includes('用户偏好')); c?.click(); return !!c; })()`);
await sleep(900);
await shot("p5-02-filter.png");

// 搜索
await evaluate(`(() => { const el=document.querySelector('.memSearch input'); Object.getOwnPropertyDescriptor(HTMLInputElement.prototype,'value').set.call(el,'极简'); el.dispatchEvent(new Event('input',{bubbles:true})); return 'ok'; })()`);
await sleep(1200);
console.log("搜索命中:", await evaluate(`document.querySelectorAll('.memCard').length`));
await shot("p5-03-search.png");

// 待授权：同意保存
await evaluate(`(() => { const el=document.querySelector('.memSearch input'); Object.getOwnPropertyDescriptor(HTMLInputElement.prototype,'value').set.call(el,''); el.dispatchEvent(new Event('input',{bubbles:true})); const c=[...document.querySelectorAll('.memChip')].find(e=>e.textContent.includes('待授权')); c?.click(); return !!c; })()`);
await sleep(1200);
await shot("p5-04-pending-consent.png");
console.log("待授权条目:", await evaluate(`[...document.querySelectorAll('.memCard')].map(c=>c.querySelector('.memCardTitle')?.textContent)`));

// 详情 + 编辑
await evaluate(`(() => { const c=[...document.querySelectorAll('.memChip')].find(e=>e.textContent.startsWith('全部')); c?.click(); return !!c; })()`);
await sleep(1000);
await evaluate(`(() => { const b=[...document.querySelectorAll('.memMiniBtn')].find(e=>e.textContent.includes('详情')); b?.click(); return !!b; })()`);
await sleep(1200);
await shot("p5-05-detail.png");
console.log("详情字段:", await evaluate(`document.querySelector('.memSource')?.textContent`));

// 自动记忆开关：关掉
await evaluate(`(() => { const s=document.querySelector('.memSwitch input'); s?.click(); return s?.checked; })()`);
await sleep(1400);
await shot("p5-06-auto-off.png");
console.log("自动记忆开关状态:", await evaluate(`document.querySelector('.memSwitch span')?.textContent`));

console.log("账号:", await evaluate(`document.querySelector('.accountMail')?.textContent`));
ws.close(); p.kill();
