// 诊断：跑一遍网页版全流程，dump 出时间轴相关的中间数据
// 用法：VG2DOC_PAGE=... VG2DOC_RESOLVER=... node tests/diag_timeline.js "<b23链接>"
const os = require("os");
const path = require("path");
const { spawn } = require("child_process");

const EDGE = process.env.VG2DOC_EDGE ||
  "C:\\Program Files (x86)\\Microsoft\\Edge\\Application\\msedge.exe";
const PAGE = process.env.VG2DOC_PAGE || "http://127.0.0.1:18802/";
const PAGE_URL = process.argv[2] || "https://b23.tv/okfdhlb";
const RESOLVER = process.env.VG2DOC_RESOLVER || "http://127.0.0.1:18802";
const CDP_PORT = 19411;

const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

async function main() {
  const prof = path.join(os.tmpdir(), "vg2doc-diag-" + Date.now());
  const proc = spawn(EDGE, [
    "--headless=new", "--disable-gpu", "--no-sandbox",
    `--remote-debugging-port=${CDP_PORT}`, `--user-data-dir=${prof}`,
    "--autoplay-policy=no-user-gesture-required", PAGE,
  ], { stdio: "ignore" });

  let wsUrl = null;
  for (let i = 0; i < 60 && !wsUrl; i++) {
    await sleep(500);
    try {
      const list = await (await fetch(`http://127.0.0.1:${CDP_PORT}/json`)).json();
      const p = list.filter((t) => t.type === "page" && t.webSocketDebuggerUrl)
        .find((t) => /^(https?|file):/.test(t.url || ""));
      if (p) wsUrl = p.webSocketDebuggerUrl;
    } catch (e) {}
  }
  if (!wsUrl) { console.log("连不上 CDP"); proc.kill(); process.exit(1); }

  const ws = new WebSocket(wsUrl);
  await new Promise((r) => (ws.onopen = r));
  let id = 0; const pend = new Map();
  ws.onmessage = (e) => {
    const m = JSON.parse(e.data);
    if (m.id && pend.has(m.id)) { pend.get(m.id)(m.result); pend.delete(m.id); }
  };
  const ev = (expr) => new Promise((r) => {
    const i = ++id;
    pend.set(i, (v) => r(v && v.result ? v.result.value : null));
    ws.send(JSON.stringify({ id: i, method: "Runtime.evaluate",
      params: { expression: expr, returnByValue: true, awaitPromise: true } }));
  });

  for (let i = 0; i < 60; i++) {
    const ok = await ev(`document.readyState==="complete" && !!document.getElementById('resolverUrl')`).catch(() => false);
    if (ok) break;
    await sleep(500);
  }
  console.log("页面就绪");

  const res = await ev(`(async () => {
    document.getElementById('resolverUrl').value = ${JSON.stringify(RESOLVER)};
    document.getElementById('noAuth').checked = true;
    document.getElementById('videoUrl').value = ${JSON.stringify(PAGE_URL)};
    document.getElementById('loadUrl').click();
    for (let i = 0; i < 600; i++) { await new Promise(r=>setTimeout(r,1000)); if (state.file || state.failed) break; }
    if (!state.file) return {error:'载入失败: ' + document.getElementById('log').textContent.slice(-300)};
    return {ok:true, dur: state.duration, vw: state.vw, vh: state.vh};
  })()`);
  console.log("载入:", JSON.stringify(res));
  if (!res || res.error) { proc.kill(); process.exit(1); }

  console.log("跑全流程（含语音识别/看图/成文），可能要几分钟…");
  const out = await ev(`(async () => {
    try { await runPipeline(); } catch (e) { return {error: String(e)}; }
    const segs = state.segments || [];
    const frames = state.frames || [];
    const sb = state.storyboard;
    const segInfo = segs.map(s => ({i:s.i, a:+s.start.toFixed(1), b:+s.end.toFixed(1), t:s.text.slice(0,18)}));
    let mono = true, prev = -1;
    for (const s of segs) { if (s.start < prev - 0.01) mono = false; prev = s.start; }
    const frameInfo = frames.map(f => ({id:f.id, t:+f.t.toFixed(1), d:(f.desc||'').slice(0,14)}));
    const stepInfo = [];
    if (sb) for (const ch of sb.chapters) for (const s of ch.steps)
      stepInfo.push({ch:ch.title.slice(0,10), seg:s.seg, a:+s.start.toFixed(1), e:+s.end.toFixed(1),
        figId: s.figureObj? s.figureObj.id : null, figT: s.figureObj? +s.figureObj.t.toFixed(1) : null});
    return {segMonotonic: mono, nSeg: segs.length, nFrame: frames.length, segInfo, frameInfo, stepInfo};
  })()`);

  if (!out || out.error) { console.log("流程失败:", out && out.error); proc.kill(); process.exit(1); }

  console.log("\n===== 分段是否单调:", out.segMonotonic, " 段数:", out.nSeg, " 帧数:", out.nFrame);
  console.log("\n----- 前 30 个分段（i / start / end / 文本）-----");
  out.segInfo.slice(0, 30).forEach((s) =>
    console.log(`  ${String(s.i).padStart(3)}  ${String(s.a).padStart(7)} - ${String(s.b).padStart(7)}  ${s.t}`));
  console.log("\n----- 帧（id / t / 描述）-----");
  out.frameInfo.forEach((f) => console.log(`  ${f.id}  ${String(f.t).padStart(7)}s  ${f.d}`));
  console.log("\n----- 每步引用的帧 -----");
  out.stepInfo.forEach((s, i) =>
    console.log(`  ${String(i+1).padStart(2)}. [${s.ch}] seg=${String(s.seg).padStart(3)} 窗口 ${s.a}-${s.e} → 帧${s.figId} @ ${s.figT}`));

  const fs = require("fs");
  fs.writeFileSync(path.join(__dirname, "_diag_dump.json"), JSON.stringify(out, null, 1));
  console.log("\n已保存 tests/_diag_dump.json");
  proc.kill();
  process.exit(0);
}

main().catch((e) => { console.error(e); process.exit(1); });
