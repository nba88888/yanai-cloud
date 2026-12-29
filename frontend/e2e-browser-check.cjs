// 真实浏览器验收：mode=stream（流式打字）| mode=quota（限流提示）
const puppeteer = require("puppeteer-core");
const BASE = "http://127.0.0.1:3000";
const EMAIL = "browser-check2@example.com";
const PASSWORD = "BrowserCheck!2026";
const OUT = "/home/user/Doubao/chats/61144244913922/yan-ai-cloud-p8a/evidence/shots";
const mode = process.argv[2] || "stream";
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

async function login(page) {
  return page.evaluate(async (email, password) => {
    const r = await fetch("/backend/api/v1/auth/register", {
      method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ email, password, display_name: "浏览器验收2" }), credentials: "include",
    });
    if (r.status === 201 || r.status === 200) return r.status;
    const l = await fetch("/backend/api/v1/auth/login", {
      method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ email, password }), credentials: "include",
    });
    return l.status;
  }, EMAIL, PASSWORD);
}

async function pickModel(page, kw) {
  await page.evaluate(() => document.querySelector(".modelSelect").click());
  await sleep(700);
  return page.evaluate((k) => {
    const el = [...document.querySelectorAll(".modelItem")].find((e) => (e.innerText || "").includes(k));
    if (!el) return null;
    el.click();
    return el.innerText.split("\n")[0];
  }, kw);
}

async function typeAndSend(page, text) {
  const ta = await page.$("textarea");
  await ta.click();
  await page.evaluate(() => {
    const t = document.querySelector("textarea");
    t.value = "";
    t.dispatchEvent(new Event("input", { bubbles: true }));
  });
  await ta.type(text, { delay: 5 });
  await page.evaluate(() => {
    const b = [...document.querySelectorAll("button")].find((x) => x.getAttribute("aria-label") === "发送");
    if (b) b.click();
  });
}

async function main() {
  const browser = await puppeteer.launch({
    executablePath: "/usr/local/bin/chromium",
    headless: "new",
    args: ["--no-sandbox", "--disable-dev-shm-usage"],
    defaultViewport: { width: 1280, height: 900 },
  });
  const page = await browser.newPage();
  await page.goto(BASE, { waitUntil: "networkidle2", timeout: 60000 });
  await sleep(800);
  console.log("login:", await login(page));
  await page.goto(BASE, { waitUntil: "networkidle2", timeout: 60000 });
  await sleep(1500);

  if (mode === "observe") {
    console.log("picked:", await pickModel(page, "Nemotron"));
    await page.evaluate(() => {
      window.__samples = [];
      const box = document.body;
      const read = () => {
        const el = document.querySelector(".message.assistant.streaming p");
        window.__samples.push({ t: Math.round(performance.now()), len: el ? el.textContent.length : -1 });
      };
      new MutationObserver(read).observe(box, { childList: true, subtree: true, characterData: true });
      read();
    });
    await typeAndSend(page, "用两句话说明你是谁，第二句讲你能做什么。");
    const t0 = Date.now();
    while (Date.now() - t0 < 240000) {
      await sleep(500);
      const st = await page.evaluate(() => {
        const el = document.querySelector(".message.assistant.streaming p");
        return { streaming: !!el, done: !![...document.querySelectorAll(".message.assistant p")].length };
      });
      if (st.done && !st.streaming) break;
    }
    const data = await page.evaluate(() => window.__samples);
    const lens = data.map((d) => d.len).filter((v) => v >= 0);
    const uniq = [...new Set(lens)];
    console.log(JSON.stringify({ mutations: data.length, distinctLens: uniq.length, first10: uniq.slice(0, 10), last5: uniq.slice(-5) }, null, 2));
    await page.screenshot({ path: `${OUT}/browser-observe-done.png` });
    const finalText = await page.evaluate(() => {
      const els = [...document.querySelectorAll(".message.assistant p")];
      return els.length ? els[els.length - 1].textContent : "";
    });
    console.log("answer:", finalText.slice(0, 160));
    await browser.close();
    return;
  }

  if (mode === "stream") {
    console.log("picked:", await pickModel(page, "Nemotron"));
    await typeAndSend(page, "用三句话介绍你自己，每句换行。");
    const t0 = Date.now();
    const lens = [];
    let midShot = false;
    while (Date.now() - t0 < 300000) {
      await sleep(300);
      const st = await page.evaluate(() => {
        const el = document.querySelector(".message.assistant.streaming p");
        const sending = !![...document.querySelectorAll("button")].find((b) => b.getAttribute("aria-label") === "发送" && b.disabled);
        return { len: el ? el.textContent.length : 0, streaming: !!el, sending };
      });
      if (st.streaming) {
        lens.push(st.len);
        if (!midShot && st.len > 10) {
          await page.screenshot({ path: `${OUT}/browser-stream-typing.png` });
          midShot = true;
        }
      }
      if (!st.sending && !st.streaming && lens.length > 0) break;
      if (!st.sending && lens.length === 0 && Date.now() - t0 > 10000) break;
    }
    const finalText = await page.evaluate(() => {
      const els = [...document.querySelectorAll(".message.assistant p")];
      return els.length ? els[els.length - 1].textContent : "";
    });
    await page.screenshot({ path: `${OUT}/browser-stream-done.png` });
    const increases = lens.filter((v, i) => i > 0 && v > lens[i - 1]).length;
    console.log(JSON.stringify({ samples: lens.length, increases, first: lens.slice(0, 12), last: lens.slice(-5), finalChars: finalText.length }, null, 2));
    console.log("answer:", finalText.slice(0, 200));
  } else {
    console.log("picked:", await pickModel(page, "GLM"));
    await typeAndSend(page, "验证限流提示。");
    const t0 = Date.now();
    let text = "";
    while (Date.now() - t0 < 210000) {
      await sleep(500);
      text = await page.evaluate(() => document.body.innerText);
      const stalled = await page.evaluate(() => ![...document.querySelectorAll("button")].find((b) => b.getAttribute("aria-label") === "发送" && b.disabled));
      if (stalled && Date.now() - t0 > 5000 && text.includes("验证限流提示")) break;
    }
    await page.screenshot({ path: `${OUT}/browser-quota-notice.png` });
    const hit = ["免费额度", "收费模型", "限流", "429", "切换", "已切换到"].filter((k) => text.includes(k));
    console.log(JSON.stringify({ hit }, null, 2));
    const idx = Math.max(0, text.length - 700);
    console.log("上下文:", text.slice(idx, idx + 320).replace(/\n+/g, " | "));
  }
  await browser.close();
}

main().catch((e) => { console.error("FATAL", e); process.exit(1); });
