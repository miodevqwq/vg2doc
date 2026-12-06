/* 端到端：网页版贴一个真实 B 站链接 → 走解析服务 → 载入 → 取帧。
   验证「浏览器拿不到的视频，经本地解析器代理后能正常处理」。 */
const fs = require("fs");
const path = require("path");
const os = require("os");
const { spawn } = require("child_process");

const EDGE = "C:\\Program Files (x86)\\Microsoft\\Edge\\Application\\msedge.exe";
const HTML = path.join(__dirname, "..", "web", "vg2doc.html");
const RESOLVER = process.env.VG2DOC_RESOLVER || "http://127.0.0.1:18800";
const PAGE_URL = process.argv[2] || "https://b23.tv/okfdhlb";
const MODE = process.argv[3] || "vg2doc";
const CDP_PORT = 19225;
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
      setTimeout(() => { if (this.p.has(id)) { this.p.delete(id); rej(new Error("timeout " + m)); } }, 900000);
    });
  }
  async eval(e) {
    const r = await this.send("Runtime.evaluate", { expression: e, awaitPromise: true, returnByValue: true, timeout: 900000 });
    if (r.exceptionDetails) throw new Error((r.exceptionDetails.exception || {}).description || r.exceptionDetails.text);
    return r.result.value;
  }
}

(async () => {
  const PAGE = process.env.VG2DOC_PAGE || ("file:///" + HTML.replace(/\\/g, "/"));
  const proc = spawn(EDGE, ["--headless=new", "--disable-gpu", "--no-sandbox", "--mute-audio",
    `--remote-debugging-port=${CDP_PORT}`, `--user-data-dir=${path.join(os.tmpdir(), "vg2doc-url")}`,
    PAGE], { stdio: "ignore" });

  let url = null;
  for (let i = 0; i < 60 && !url; i++) {
    await sleep(500);
    try {
      const l = await (await fetch(`http://127.0.0.1:${CDP_PORT}/json`)).json();
      const pages = l.filter((t) => t.type === "page" && t.webSocketDebuggerUrl);
      // 无头 Edge 会同时挂着 about:blank 的 target，必须等到真正加载了页面的那个
      const p = pages.find((t) => /^(https?|file):/.test(t.url || ""));
      if (p) url = p.webSocketDebuggerUrl;
    } catch (e) {}
  }
  if (!url) { console.error("CDP 连不上"); proc.kill(); process.exit(1); }
  const cdp = await CDP.connect(url);
  await cdp.send("Runtime.enable");
  // 等页面真正就绪（http 源加载比 file:// 慢，抢跑会拿到 about:blank）
  for (let i = 0; i < 40; i++) {
    const ok = await cdp.eval(
      `(document.readyState === "complete") && !!document.getElementById("resolverUrl")`
    ).catch(() => false);
    if (ok) break;
    await sleep(500);
  }

  let pass = 0, fail = 0;
  const check = (n, c, x) => { if (c) { pass++; console.log("  ✓ " + n); } else { fail++; console.log("  ✗ " + n + (x !== undefined ? "  → " + JSON.stringify(x) : "")); } };

  console.log("\n[1] 解析服务健康检查");
  const health = await cdp.eval(`(async () => {
    const r = await fetch('${RESOLVER}/health');
    return r.ok ? await r.json() : { ok: false, status: r.status };
  })()`).catch(e => ({ ok: false, err: e.message }));
  check("解析服务可达", health.ok === true, health);

  console.log("\n[2] 填链接 → 点「读取地址」（真实 B 站视频）");
  const t0 = Date.now();
  const loaded = await cdp.eval(`(async () => {
    document.getElementById('resolverUrl').value = '${RESOLVER}';
    document.getElementById('videoUrl').value = ${JSON.stringify(PAGE_URL)};
    document.getElementById('loadUrl').click();
    // 需要人机验证时，自动答题
    for (let i = 0; i < 900; i++) {
      await new Promise(r => setTimeout(r, 1000));
      const box = document.getElementById('challengeBox');
      if (box && !box.hidden) {
        const q = document.getElementById('challengeQ').textContent;
        const m = /(\\d+)\\s*\\+\\s*(\\d+)/.exec(q);
        if (m) {
          document.getElementById('challengeA').value = String(+m[1] + +m[2]);
          document.getElementById('challengeOk').click();
        }
      }
      if (state.file && state.vw > 0) break;
      if (state.failed) break;
    }
    return { hasFile: !!state.file, w: state.vw, h: state.vh,
             dur: Math.round(state.duration), title: state.title,
             mb: state.file ? Math.round(state.file.size / 1048576) : 0,
             log: document.getElementById('log').textContent.slice(-400) };
  })()`);
  console.log(`      耗时 ${((Date.now() - t0) / 1000).toFixed(0)}s`);
  check("拿到文件", loaded.hasFile, loaded.log);
  check("浏览器能解码（w>0）", loaded.w > 0, [loaded.w, loaded.h]);
  check("高度 720", loaded.h === 720, [loaded.w, loaded.h]);
  check("时长约 488s", Math.abs(loaded.dur - 488) < 5, loaded.dur);
  check("标题取自视频", /指纹石盾/.test(loaded.title || ""), loaded.title);

  console.log("\n[3] 取帧（确认画面正常，不是黑屏）");
  const fr = await cdp.eval(`(async () => {
    document.getElementById('maxFrames').value = '6';
    document.getElementById('frameWidth').value = '640';
    const t = performance.now();
    state.frames = await buildFrames();
    return { n: state.frames.length, ms: Math.round(performance.now() - t),
             times: state.frames.map(f => Math.round(f.t)),
             firstLen: state.frames[0] ? state.frames[0].dataUrl.length : 0 };
  })()`);
  check("取到多帧", fr.n >= 3, fr.n);
  check("图片非空", fr.firstLen > 5000, fr.firstLen);
  console.log(`      帧时间：${fr.times.join(", ")}s，用时 ${(fr.ms / 1000).toFixed(0)}s`);

  console.log("\n[4] 文件名规则");
  const name = await cdp.eval(`sanitizeName(document.getElementById('title').value) + '图文攻略.html'`);
  check("标题+图文攻略.html", /指纹石盾.*图文攻略\.html$/.test(name), name);

  console.log(`\n结果：${pass} 通过 / ${fail} 失败`);
  try { cdp.ws.close(); } catch (e) {}
  proc.kill();
  process.exit(fail ? 1 : 0);
})().catch(e => { console.error("异常：", e); process.exit(1); });
