/* 诊断：为什么真实视频在浏览器里 videoWidth=0、取不到帧。 */
const fs = require("fs");
const http = require("http");
const path = require("path");
const os = require("os");
const { spawn } = require("child_process");

const EDGE = "C:\\Program Files (x86)\\Microsoft\\Edge\\Application\\msedge.exe";
const HTML = path.join(__dirname, "..", "web", "vg2doc.html");
const VIDEO = process.argv[2] || path.join(__dirname, "..", "out", "erdtree-shield", "work", "video.mp4");
const PORT = 18779, CDP_PORT = 19224;
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

function serve() {
  return new Promise((res) => {
    const s = http.createServer((req, r) => {
      const h = { "Access-Control-Allow-Origin": "*" };
      if (req.url.startsWith("/v.mp4")) {
        const st = fs.statSync(VIDEO);
        const range = req.headers.range;
        if (range) {
          const m = /bytes=(\d+)-(\d*)/.exec(range);
          const start = parseInt(m[1], 10);
          const end = m[2] ? parseInt(m[2], 10) : st.size - 1;
          r.writeHead(206, { ...h, "Content-Type": "video/mp4", "Accept-Ranges": "bytes",
            "Content-Range": `bytes ${start}-${end}/${st.size}`, "Content-Length": end - start + 1 });
          fs.createReadStream(VIDEO, { start, end }).pipe(r);
        } else {
          r.writeHead(200, { ...h, "Content-Type": "video/mp4", "Accept-Ranges": "bytes", "Content-Length": st.size });
          fs.createReadStream(VIDEO).pipe(r);
        }
        return;
      }
      r.writeHead(200, h); r.end("ok");
    });
    s.listen(PORT, "127.0.0.1", () => res(s));
  });
}

class CDP {
  constructor(ws) { this.ws = ws; this.id = 0; this.p = new Map(); }
  static async connect(u) {
    const ws = new WebSocket(u);
    await new Promise((r, j) => { ws.onopen = r; ws.onerror = j; });
    const c = new CDP(ws);
    ws.onmessage = (e) => { const m = JSON.parse(e.data); if (m.id && c.p.has(m.id)) { const { resolve, reject } = c.p.get(m.id); c.p.delete(m.id); m.error ? reject(new Error(JSON.stringify(m.error))) : resolve(m.result); } };
    return c;
  }
  send(m, p = {}) { const id = ++this.id; return new Promise((res, rej) => { this.p.set(id, { resolve: res, reject: rej }); this.ws.send(JSON.stringify({ id, method: m, params: p })); setTimeout(() => { if (this.p.has(id)) { this.p.delete(id); rej(new Error("timeout " + m)); } }, 120000); }); }
  async eval(e) { const r = await this.send("Runtime.evaluate", { expression: e, awaitPromise: true, returnByValue: true, timeout: 120000 }); if (r.exceptionDetails) throw new Error((r.exceptionDetails.exception || {}).description || r.exceptionDetails.text); return r.result.value; }
}

(async () => {
  const server = await serve();
  const proc = spawn(EDGE, ["--headless=new", "--disable-gpu", "--no-sandbox", "--mute-audio",
    `--remote-debugging-port=${CDP_PORT}`, `--user-data-dir=${path.join(os.tmpdir(), "vg2doc-diag")}`,
    "file:///" + HTML.replace(/\\/g, "/")], { stdio: "ignore" });
  let url = null;
  for (let i = 0; i < 60 && !url; i++) { await sleep(500); try { const l = await (await fetch(`http://127.0.0.1:${CDP_PORT}/json`)).json(); const p = l.find(t => t.type === "page" && t.webSocketDebuggerUrl); if (p) url = p.webSocketDebuggerUrl; } catch (e) {} }
  const cdp = await CDP.connect(url);
  await cdp.send("Runtime.enable");
  await sleep(1000);

  console.log("1) 用 HTTP Range 直接作为 video.src（不经过 Blob）");
  const r1 = await cdp.eval(`(async () => {
    const v = ensureVideoEl();
    v.src = 'http://127.0.0.1:${PORT}/v.mp4';
    v.load();
    await new Promise((res, rej) => { v.onloadedmetadata = res; v.onerror = () => rej(new Error('video error: ' + (v.error && v.error.message))); setTimeout(() => rej(new Error('metadata timeout')), 20000); });
    await new Promise(r => setTimeout(r, 1500));
    return { w: v.videoWidth, h: v.videoHeight, dur: v.duration, readyState: v.readyState, seekable: v.seekable.length ? [v.seekable.start(0), v.seekable.end(0)] : null };
  })()`).catch(e => ({ err: e.message }));
  console.log("   ", JSON.stringify(r1));

  console.log("\n2) 尝试 seek 到 100s 并读像素");
  const r2 = await cdp.eval(`(async () => {
    const v = ensureVideoEl();
    const t0 = performance.now();
    await seekTo(v, 100);
    const dt = performance.now() - t0;
    const c = newCanvas(320, 180);
    const ctx = c.getContext('2d');
    ctx.drawImage(v, 0, 0, 320, 180);
    const d = ctx.getImageData(0, 0, 320, 180).data;
    let sum = 0, nonzero = 0;
    for (let i = 0; i < d.length; i += 4) { const g = d[i] + d[i+1] + d[i+2]; sum += g; if (g > 8) nonzero++; }
    return { seekMs: Math.round(dt), currentTime: v.currentTime, w: v.videoWidth, readyState: v.readyState,
             avgBrightness: Math.round(sum / (d.length / 4) / 3), nonBlackPixels: nonzero };
  })()`).catch(e => ({ err: e.message }));
  console.log("   ", JSON.stringify(r2));

  console.log("\n3) 用 Blob 方式（和页面里的流程一致）");
  const r3 = await cdp.eval(`(async () => {
    const r = await fetch('http://127.0.0.1:${PORT}/v.mp4');
    const blob = await r.blob();
    const v = ensureVideoEl();
    v.src = URL.createObjectURL(blob);
    v.load();
    await new Promise((res, rej) => { v.onloadedmetadata = res; v.onerror = () => rej(new Error('err')); setTimeout(() => rej(new Error('timeout')), 20000); });
    await new Promise(r => setTimeout(r, 1500));
    return { w: v.videoWidth, h: v.videoHeight, dur: v.duration, readyState: v.readyState, blobMb: Math.round(blob.size/1048576) };
  })()`).catch(e => ({ err: e.message }));
  console.log("   ", JSON.stringify(r3));

  console.log("\n4) 浏览器支持的编解码");
  const r4 = await cdp.eval(`(async () => {
    const types = ['video/mp4; codecs="avc1.640028"', 'video/mp4; codecs="avc1.42E01E"', 'video/mp4; codecs="hvc1"', 'video/mp4; codecs="av01.0.05M.08"'];
    const out = {};
    for (const t of types) out[t] = MediaSource.isTypeSupported(t) || document.createElement('video').canPlayType(t);
    return out;
  })()`);
  console.log("   ", JSON.stringify(r4));

  try { cdp.ws.close(); } catch (e) {}
  proc.kill(); server.close(); process.exit(0);
})().catch(e => { console.error("异常", e); process.exit(1); });
