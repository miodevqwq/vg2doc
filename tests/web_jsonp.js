/* 验证「零服务」路线：纯浏览器用 JSONP 拿 B 站直链 + CDN 跨域拉流 + 解码。
   如果这个通过，网页版就不需要任何本地服务了。 */
const fs = require("fs");
const path = require("path");
const os = require("os");
const { spawn } = require("child_process");

const EDGE = "C:\\Program Files (x86)\\Microsoft\\Edge\\Application\\msedge.exe";
const HTML = path.join(__dirname, "..", "web", "vg2doc.html");
const CDP_PORT = 19226;
const BV = process.argv[2] || "BV1Hb42177qc";
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

class CDP {
  constructor(ws) { this.ws = ws; this.id = 0; this.p = new Map(); }
  static async connect(u) {
    const ws = new WebSocket(u);
    await new Promise((r, j) => { ws.onopen = r; ws.onerror = j; });
    const c = new CDP(ws);
    ws.onmessage = (e) => { const m = JSON.parse(e.data); if (m.id && c.p.has(m.id)) { const { resolve, reject } = c.p.get(m.id); c.p.delete(m.id); m.error ? reject(new Error(JSON.stringify(m.error))) : resolve(m.result); } };
    return c;
  }
  send(m, p = {}) {
    const id = ++this.id;
    return new Promise((res, rej) => {
      this.p.set(id, { resolve: res, reject: rej });
      this.ws.send(JSON.stringify({ id, method: m, params: p }));
      setTimeout(() => { if (this.p.has(id)) { this.p.delete(id); rej(new Error("timeout " + m)); } }, 600000);
    });
  }
  async eval(e) {
    const r = await this.send("Runtime.evaluate", { expression: e, awaitPromise: true, returnByValue: true, timeout: 600000 });
    if (r.exceptionDetails) throw new Error((r.exceptionDetails.exception || {}).description || r.exceptionDetails.text);
    return r.result.value;
  }
}

(async () => {
  const proc = spawn(EDGE, ["--headless=new", "--disable-gpu", "--no-sandbox", "--mute-audio",
    `--remote-debugging-port=${CDP_PORT}`, `--user-data-dir=${path.join(os.tmpdir(), "vg2doc-jsonp")}`,
    "file:///" + HTML.replace(/\\/g, "/")], { stdio: "ignore" });

  let url = null;
  for (let i = 0; i < 60 && !url; i++) {
    await sleep(500);
    try { const l = await (await fetch(`http://127.0.0.1:${CDP_PORT}/json`)).json(); const p = l.find(t => t.type === "page" && t.webSocketDebuggerUrl); if (p) url = p.webSocketDebuggerUrl; } catch (e) {}
  }
  if (!url) { console.error("CDP 连不上"); proc.kill(); process.exit(1); }
  const cdp = await CDP.connect(url);
  await cdp.send("Runtime.enable");
  await sleep(800);

  let pass = 0, fail = 0;
  const check = (n, c, x) => { if (c) { pass++; console.log("  ✓ " + n); } else { fail++; console.log("  ✗ " + n + (x !== undefined ? "  → " + JSON.stringify(x) : "")); } };

  console.log(`\n[1] JSONP 取 view 信息（${BV}）`);
  const view = await cdp.eval(`(async () => {
    const data = await new Promise((resolve, reject) => {
      const name = '__cb' + Date.now();
      const s = document.createElement('script');
      const t = setTimeout(() => reject(new Error('JSONP 超时')), 15000);
      window[name] = (d) => { clearTimeout(t); resolve(d); };
      s.src = 'https://api.bilibili.com/x/web-interface/view?bvid=${BV}&jsonp=jsonp&callback=' + name;
      s.onerror = () => { clearTimeout(t); reject(new Error('script 加载失败')); };
      document.head.appendChild(s);
    });
    return { code: data.code, title: data.data && data.data.title,
             cid: data.data && data.data.cid, duration: data.data && data.data.duration };
  })()`).catch(e => ({ err: e.message }));
  check("JSONP 成功", view.code === 0, view);
  check("拿到 cid", !!view.cid, view.cid);
  check("拿到标题", /指纹石盾/.test(view.title || ""), view.title);
  console.log(`      ${view.title} / cid=${view.cid} / ${view.duration}s`);

  console.log("\n[2] JSONP 取 playurl（platform=html5 → 单文件 MP4）");
  const play = await cdp.eval(`(async () => {
    const data = await new Promise((resolve, reject) => {
      const name = '__cb' + Date.now();
      const s = document.createElement('script');
      const t = setTimeout(() => reject(new Error('JSONP 超时')), 15000);
      window[name] = (d) => { clearTimeout(t); resolve(d); };
      s.src = 'https://api.bilibili.com/x/player/playurl?bvid=${BV}&cid=${view.cid}&qn=64&fnval=1&platform=html5&high_quality=1&jsonp=jsonp&callback=' + name;
      s.onerror = () => { clearTimeout(t); reject(new Error('script 加载失败')); };
      document.head.appendChild(s);
    });
    const durl = data.data && data.data.durl;
    return { code: data.code, quality: data.data && data.data.quality,
             n: durl ? durl.length : 0, url: durl ? durl[0].url : '',
             size: durl ? durl[0].size : 0 };
  })()`).catch(e => ({ err: e.message }));
  check("JSONP 成功", play.code === 0, play);
  check("拿到直链", !!play.url, play.url && play.url.slice(0, 60));
  check("单文件（durl=1）", play.n === 1, play.n);
  console.log(`      quality=${play.quality} size=${play.size} 域名=${play.url ? play.url.split('/')[2] : ''}`);

  console.log("\n[3] 浏览器跨域 fetch CDN 直链（决定性一步）");
  const fetched = await cdp.eval(`(async () => {
    const t0 = performance.now();
    const r = await fetch(${JSON.stringify(play.url)}, { headers: { Range: 'bytes=0-' } });
    if (!r.ok) return { ok: false, status: r.status };
    const blob = await r.blob();
    return { ok: true, status: r.status, mb: Math.round(blob.size / 1048576),
             ms: Math.round(performance.now() - t0), type: blob.type };
  })()`).catch(e => ({ ok: false, err: e.message }));
  check("CDN 允许浏览器跨域拉取", fetched.ok === true, fetched);
  if (fetched.ok) console.log(`      ${fetched.mb}MB，${fetched.ms}ms，${fetched.type}`);

  console.log("\n[4] 解码并取帧");
  const decode = await cdp.eval(`(async () => {
    const r = await fetch(${JSON.stringify(play.url)});
    const blob = await r.blob();
    state.file = new File([blob], 'bili.mp4', { type: 'video/mp4' });
    await attachVideo(URL.createObjectURL(blob), ${JSON.stringify(view.title)});
    document.getElementById('maxFrames').value = '5';
    document.getElementById('frameWidth').value = '640';
    state.frames = await buildFrames();
    return { w: state.vw, h: state.vh, dur: Math.round(state.duration),
             n: state.frames.length, firstLen: state.frames[0] ? state.frames[0].dataUrl.length : 0 };
  })()`).catch(e => ({ err: e.message }));
  check("浏览器能解码（w>0）", decode.w > 0, decode);
  check("时长合理", Math.abs((decode.dur || 0) - 488) < 6, decode.dur);
  check("取到帧", (decode.n || 0) >= 3, decode.n);
  check("画面非空", (decode.firstLen || 0) > 5000, decode.firstLen);

  console.log(`\n结果：${pass} 通过 / ${fail} 失败`);
  if (fail === 0) console.log("→ 结论：B 站可以完全不用任何服务，纯浏览器搞定。");
  try { cdp.ws.close(); } catch (e) {}
  proc.kill();
  process.exit(fail ? 1 : 0);
})().catch(e => { console.error("异常：", e); process.exit(1); });
