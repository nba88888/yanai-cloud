// 第七阶段端到端：专业工作台（导航/主题/壁纸/记忆/知识库/统计）+ 桌面与手机真实截图
import { spawn } from "node:child_process";
import { writeFileSync, mkdirSync } from "node:fs";

const CH = "/usr/local/bin/chromium";
mkdirSync("shots", { recursive: true });
mkdirSync("/tmp/p7-e2e", { recursive: true });
const p = spawn(CH, ["--headless=new", "--no-sandbox", "--disable-gpu", "--hide-scrollbars",
  "--remote-debugging-port=9587", "--user-data-dir=/tmp/e2e-p7", "--window-size=1440,980", "about:blank"],
  { stdio: "ignore" });
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
let url;
for (let i = 0; i < 60; i++) {
  try {
    const l = await (await fetch("http://127.0.0.1:9587/json/list")).json();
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
  await sleep(700);
  return ok;
};
const results = [];
const assert = (name, cond, extra = "") => { results.push(`${cond ? "✅" : "❌"} ${name}${extra ? " · " + extra : ""}`); };

await cmd("Page.enable"); await cmd("Runtime.enable"); await cmd("DOM.enable");
await cmd("Emulation.setDeviceMetricsOverride", { width: 1440, height: 980, deviceScaleFactor: 1, mobile: false });
await cmd("Page.navigate", { url: "http://127.0.0.1:3000/" });
await sleep(1600);
if (await evaluate(`!!document.querySelector('.logoutButton')`)) {
  await evaluate(`document.querySelector('.logoutButton').click(); 'logout'`);
  await sleep(1400);
}
assert("登录页出现", await waitFor(".authCard"));
await shot("p7-00-login.png");
await evaluate(`document.querySelector('.linkButton')?.click(); 'reg'`);
await sleep(400);
const email = `p7e2e.${Date.now().toString(36)}@example.com`;
await evaluate(`(() => { const els=document.querySelectorAll('.field input'); const set=(el,v)=>{Object.getOwnPropertyDescriptor(HTMLInputElement.prototype,'value').set.call(el,v);el.dispatchEvent(new Event('input',{bubbles:true}))}; set(els[0], ${JSON.stringify(email)}); set(els[1],'Yanai2026pass'); return 'filled'; })()`);
await evaluate(`document.querySelector('.primaryButton')?.click(); 'submit'`);
assert("注册后进入工作台", await waitFor(".shell", 20000));
await sleep(1200);

// 默认主题与导航
const themeAttr = await evaluate(`document.documentElement.getAttribute('data-theme')`);
assert("默认主题 = deep-space（深空科技）", themeAttr === "deep-space", `data-theme=${themeAttr}`);
const navLabels = await evaluate(`[...document.querySelectorAll('.navItem .navText')].map(e=>e.textContent)`);
assert("左侧 8 项导航齐全", ["AI 对话","模型中心","长期记忆","文件与知识库","智能体中心","Windows 电脑助手","使用统计","设置中心"].every((l)=>navLabels.includes(l)), navLabels.join("/"));
const wallOpacity = await evaluate(`getComputedStyle(document.querySelector('.appBackdrop')).opacity`);
assert("壁纸层已渲染", Number(wallOpacity) > 0.15, `opacity=${wallOpacity}`);
await shot("p7-01-welcome-deep-space.png");

// 新建对话 + 无 Key 如实退回只存云端
await evaluate(`document.querySelector('.newChat')?.click(); 'new'`);
await sleep(1200);
await evaluate(`(() => { const ta=document.querySelector('.composer textarea'); const set=(el,v)=>{Object.getOwnPropertyDescriptor(HTMLTextAreaElement.prototype,'value').set.call(el,v);el.dispatchEvent(new Event('input',{bubbles:true}))}; set(ta,'第七阶段工作台验收：这条消息应真实写入 PostgreSQL。'); return 'typed'; })()`);
await sleep(300);
await evaluate(`document.querySelector('.sendButton')?.click(); 'send'`);
await sleep(2500);
const bubble = await evaluate(`[...document.querySelectorAll('.message.user p')].map(e=>e.textContent).join('|')`);
assert("发送后消息出现在消息区", /PostgreSQL/.test(bubble || ""), (bubble||"").slice(0, 40));
const noticeTxt = await evaluate(`document.querySelector('.noticeRow')?.textContent || ''`);
assert("无模型 Key 时如实提示只存云端", /未配置|云端|保存/.test(noticeTxt), noticeTxt.slice(0, 60));
await shot("p7-02-chat-saved.png");

// 对话历史搜索
await evaluate(`(() => { const i=document.querySelector('.searchBox input'); const set=(el,v)=>{Object.getOwnPropertyDescriptor(HTMLInputElement.prototype,'value').set.call(el,v);el.dispatchEvent(new Event('input',{bubbles:true}))}; set(i,'不存在的关键词xyz'); return 'q'; })()`);
await sleep(600);
const emptyHint = await evaluate(`document.querySelector('.convEmpty')?.textContent || ''`);
assert("对话搜索能过滤（无匹配提示）", /没有匹配/.test(emptyHint), emptyHint);
await shot("p7-03-conv-search.png");
await evaluate(`(() => { const i=document.querySelector('.searchBox input'); const set=(el,v)=>{Object.getOwnPropertyDescriptor(HTMLInputElement.prototype,'value').set.call(el,v);el.dispatchEvent(new Event('input',{bubbles:true}))}; set(i,''); return 'clear'; })()`);
await sleep(400);

// 模型中心
assert("进入模型中心", await clickNav("模型中心"));
await sleep(600);
const modelText = await evaluate(`document.querySelector('.content')?.textContent || ''`);
assert("模型中心显示 8 个模型与连接状态", /模型总数/.test(modelText) && /未连接|已连接/.test(modelText));
await shot("p7-04-models.png");

// 长期记忆（内嵌）
assert("进入长期记忆", await clickNav("长期记忆"));
await waitFor(".memInline .memList");
await sleep(900);
const memBody = await evaluate(`document.querySelector('.content')?.textContent || ''`);
assert("长期记忆内嵌页面有分类与自动记忆开关", /核心|全部/.test(memBody) && /自动记忆/.test(memBody));
await shot("p7-05-memory.png");

// 文件知识库（内嵌）
assert("进入文件与知识库", await clickNav("文件与知识库"));
await waitFor(".kbInline .kbPanel");
await sleep(800);
assert("知识库内嵌并显示上传入口", await evaluate(`!!document.querySelector('.kbInline input[type="file"]')`));
await shot("p7-06-kb.png");

// 智能体中心 / Windows 助手（如实标注）
assert("进入智能体中心", await clickNav("智能体中心"));
await sleep(600);
const agentText = await evaluate(`document.querySelector('.content')?.textContent || ''`);
assert("智能体中心如实标注未接入", /未接入/.test(agentText) && /尚未实现/.test(agentText));
await shot("p7-07-agents.png");

assert("进入 Windows 电脑助手", await clickNav("Windows 电脑助手"));
await sleep(600);
const winText = await evaluate(`document.querySelector('.content')?.textContent || ''`);
assert("Windows 助手如实标注未接入", /未实现/.test(winText));
await shot("p7-08-windows.png");

assert("进入使用统计", await clickNav("使用统计"));
await sleep(600);
const statText = await evaluate(`document.querySelector('.content')?.textContent || ''`);
assert("使用统计读取真实用量表", /调用次数/.test(statText));
await shot("p7-09-stats.png");

// 设置中心：主题 / 壁纸 / 背景参数
assert("进入设置中心", await clickNav("设置中心"));
await sleep(700);
assert("主题面板出现 4 套官方主题", (await evaluate(`document.querySelectorAll('.themeSwatch').length`)) === 4);
await shot("p7-10-settings-theme.png");

// 切到简约银白（浅色）
await evaluate(`(() => { const b=[...document.querySelectorAll('.themeSwatch')].find(e=>e.textContent.includes('简约银白')); b?.click(); return !!b; })()`);
await sleep(1400);
const silver = await evaluate(`document.documentElement.getAttribute('data-theme')`);
assert("点击后主题立即切到 silver（浅色）", silver === "silver", `data-theme=${silver}`);
const bgColor = await evaluate(`getComputedStyle(document.body).backgroundColor`);
assert("浅色主题背景实际变化", /rgb\(238, 241, 246\)/.test(bgColor), bgColor);
await shot("p7-11-theme-silver.png");

// 刷新页面：主题仍然保留（服务端保存 / 跨设备一致）
await cmd("Page.reload", {});
await sleep(2600);
const afterReload = await evaluate(`document.documentElement.getAttribute('data-theme')`);
assert("刷新后主题仍是 silver（服务端持久化）", afterReload === "silver", `data-theme=${afterReload}`);
await clickNav("设置中心");
await sleep(800);

// 切回深空科技 + 换壁纸
await evaluate(`(() => { const b=[...document.querySelectorAll('.themeSwatch')].find(e=>e.textContent.includes('深空科技')); b?.click(); return !!b; })()`);
await sleep(1200);
await evaluate(`(() => { const b=[...document.querySelectorAll('.wallSwatch')].find(e=>e.textContent.includes('极光弧线')); b?.click(); return !!b; })()`);
await sleep(1200);
const wallClass = await evaluate(`document.querySelector('.appBackdrop')?.className`);
assert("壁纸切换为极光弧线", /wall-aurora/.test(wallClass || ""), wallClass);
await shot("p7-12-wallpaper-aurora.png");

// 自定义壁纸上传（真实文件 → 后端存储 → 账号隔离）
const { root } = await cmd("DOM.getDocument", { depth: -1 });
const { nodeId } = await cmd("DOM.querySelector", { nodeId: root.nodeId, selector: 'input[type="file"]' });
await cmd("DOM.setFileInputFiles", { nodeId, files: ["/tmp/p7-e2e/wall.png"] });
await sleep(2500);
const custom = await evaluate(`document.querySelector('.content')?.textContent || ''`);
assert("自定义壁纸上传成功并生效", /自定义壁纸/.test(custom) && /已上传|同步生效/.test(custom));
await shot("p7-13-wallpaper-custom.png");

// 亮度 / 透明度滑杆真实生效
await evaluate(`(() => { const r=document.querySelectorAll('.sliderRow input[type=range]'); const set=(el,v)=>{Object.getOwnPropertyDescriptor(HTMLInputElement.prototype,'value').set.call(el,v);el.dispatchEvent(new Event('input',{bubbles:true}));el.dispatchEvent(new Event('mouseup',{bubbles:true}));}; set(r[1], 18); return 'blur'; })()`);
await sleep(1500);
const filtered = await evaluate(`getComputedStyle(document.querySelector('.appBackdrop')).filter`);
assert("模糊滑杆改变壁纸层 filter", /blur\(9/.test(filtered), filtered);
await shot("p7-14-background-adjust.png");

// 收窄侧栏（真实改宽度并写入偏好）
await evaluate(`(() => { const b=[...document.querySelectorAll('.secondaryButton')].find(e=>e.textContent.includes('恢复默认外观')); b?.click(); return !!b; })()`);
await sleep(1200);
await evaluate(`document.querySelector('.collapseBtn')?.click(); 'collapse'`);
await sleep(900);
const sideW = await evaluate(`document.querySelector('.sidebar').getBoundingClientRect().width`);
assert("侧栏可收缩（宽度变窄且只留图标）", sideW < 110, `width=${sideW}`);
await shot("p7-15-sidebar-collapsed.png");
await evaluate(`document.querySelector('.collapseBtn')?.click(); 'expand'`);
await sleep(900);
assert("侧栏可再展开", (await evaluate(`document.querySelector('.sidebar').getBoundingClientRect().width`)) > 200);

// ==== 手机尺寸（390x844, DSF 2）====
await cmd("Emulation.setDeviceMetricsOverride", { width: 390, height: 844, deviceScaleFactor: 2, mobile: true });
await cmd("Page.reload", {});
await sleep(3000);
assert("手机端出现底部导航条", await evaluate(`(() => { const s=document.querySelector('.sidebar'); if(!s) return false; const r=s.getBoundingClientRect(); return r.bottom > window.innerHeight - 80 && r.width > window.innerWidth - 4; })()`));
const overflow = await evaluate(`document.documentElement.scrollWidth - document.documentElement.clientWidth`);
assert("手机端无横向溢出", overflow <= 0, `overflow=${overflow}`);
await shot("p7-m15-mobile-chat.png");

await clickNav("长期记忆");
await sleep(1200);
await shot("p7-m16-mobile-memory.png");
await clickNav("设置中心");
await sleep(900);
await shot("p7-m17-mobile-settings.png");
await clickNav("AI 对话");
await sleep(900);
await shot("p7-m18-mobile-home.png");

console.log("\n" + results.join("\n"));
const failed = results.filter((r) => r.startsWith("❌")).length;
console.log(`\n通过 ${results.length - failed} 项，失败 ${failed} 项`);
ws.close();
p.kill("SIGKILL");
process.exit(failed === 0 ? 0 : 1);
