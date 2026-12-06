/* 用真实视频（8 分钟、56MB）验证浏览器端规模表现：取帧数量、耗时、视觉速度。 */
const fs = require("fs");
const http = require("http");
const path = require("path");
const os = require("os");
const { spawn } = require("child_process");

const EDGE = "C:\\Program Files (x86)\\Microsoft\\Edge\\Application\\msedge.exe";
const HTML = path.join(__dirname, "..", "web", "vg2doc.html");
const VIDEO = process.argv[2] || path.join(__dirname, "..", "out", "erdtree-shield", "work", "video.mp4");
const PORT = 18778;
const CDP_PORT = 19223;
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

function serve() {
  return new Promise((resolve) => {
    const s = http.createServer((req, res) => {
      const h = { "Access-Control-Allow-Origin": "*", "Access-Control-Allow-Headers": "*", "Access-Control-Allow-Methods": "GET,POST,OPTIONS" };
      if (req.method === "OPTIONS") { res.writeHead(204, h); res.end(); return; }
      if (req.url.startsWith("/v.mp4")) {
        const st = fs.statSync(VIDEO);
        res.writeHead(200, { ...h, "Content-Type": "video/mp4", "Content-Length": st.size });
        fs.createReadStream(VIDEO).pipe(res);
        return;
      }
      res.writeHead(200, h); res.end("ok");
    });
    s.listen(PORT, "127.0.0.1", () => resolve(s));
  });
}

class CDP {
  constructor(ws) { this.ws = ws; this.id = 0; this.p = new Map(); }
  static async connect(u) {
    const ws = new WebSocket(u);
    await new Promise((r, j) => { ws.onopen = r; ws.onerror = j; });
    const c = new CDP(ws);
    ws.onmessage = (e) => {
      const m = JSON.parse(e.data);
      if (m.id && c.p.has(m.id)) {
        const { resolve, reject } = c.p.get(m.id); c.p.delete(m.id);
        m.error ? reject(new Error(JSON.stringify(m.error))) : resolve(m.result);
      }
    };
    return c;
  }
  send(method, params = {}) {
    const id = ++this.id;
    return new Promise((res, rej) => {
      this.p.set(id, { resolve: res, reject: rej });
      this.ws.send(JSON.stringify({ id, method, params }));
      setTimeout(() => { if (this.p.has(id)) { this.p.delete(id); rej(new Error("timeout " + method)); } }, 600000);
    });
  }
  async eval(expr) {
    const r = await this.send("Runtime.evaluate", { expression: expr, awaitPromise: true, returnByValue: true, timeout: 600000 });
    if (r.exceptionDetails) throw new Error((r.exceptionDetails.exception || {}).description || r.exceptionDetails.text);
    return r.result.value;
  }
}

(async () => {
  if (!fs.existsSync(VIDEO)) { console.error("找不到视频：" + VIDEO); process.exit(1); }
  console.log("视频：" + VIDEO + "  " + (fs.statSync(VIDEO).size / 1048576).toFixed(1) + "MB");
  const server = await serve();
  const proc = spawn(EDGE, [
    "--headless=new", "--disable-gpu", "--no-sandbox", "--mute-audio",
    `--remote-debugging-port=${CDP_PORT}`, `--user-data-dir=${path.join(os.tmpdir(), "vg2doc-real")}`,
    "file:///" + HTML.replace(/\\/g, "/"),
  ], { stdio: "ignore" });

  let url = null;
  for (let i = 0; i < 60 && !url; i++) {
    await sleep(500);
    try {
      const list = await (await fetch(`http://127.0.0.1:${CDP_PORT}/json`)).json();
      const p = list.find((t) => t.type === "page" && t.webSocketDebuggerUrl);
      if (p) url = p.webSocketDebuggerUrl;
    } catch (e) {}
  }
  if (!url) { console.error("CDP 连不上"); proc.kill(); server.close(); process.exit(1); }
  const cdp = await CDP.connect(url);
  await cdp.send("Runtime.enable");
  await sleep(1200);

  const load = await cdp.eval(`(async () => {
    const r = await fetch('http://127.0.0.1:${PORT}/v.mp4');
    const blob = await r.blob();
    state.file = new File([blob], 'erdtree.mp4', { type: 'video/mp4' });
    await attachVideo(URL.createObjectURL(blob), '艾尔登法环：指纹石盾的获取详解');
    return { dur: state.duration, w: state.vw, h: state.vh, mb: Math.round(blob.size / 1048576) };
  })()`);
  console.log(`载入：${load.mb}MB / ${load.dur.toFixed(0)}s / ${load.w}x${load.h}`);

  console.log("\n取帧中（场景扫描 + 抽取，可能要 1-3 分钟）…");
  const t0 = Date.now();
  const fr = await cdp.eval(`(async () => {
    document.getElementById('maxFrames').value = '60';
    document.getElementById('frameWidth').value = '960';
    const t = performance.now();
    state.frames = await buildFrames();
    return { n: state.frames.length, ms: Math.round(performance.now() - t),
             bytes: state.frames.reduce((a, f) => a + f.dataUrl.length, 0),
             times: state.frames.slice(0, 8).map(f => Math.round(f.t)) };
  })()`);
  console.log(`  帧数 ${fr.n}，用时 ${(fr.ms / 1000).toFixed(0)}s，内嵌图片共 ${(fr.bytes / 1048576).toFixed(1)}MB`);
  console.log(`  前几帧时间：${fr.times.join(", ")}s`);

  console.log("\n视觉标注前 8 帧…");
  const v0 = Date.now();
  const vis = await cdp.eval(`(async () => {
    document.getElementById('visUrl').value = 'http://127.0.0.1:8080/v1/chat/completions';
    document.getElementById('visModel').value = 'Qwen3-VL-2B-Instruct';
    const sub = state.frames.slice(0, 8);
    const t = performance.now();
    await describeFrames(sub);
    return { ms: Math.round(performance.now() - t),
             descs: sub.map(f => (f.desc || '').slice(0, 40)) };
  })()`);
  console.log(`  8 帧用时 ${(vis.ms / 1000).toFixed(1)}s（${(vis.ms / 8).toFixed(2)}s/帧）`);
  vis.descs.forEach((d, i) => console.log(`   [${i}] ${d}`));

  console.log("\n结论：");
  console.log(`  8 分钟视频在浏览器里取 ${fr.n} 帧，耗时 ${(fr.ms / 1000).toFixed(0)}s；`);
  console.log(`  视觉标注按 ${(vis.ms / 8000).toFixed(2)}s/帧算，60 帧约 ${((vis.ms / 8000) * 60).toFixed(0)}s。`);

  try { cdp.ws.close(); } catch (e) {}
  proc.kill();
  server.close();
  process.exit(0);
})().catch((e) => { console.error("异常：", e); process.exit(1); });
