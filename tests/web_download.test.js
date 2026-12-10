// 下载进度：用假的 ReadableStream 验证进度回调与最终 Blob
const fs = require("fs");
const path = require("path");

const htmlPath = process.env.VG2DOC_HTML || path.join(__dirname, "..", "web", "vg2doc.html");
const code = fs.readFileSync(htmlPath, "utf8").match(/<script>([\s\S]*?)<\/script>/)[1];

// --- DOM 桩，记录进度条文字 ---
const els = {};
function mkEl(id) {
  return {
    id, value: "", textContent: "", hidden: false, style: {}, checked: false, type: "",
    disabled: false, src: "", srcdoc: "", width: 0, height: 0,
    classList: { add() {}, remove() {}, contains: () => false },
    addEventListener() {}, removeEventListener() {}, appendChild() {}, click() {},
    remove() {}, scrollIntoView() {}, querySelector: () => null, querySelectorAll: () => [],
    getContext: () => ({
      getImageData: () => ({ data: new Uint8ClampedArray(4) }),
      drawImage() {}, fillRect() {}, fillText() {}, set fillStyle(v) {}, set font(v) {},
    }),
    toDataURL: () => "data:image/jpeg;base64,AA",
    getBoundingClientRect: () => ({ width: 0, height: 0 }),
  };
}
const documentStub = {
  getElementById: (id) => (els[id] = els[id] || mkEl(id)),
  querySelector: () => null, querySelectorAll: () => [],
  createElement: () => mkEl(), body: mkEl(),
};
const storage = { _d: {}, getItem(k) { return this._d[k] ?? null; }, setItem(k, v) { this._d[k] = String(v); } };

// 假 fetch：返回带 content-length 的流，分 5 块
const CHUNK = 200 * 1024;
const NCHUNK = 5;
const TOTAL = CHUNK * NCHUNK;
function makeStreamResponse() {
  let i = 0;
  const reader = {
    async read() {
      if (i >= NCHUNK) return { done: true, value: undefined };
      i++;
      return { done: false, value: new Uint8Array(CHUNK) };
    },
  };
  return {
    ok: true, status: 200,
    headers: { get: (k) => (k.toLowerCase() === "content-length" ? String(TOTAL) : "video/mp4") },
    body: { getReader: () => reader },
    async blob() { throw new Error("不该走 blob() 分支"); },
    async text() { return ""; },
  };
}

const api = new Function(
  "document", "window", "localStorage", "performance", "URL", "Blob", "File", "FormData", "fetch",
  "AudioContext", "OfflineAudioContext", "navigator", "location",
  code + "\n;return { readBlobWithProgress, downloadMedia };"
)(
  documentStub, { open: () => null }, storage, { now: () => Date.now() },
  { createObjectURL: () => "blob:x", revokeObjectURL() {} },
  function Blob(parts, opts) { this.parts = parts; this.size = parts.reduce((a, p) => a + (p.length || 0), 0); this.type = (opts || {}).type; },
  function File() {}, function FormData() {},
  async () => makeStreamResponse(),
  function AudioContext() {}, function OfflineAudioContext() {},
  { userAgent: "node" }, { protocol: "file:", origin: "null" }
);

let pass = 0, failed = 0;
const ck = (n, c, e) => { if (c) { pass++; console.log("  ✓ " + n); } else { failed++; console.log("  ✗ " + n + (e !== undefined ? "  → " + JSON.stringify(e) : "")); } };

(async () => {
  console.log("\n[下载进度]");
  const resp = makeStreamResponse();
  const blob = await api.readBlobWithProgress(resp);

  ck("返回的 Blob 大小正确", blob.size === TOTAL, { got: blob.size, want: TOTAL });
  ck("Blob 类型取自 content-type", blob.type === "video/mp4", blob.type);
  ck("进度条显示出来了（hidden=false）", els.dlWrap && els.dlWrap.hidden === false);
  const txt = els.dlText.textContent;
  ck("完成文案含「下载完成」", /下载完成/.test(txt), txt);
  ck("完成文案含大小（KB/MB）", /(KB|MB)/.test(txt), txt);
  ck("进度条填满 100%", els.dlFill.style.width === "100%", els.dlFill.style.width);
  ck("分块数正确（没有被丢块）", blob.parts.length === NCHUNK, blob.parts.length);

  console.log(`\n结果：${pass} 通过 / ${failed} 失败`);
  process.exit(failed ? 1 : 0);
})();
