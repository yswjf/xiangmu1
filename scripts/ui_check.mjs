// 用 CDP 真实驱动 Edge headless，实测三个新面板：评测门禁区 / 阈值编辑 / 导入报告。
import { spawn } from "node:child_process";
import { mkdtempSync, writeFileSync, mkdirSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";

const EDGE = "C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe";
const PORT = 9223;
const BASE = process.env.BASE_URL || "http://127.0.0.1:8000/";
const ROOT = process.cwd();
const OUT = join(ROOT, "docs", "screenshots");
mkdirSync(OUT, { recursive: true });

const profile = mkdtempSync(join(tmpdir(), "edge-prof-"));
const edge = spawn(EDGE, [
  "--headless=new",
  `--remote-debugging-port=${PORT}`,
  `--user-data-dir=${profile}`,
  "--no-first-run",
  "--no-default-browser-check",
  "--disable-gpu",
  "--window-size=1600,1000",
  "about:blank",
], { stdio: "ignore" });

const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
const problems = [];
const notes = [];

async function findPage() {
  for (let i = 0; i < 60; i++) {
    try {
      const res = await fetch(`http://127.0.0.1:${PORT}/json/list`);
      const list = await res.json();
      const page = list.find((t) => t.type === "page");
      if (page) return page;
    } catch {}
    await sleep(250);
  }
  throw new Error("Edge 调试端口没起来");
}

const page = await findPage();
const ws = new WebSocket(page.webSocketDebuggerUrl);
await new Promise((r) => ws.addEventListener("open", r, { once: true }));

let seq = 0;
const pending = new Map();
ws.addEventListener("message", (ev) => {
  const msg = JSON.parse(ev.data);
  if (msg.id && pending.has(msg.id)) {
    pending.get(msg.id)(msg);
    pending.delete(msg.id);
    return;
  }
  if (msg.method === "Runtime.exceptionThrown") {
    problems.push("未捕获异常: " + (msg.params?.exceptionDetails?.exception?.description || "").split("\n")[0]);
  }
  if (msg.method === "Runtime.consoleAPICalled" && msg.params?.type === "error") {
    problems.push("console.error: " + (msg.params.args || []).map((a) => a.value || a.description || "").join(" ").slice(0, 200));
  }
  if (msg.method === "Log.entryAdded" && msg.params?.entry?.level === "error") {
    problems.push("日志错误: " + String(msg.params.entry.text || "").slice(0, 120) + " @ " + String(msg.params.entry.url || "").slice(-60));
  }
});
function send(method, params = {}) {
  const id = ++seq;
  return new Promise((resolve) => {
    pending.set(id, resolve);
    ws.send(JSON.stringify({ id, method, params }));
  });
}
async function evaluate(expression) {
  const r = await send("Runtime.evaluate", { expression, awaitPromise: true, returnByValue: true });
  if (r.result?.exceptionDetails) {
    problems.push("执行异常: " + JSON.stringify(r.result.exceptionDetails).slice(0, 200));
    return null;
  }
  return r.result?.result?.value;
}
async function shot(name) {
  const r = await send("Page.captureScreenshot", { format: "png" });
  if (r.result?.data) {
    writeFileSync(join(OUT, name), Buffer.from(r.result.data, "base64"));
    notes.push(`截图: ${name}`);
  }
}

await send("Runtime.enable");
await send("Log.enable");
await send("Page.enable");
await send("DOM.enable");

// ---------- 登录 ----------
await send("Page.navigate", { url: BASE });
await sleep(1500);
await evaluate(`(async () => {
  const wait = (ms) => new Promise(r => setTimeout(r, ms));
  for (let i = 0; i < 40; i++) {
    const u = document.querySelector('#login-username');
    const p = document.querySelector('#login-password');
    if (u && p) {
      u.value = 'admin'; p.value = 'admin12345';
      document.querySelector('#login-submit').click();
      await wait(1500);
      return true;
    }
    await wait(200);
  }
  return false;
})()`);
const logged = await evaluate(`!!document.querySelector('#app-view') && !document.querySelector('#app-view').classList.contains('hidden')`);
notes.push(`登录: ${logged ? "成功" : "失败"}`);
if (!logged) problems.push("登录失败");

// ---------- 1. 评测看板：门禁区 + 两链对照 ----------
await evaluate(`location.hash = '#/eval'`);
await sleep(1200);
await evaluate(`(() => {
  const btn = [...document.querySelectorAll('button')].find(b => b.textContent.includes('运行评测'));
  if (btn) btn.click();
  return !!btn;
})()`);
await sleep(8000);
// 直接打开历史运行详情（评测需真实模型，跑不完也必须验证面板渲染）
await evaluate(`(async () => {
  const wait = (ms) => new Promise(r => setTimeout(r, ms));
  for (let i = 0; i < 20; i++) {
    const btn = [...document.querySelectorAll('button')].find(b => b.textContent.trim() === '查看');
    if (btn) { btn.click(); await wait(1500); return true; }
    await wait(500);
  }
  return false;
})()`);
await sleep(2000);
const evalInfo = await evaluate(`(() => {
  const text = document.body.innerText;
  return {
    hasGates: text.includes('回归门禁'),
    hasCompare: text.includes('新旧链路对照'),
    hasByType: text.includes('按问法分组'),
    hasKpi: text.includes('要点召回率') && text.includes('子问题覆盖率'),
    gateRows: document.querySelectorAll('.spc-row').length,
  };
})()`);
notes.push(`评测看板: ${JSON.stringify(evalInfo)}`);
if (!evalInfo?.hasGates) problems.push("评测看板未渲染回归门禁区");
if (!evalInfo?.hasCompare) problems.push("评测看板未渲染新旧链路对照表");
if (!evalInfo?.hasKpi) problems.push("评测看板缺少要点召回率/子问题覆盖率指标卡");
await shot("eval-gates.png");

// ---------- 2. 预警中心：阈值编辑 ----------
await evaluate(`location.hash = '#/alerts'`);
await sleep(1500);
await evaluate(`(() => {
  const btn = [...document.querySelectorAll('button')].find(b => b.textContent.includes('规则说明'));
  if (btn) btn.click();
  return !!btn;
})()`);
await sleep(1200);
const ruleInfo = await evaluate(`(() => {
  const inputs = document.querySelectorAll('.modal input[type=number]');
  const saveBtns = [...document.querySelectorAll('.modal button')].filter(b => b.textContent.includes('保存阈值'));
  return { inputs: inputs.length, saveBtns: saveBtns.length };
})()`);
notes.push(`阈值弹窗: ${JSON.stringify(ruleInfo)}`);
if (!ruleInfo?.inputs) problems.push("阈值弹窗没有渲染出可编辑输入框");
await shot("alert-thresholds.png");

// 保存一个阈值并验证生效
const saved = await evaluate(`(async () => {
  const wait = (ms) => new Promise(r => setTimeout(r, ms));
  const input = document.querySelector('.modal input[type=number]');
  if (!input) return 'no-input';
  input.value = '1.25';
  const btn = [...document.querySelectorAll('.modal button')].find(b => b.textContent.includes('保存阈值'));
  if (!btn) return 'no-button';
  btn.click();
  await wait(2000);
  return 'ok';
})()`);
notes.push(`阈值保存: ${saved}`);
await sleep(1500);
const overridden = await evaluate(`document.body.innerText.includes('已覆盖')`);
notes.push(`阈值覆盖标记: ${overridden ? "已显示" : "未显示"}`);
await shot("alert-threshold-saved.png");

// ---------- 3. 检验数据：导入 CSV 与报告弹窗 ----------
await evaluate(`(() => { document.querySelector('.modal-close')?.click(); location.hash = '#/inspection'; return true; })()`);
await sleep(1500);
const filePath = join(ROOT, "data", "samples", "import_dirty_sample.csv");
// 先打开导入弹窗，文件输入框是弹窗里动态创建的
const opened = await evaluate(`(() => {
  const btn = [...document.querySelectorAll('button')].find(b => b.textContent.includes('导入真实数据 CSV'));
  if (btn) btn.click();
  return !!btn;
})()`);
notes.push(`导入弹窗打开: ${opened}`);
await sleep(1200);
const doc = await send("DOM.getDocument");
const node = await send("DOM.querySelector", { nodeId: doc.result.root.nodeId, selector: ".modal input[type=file]" });
if (!node.result?.nodeId) {
  problems.push("检验数据页没有找到文件选择框");
} else {
  await send("DOM.setFileInputFiles", { files: [filePath], nodeId: node.result.nodeId });
  await sleep(500);
  const clicked = await evaluate(`(async () => {
    const wait = (ms) => new Promise(r => setTimeout(r, ms));
    const btn = [...document.querySelectorAll('.modal button')].find(b => b.textContent.includes('选择文件并导入'));
    if (!btn) return false;
    btn.click();
    await wait(3000);
    return true;
  })()`);
  notes.push(`导入点击: ${clicked}`);
  await sleep(2500);
}
const importInfo = await evaluate(`(() => {
  const text = document.body.innerText;
  return {
    hasReport: text.includes('导入报告'),
    hasKpi: text.includes('导入批次') && text.includes('导入检验项') && text.includes('跳过行') && text.includes('问题条数'),
    hasIssues: text.includes('错误（') || text.includes('提示（'),
  };
})()`);
notes.push(`导入报告: ${JSON.stringify(importInfo)}`);
if (!importInfo?.hasReport) problems.push("导入后没有出现导入报告弹窗");
if (!importInfo?.hasKpi) problems.push("导入报告缺少四个 KPI");
await shot("inspection-import-report.png");

// ---------- 汇总 ----------
console.log("\n=== 实测记录 ===");
notes.forEach((n) => console.log(" - " + n));
console.log(problems.length ? "\n=== 发现问题 ===" : "\n=== 未发现运行时问题 ===");
problems.forEach((p) => console.log(" ! " + p));

edge.kill();
process.exit(problems.length ? 1 : 0);
