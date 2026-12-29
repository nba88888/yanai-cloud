// 第八阶段端到端：设备配对 → 只读任务 → 写任务审批门 → 设备执行回执 → 页面显示结果
// 设备端用 Node 直接调真实 HTTP 接口（扮演桌面 Agent），页面侧全部真实点击
import { spawn } from "node:child_process";
import { writeFileSync, mkdirSync } from "node:fs";

const API = "http://127.0.0.1:8000";
const CH = "/usr/local/bin/chromium";
mkdirSync("shots", { recursive: true });
const p = spawn(CH, ["--headless=new", "--no-sandbox", "--disable-gpu", "--hide-scrollbars",
  "--remote-debugging-port=9588", "--user-data-dir=/tmp/e2e-p8", "--window-size=1440,980", "about:blank"],
  { stdio: "ignore" });
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
let url;
for (let i = 0; i < 60; i++) {
  try {
    const l = await (await fetch("http://127.0.0.1:9588/json/list")).json();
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
const shot = async (name) => { const { data } = await cmd("Page.captureScreenshot", { format: "png", captureBeyondViewport: false }); writeFileSync(`shots/${name}`, Buffer.from(data, "base64")); console.log("shot:", name); };
const waitFor = async (sel, ms = 15000) => {
  const t0 = Date.now();
  while (Date.now() - t0 < ms) {
    if (await evaluate(`!!document.querySelector(${JSON.stringify(sel)})`)) return true;
    await sleep(200);
  }
  return false;
};
const clickNav = async (label) => {
  const ok = await evaluate(`(() => { const b=[...document.querySelectorAll('.navItem')].find(e=>e.textContent.trim().startsWith(${JSON.stringify(label)})); if(!b) return false; b.click(); return true; })()`);
  await sleep(800);
  return ok;
};
const setInput = async (sel, value) => evaluate(`(() => { const el=document.querySelector(${JSON.stringify(sel)}); if(!el) return false;
  const proto = el.tagName === 'TEXTAREA' ? HTMLTextAreaElement.prototype : HTMLInputElement.prototype;
  Object.getOwnPropertyDescriptor(proto,'value').set.call(el, ${JSON.stringify(value)});
  el.dispatchEvent(new Event('input',{bubbles:true})); return true; })()`);
const clickText = async (text, scope = "button") => evaluate(`(() => {
  const b=[...document.querySelectorAll(${JSON.stringify(scope)})].find(e=>e.textContent.includes(${JSON.stringify(text)}));
  if(!b) return false; b.click(); return true; })()`);

const results = [];
const assert = (name, cond, extra = "") => { results.push(`${cond ? "✅" : "❌"} ${name}${extra ? " · " + extra : ""}`); };

// 设备端：直接用真实接口扮演桌面 Agent
const agent = {
  token: null,
  deviceId: null,
  async register(code, name) {
    const r = await fetch(`${API}/api/v1/agent/register`, {
      method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ code, name, platform: "windows", agent_version: "0.1.0", capabilities: ["env", "read_file", "list_dir", "command"] }),
    });
    const j = await r.json();
    if (!r.ok) throw new Error(`register ${r.status} ${JSON.stringify(j)}`);
    this.token = j.device_token; this.deviceId = j.device_id;
    return j;
  },
  async claim() {
    const r = await fetch(`${API}/api/v1/agent/claim`, { method: "POST", headers: { Authorization: `Bearer ${this.token}` } });
    return (await r.json()).task;
  },
  async report(uid, body) {
    const r = await fetch(`${API}/api/v1/agent/tasks/${uid}/result`, {
      method: "POST", headers: { "Content-Type": "application/json", Authorization: `Bearer ${this.token}` },
      body: JSON.stringify(body),
    });
    return { status: r.status, body: await r.json() };
  },
};

await cmd("Page.enable"); await cmd("Runtime.enable"); await cmd("DOM.enable");
await cmd("Emulation.setDeviceMetricsOverride", { width: 1440, height: 980, deviceScaleFactor: 1, mobile: false });
await cmd("Page.navigate", { url: "http://127.0.0.1:3000/" });
await sleep(1600);
if (await evaluate(`!!document.querySelector('.logoutButton')`)) {
  await evaluate(`document.querySelector('.logoutButton').click(); 'logout'`);
  await sleep(1400);
}
assert("登录页出现", await waitFor(".authCard"));
await evaluate(`document.querySelector('.linkButton')?.click(); 'reg'`);
await sleep(400);
const email = `p8e2e.${Date.now().toString(36)}@example.com`;
await evaluate(`(() => { const els=document.querySelectorAll('.field input'); const set=(el,v)=>{Object.getOwnPropertyDescriptor(HTMLInputElement.prototype,'value').set.call(el,v);el.dispatchEvent(new Event('input',{bubbles:true}))}; set(els[0], ${JSON.stringify(email)}); set(els[1],'Yanai2026pass'); return 'filled'; })()`);
await evaluate(`document.querySelector('.primaryButton')?.click(); 'submit'`);
assert("注册后进入工作台", await waitFor(".shell", 20000));
await sleep(1200);

assert("进入 Windows 电脑助手", await clickNav("Windows 电脑助手"));
await sleep(900);
const before = await evaluate(`document.querySelector('.content')?.textContent || ''`);
assert("未配对时如实显示空状态", /还没有任何设备接入/.test(before));
assert("四个统计卡存在", await evaluate(`document.querySelectorAll('.devStats .statCard').length === 4`));
await shot("p8-01-empty.png");

// 生成配对码并读取明文
assert("点击生成配对码", await clickText("生成配对码"));
await sleep(900);
const codeText = await evaluate(`document.querySelector('.pairCode')?.textContent.trim().split(' ')[0] || ''`);
assert("页面显示配对码", /^[A-Z0-9]{4}-[A-Z0-9]{4}$/.test(codeText), codeText);
await shot("p8-02-pair-code.png");

// 设备端注册
const reg = await agent.register(codeText, "办公室台式机");
assert("设备端用配对码注册成功", !!reg.device_token && reg.device_id > 0, `device_id=${reg.device_id}`);

// 刷新页面看到在线设备
await clickNav("AI 对话"); await sleep(400);
await clickNav("Windows 电脑助手"); await sleep(1200);
const afterReg = await evaluate(`document.querySelector('.content')?.textContent || ''`);
assert("页面显示设备在线", /在线/.test(afterReg) && /办公室台式机/.test(afterReg));
await shot("p8-03-device-online.png");

// 下发只读任务（env）
assert("选择指令类型 env", await evaluate(`(() => { const s=document.querySelectorAll('.field select')[1]; s.value='env'; s.dispatchEvent(new Event('change',{bubbles:true})); return s.value==='env'; })()`));
await sleep(400);
assert("填标题并提交", await (async () => {
  await setInput('.field input[placeholder="例如：看看机器状态"]', "看看机器状态");
  await sleep(200);
  return clickText("提交并排队");
})());
await sleep(1200);
const taskListText = await evaluate(`document.querySelector('.taskList')?.textContent || ''`);
assert("任务出现在列表且状态为已排队", /看看机器状态/.test(taskListText) && /已排队/.test(taskListText));
await shot("p8-04-read-task-queued.png");

// 设备端领取并回传
const t1 = await agent.claim();
assert("设备端领取到该任务", t1 && t1.kind === "env", t1?.task_uid);
const r1 = await agent.report(t1.task_uid, { status: "succeeded", result: "host=WIN-E2E cpu=8 mem=32GB disk=C:120GB", exit_code: 0 });
assert("设备端回传结果成功", r1.status === 200 && r1.body.status === "succeeded");

// 写任务：审批门
assert("切到命令类型", await evaluate(`(() => { const s=document.querySelectorAll('.field select')[1]; s.value='command'; s.dispatchEvent(new Event('change',{bubbles:true})); return s.value==='command'; })()`));
await sleep(500);
await setInput('.field input[placeholder=""]', "whoami");
await sleep(200);
assert("提交命令任务（需审批）", await clickText("提交（需审批）"));
await sleep(1200);
const pendingText = await evaluate(`document.querySelector('.taskList')?.textContent || ''`);
assert("写任务停在待审批", /待审批/.test(pendingText));
const noClaim = await agent.claim();
assert("未审批时设备领不到写任务", noClaim === null);
await shot("p8-05-pending-approval.png");

// 展开并批准
assert("展开待审批任务", await evaluate(`(() => { const rows=[...document.querySelectorAll('.taskRow')]; const row=rows.find(r=>r.textContent.includes('待审批')); if(!row) return false; row.querySelector('.taskHead').click(); return true; })()`));
await sleep(600);
assert("点击批准", await clickText("批准"));
await sleep(1200);
const afterApprove = await evaluate(`document.querySelector('.taskList')?.textContent || ''`);
assert("批准后进入队列", /已排队/.test(afterApprove));

const t2 = await agent.claim();
assert("批准后设备领到写任务", t2 && t2.kind === "command", t2?.task_uid);
const r2 = await agent.report(t2.task_uid, { status: "succeeded", result: "desktop-abc\\administrator", exit_code: 0 });
assert("写任务执行回传成功", r2.status === 200 && r2.body.status === "succeeded");

// 刷新页面看结果
await clickNav("AI 对话"); await sleep(400);
await clickNav("Windows 电脑助手"); await sleep(1400);
const finalText = await evaluate(`document.querySelector('.content')?.textContent || ''`);
assert("页面显示两条已完成任务", (finalText.match(/已完成/g) || []).length >= 2);
assert("待审批计数归零", /待审批\s*0/.test(finalText.replace(/\s+/g, " ")) || (await evaluate(`document.querySelector('.devStats .statCard:nth-child(3) b')?.textContent`)) === "0");
// 逐条展开（手风琴式，一次只展开一条），把每条的结果文本收起来比对
const rowCount = await evaluate(`document.querySelectorAll('.taskRow').length`);
let resultShown = "";
for (let i = 0; i < rowCount; i++) {
  await evaluate(`(() => { const r=document.querySelectorAll('.taskRow')[${i}]; r.querySelector('.taskHead').click(); return true; })()`);
  await sleep(450);
  resultShown += "|" + (await evaluate(`document.querySelectorAll('.taskRow')[${i}].querySelector('.taskPre.result')?.textContent || ''`));
}
assert("结果内容在页面上可见", /WIN-E2E/.test(resultShown) && /administrator/.test(resultShown), resultShown.slice(0, 50));
await shot("p8-06-results.png");

// 撤销设备 → 令牌失效
await evaluate(`window.confirm = () => true; 'confirm-patched'`);
assert("点击撤销设备", await clickText("撤销"));
await sleep(1400);
const afterRevoke = await evaluate(`document.querySelector('.content')?.textContent || ''`);
assert("撤销后回到空状态", /还没有任何设备接入/.test(afterRevoke));
const revokedClaim = await fetch(`${API}/api/v1/agent/claim`, { method: "POST", headers: { Authorization: `Bearer ${agent.token}` } });
assert("撤销后设备令牌 401", revokedClaim.status === 401, String(revokedClaim.status));
await shot("p8-07-revoked.png");

// 手机尺寸
await cmd("Emulation.setDeviceMetricsOverride", { width: 390, height: 844, deviceScaleFactor: 2, mobile: true });
await clickNav("Windows 电脑助手"); await sleep(1000);
const overflow = await evaluate(`document.documentElement.scrollWidth - document.documentElement.clientWidth`);
assert("手机 390×844 无横向溢出", overflow <= 1, `overflow=${overflow}px`);
await shot("p8-08-mobile.png");

console.log("\n" + results.join("\n"));
const failed = results.filter((r) => r.startsWith("❌")).length;
console.log(`\n==== phase8 e2e：通过 ${results.length - failed} 项，失败 ${failed} 项 ====`);
p.kill();
process.exit(failed === 0 ? 0 : 1);
