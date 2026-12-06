/* 端到端：用 CDP 驱动无头 Edge，真跑浏览器里的「解码音轨 + 抓帧 + 视觉标注」。
   需要：node 22+（自带 WebSocket）、Edge、一个本地测试视频。 */

const fs = require("fs");
const http = require("http");
const path = require("path");
const { spawn } = require("child_process");

const EDGE = "C:\\Program Files (x86)\\Microsoft\\Edge\\Application\\msedge.exe";
const HTML = path.join(__dirname, "..", "web", "vg2doc.html");
const VIDEO = path.join(__dirname, "_e2e_sample.mp4");
const PORT = 18777;
const CDP_PORT = 19222;

const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

function serveVideo() {
  return new Promise((resolve) => {
    const server = http.createServer((req, res) => {
      const headers = {
        "Access-Control-Allow-Origin": "*",
        "Access-Control-Allow-Headers": "*",
        "Access-Control-Allow-Methods": "GET,POST,OPTIONS",
      };
      if (req.method === "OPTIONS") { res.writeHead(204, headers); res.end(); return; }
      if (req.url.startsWith("/sample.mp4")) {
        const stat = fs.statSync(VIDEO);
        res.writeHead(200, { ...headers, "Content-Type": "video/mp4", "Content-Length": stat.size });
        fs.createReadStream(VIDEO).pipe(res);
        return;
      }
      res.writeHead(200, { ...headers, "Content-Type": "text/plain" });
      res.end("ok");
    });
    server.listen(PORT, "127.0.0.1", () => resolve(server));
  });
}

class CDP {
  constructor(ws) { this.ws = ws; this.id = 0; this.pending = new Map(); this.events = []; }
  static async connect(url) {
    const ws = new WebSocket(url);
    await new Promise((res, rej) => { ws.onopen = res; ws.onerror = rej; });
    const c = new CDP(ws);
    ws.onmessage = (ev) => {
      const msg = JSON.parse(ev.data);
      if (msg.id && c.pending.has(msg.id)) {
        const { resolve, reject } = c.pending.get(msg.id);
        c.pending.delete(msg.id);
        msg.error ? reject(new Error(JSON.stringify(msg.error))) : resolve(msg.result);
      } else if (msg.method) c.events.push(msg);
    };
    return c;
  }
  send(method, params = {}) {
    const id = ++this.id;
    return new Promise((resolve, reject) => {
      this.pending.set(id, { resolve, reject });
      this.ws.send(JSON.stringify({ id, method, params }));
      setTimeout(() => { if (this.pending.has(id)) { this.pending.delete(id); reject(new Error("CDP 超时: " + method)); } }, 180000);
    });
  }
  async eval(expr, awaitPromise = true) {
    const r = await this.send("Runtime.evaluate", {
      expression: expr, awaitPromise, returnByValue: true, timeout: 180000,
    });
    if (r.exceptionDetails) {
      const d = r.exceptionDetails;
      throw new Error((d.exception && (d.exception.description || d.exception.value)) || d.text);
    }
    return r.result.value;
  }
}

async function main() {
  if (!fs.existsSync(VIDEO)) { console.error("缺少测试视频：" + VIDEO); process.exit(1); }
  const server = await serveVideo();

  const profile = path.join(require("os").tmpdir(), "vg2doc-e2e-profile");
  const proc = spawn(EDGE, [
    "--headless=new", "--disable-gpu", "--no-sandbox", "--mute-audio",
    `--remote-debugging-port=${CDP_PORT}`, `--user-data-dir=${profile}`,
    "--autoplay-policy=no-user-gesture-required",
    "file:///" + HTML.replace(/\\/g, "/"),
  ], { stdio: "ignore" });

  let wsUrl = null;
  for (let i = 0; i < 60; i++) {
    await sleep(500);
    try {
      const list = await (await fetch(`http://127.0.0.1:${CDP_PORT}/json`)).json();
      const page = list.find((t) => t.type === "page" && t.webSocketDebuggerUrl);
      if (page) { wsUrl = page.webSocketDebuggerUrl; break; }
    } catch (e) {}
  }
  if (!wsUrl) { console.error("连不上 CDP"); proc.kill(); server.close(); process.exit(1); }

  const cdp = await CDP.connect(wsUrl);
  await cdp.send("Runtime.enable");
  await sleep(1200);

  let pass = 0, fail = 0;
  const check = (name, cond, extra) => {
    if (cond) { pass++; console.log("  ✓ " + name); }
    else { fail++; console.log("  ✗ " + name + (extra !== undefined ? "  → " + JSON.stringify(extra) : "")); }
  };

  console.log("\n[0] 页面加载");
  const ready = await cdp.eval("document.getElementById('log').textContent");
  check("脚本已执行", /就绪/.test(ready), ready.slice(0, 80));
  const hasApi = await cdp.eval("[typeof state, typeof buildFrames, typeof extractAudio, typeof buildGuideHtml].join(',')");
  check("内部函数可访问", hasApi === "object,function,function,function", hasApi);

  console.log("\n[1] 载入视频（走 HTTP，模拟跨域场景）");
  const info = await cdp.eval(`(async () => {
    const r = await fetch('http://127.0.0.1:${PORT}/sample.mp4');
    const blob = await r.blob();
    state.file = new File([blob], 'e2e_sample.mp4', { type: 'video/mp4' });
    await attachVideo(URL.createObjectURL(blob), 'e2e_sample');
    return { duration: state.duration, w: state.vw, h: state.vh, title: state.title };
  })()`);
  check("拿到时长", info.duration > 11 && info.duration < 13, info.duration);
  check("拿到分辨率", info.w === 640 && info.h === 360, [info.w, info.h]);
  check("标题自动填入", info.title === "e2e_sample", info.title);

  console.log("\n[2] 解码音轨 → 16k 单声道 WAV");
  const audio = await cdp.eval(`(async () => {
    const a = await extractAudio();
    const head = new DataView(await a.blob.slice(0, 44).arrayBuffer());
    const riff = String.fromCharCode(head.getUint8(0), head.getUint8(1), head.getUint8(2), head.getUint8(3));
    const rate = head.getUint32(24, true);
    return { size: a.blob.size, duration: a.duration, riff, rate };
  })()`);
  check("产出 WAV", audio.size > 100000, audio.size);
  check("RIFF 头正确", audio.riff === "RIFF", audio.riff);
  check("重采样到 16k", audio.rate === 16000, audio.rate);
  check("时长合理", Math.abs(audio.duration - 12) < 1.5, audio.duration);

  console.log("\n[3] 场景检测 + 抓帧（真读像素）");
  const frames = await cdp.eval(`(async () => {
    document.getElementById('maxFrames').value = '6';
    document.getElementById('frameWidth').value = '480';
    state.frames = await buildFrames();
    return state.frames.map(x => ({ id: x.id, t: Math.round(x.t * 10) / 10, score: Math.round(x.score),
      len: x.dataUrl.length, head: x.dataUrl.slice(0, 23) }));
  })()`);
  check("抓到帧", frames.length >= 3, frames.length);
  check("时间递增", frames.every((f, i) => i === 0 || f.t >= frames[i - 1].t), frames.map((f) => f.t));
  check("是 JPEG data URI", frames.every((f) => f.head.startsWith("data:image/jpeg")), frames[0] && frames[0].head);
  check("图片有实际内容", frames.every((f) => f.len > 3000), frames.map((f) => f.len));
  console.log("      帧时间：" + frames.map((f) => f.t + "s").join(", "));

  console.log("\n[4] 视觉标注（本地 llama.cpp，CORS 实测）");
  const vision = await cdp.eval(`(async () => {
    document.getElementById('visUrl').value = 'http://127.0.0.1:8080/v1/chat/completions';
    document.getElementById('visModel').value = 'Qwen3-VL-2B-Instruct';
    const probe = await postJson('http://127.0.0.1:8080/v1/chat/completions', {
      model: 'Qwen3-VL-2B-Instruct', stream: false, temperature: 0, max_tokens: 60,
      messages: [{ role: 'user', content: [
        { type: 'image_url', image_url: { url: state.frames[0] ? state.frames[0].dataUrl : '' } },
        { type: 'text', text: '一句话说明这是什么画面。' }]}]
    }, null, { timeout: 120000 });
    return probe.choices[0].message.content;
  })()`).catch((e) => "ERR: " + e.message);
  const visionOk = typeof vision === "string" && !vision.startsWith("ERR:");
  check("跨域调用成功", visionOk, vision);
  if (visionOk) console.log("      模型说：" + String(vision).slice(0, 80));

  console.log("\n[5] 渲染成品（用假 storyboard，验证拼装）");
  const out = await cdp.eval(`(() => {
    const sb = { chapters: [{ id: 'c1', title: '第一章', summary: '测试',
      steps: [{ id: 'c1-s1', text: '先往前走', bullets: ['注意落石'], caption: '前方通道',
        start: 0, end: 6, figureObj: state.frames[0] }] }] };
    const html = buildGuideHtml('测试视频', sb, { source: 'e2e_sample.mp4', url: '', duration: 12, lede: '' });
    document.getElementById('title').value = '测试视频';
    state.guideHtml = html;
    return { len: html.length, hasImg: html.includes('data:image/jpeg'), hasCap: html.includes('图 1'),
             hasTs: /图 1<\\/span><span class="ts">\\d+:\\d\\d/.test(html) };
  })()`);
  check("生成 HTML", out.len > 3000, out.len);
  check("内嵌截图", out.hasImg);
  check("有图注编号", out.hasCap);
  check("图注带时间戳", out.hasTs);

  console.log("\n[6] 文件名规则");
  const name = await cdp.eval(`sanitizeName(document.getElementById('title').value) + '图文攻略.html'`);
  check("标题+图文攻略.html", name === "测试视频图文攻略.html", name);

  console.log(`\n结果：${pass} 通过 / ${fail} 失败`);
  try { cdp.ws.close(); } catch (e) {}
  proc.kill();
  server.close();
  process.exit(fail ? 1 : 0);
}

main().catch((e) => { console.error("E2E 异常：", e); process.exit(1); });
