/* 驱动浏览器跑 transformers.js 的 whisper，测速与质量。 */
const os = require("os");
const path = require("path");
const { spawn } = require("child_process");

const EDGE = "C:\\Program Files (x86)\\Microsoft\\Edge\\Application\\msedge.exe";
const PORT = Number(process.env.CDP_PORT || 19261);
const BASE = process.env.ASR_BASE || "http://127.0.0.1:18790/";
const MODEL = process.env.ASR_MODEL || "onnx-community/whisper-base";
const DTYPE = process.env.ASR_DTYPE || "q8";
const DEVICE = process.env.ASR_DEVICE || "wasm";
const TIMEOUT = Number(process.env.ASR_TIMEOUT || 900000);
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

(async () => {
  const url = `${BASE}?model=${encodeURIComponent(MODEL)}&dtype=${DTYPE}&device=${DEVICE}`;
  console.log("打开:", url);
  const extra = (process.env.ASR_FLAGS || "").split(",").filter(Boolean);
  const proc = spawn(EDGE, [
    "--headless=new", "--disable-gpu", "--no-sandbox",
    ...extra,
    `--remote-debugging-port=${PORT}`,
    `--user-data-dir=${path.join(os.tmpdir(), "vg2doc-asr-" + PORT)}`,
    url,
  ], { stdio: "ignore" });

  let wsUrl = null;
  for (let i = 0; i < 60 && !wsUrl; i++) {
    await sleep(500);
    try {
      const l = await (await fetch(`http://127.0.0.1:${PORT}/json`)).json();
      const p = l.find((t) => t.type === "page" && t.webSocketDebuggerUrl);
      if (p) wsUrl = p.webSocketDebuggerUrl;
    } catch (e) {}
  }
  if (!wsUrl) { console.error("CDP 连不上"); proc.kill(); process.exit(1); }

  const ws = new WebSocket(wsUrl);
  await new Promise((r) => (ws.onopen = r));
  let id = 0;
  const pend = new Map();
  ws.onmessage = (e) => {
    const m = JSON.parse(e.data);
    if (m.id && pend.has(m.id)) { pend.get(m.id)(m.result); pend.delete(m.id); }
  };
  const ev = (expr) => new Promise((res) => {
    const i = ++id;
    pend.set(i, (r) => res(r && r.result ? r.result.value : null));
    ws.send(JSON.stringify({ id: i, method: "Runtime.evaluate", params: { expression: expr, returnByValue: true, awaitPromise: true } }));
  });

  const t0 = Date.now();
  let last = "";
  while (Date.now() - t0 < TIMEOUT) {
    await sleep(3000);
    const r = await ev("JSON.stringify(window.__result)");
    if (r && r !== "null") {
      const data = JSON.parse(r);
      console.log("\n=== 结果 ===");
      console.log(JSON.stringify(data, null, 2));
      try { ws.close(); } catch (e) {}
      proc.kill();
      process.exit(data.ok ? 0 : 1);
    }
    const log = await ev("document.getElementById('log').textContent");
    if (log && log !== last) {
      const lines = log.split("\n");
      console.log("  · " + lines[lines.length - 2 < 0 ? 0 : lines.length - 2]);
      last = log;
    }
  }
  console.log("超时");
  try { ws.close(); } catch (e) {}
  proc.kill();
  process.exit(1);
})();
