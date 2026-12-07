// 回归测试：normalize 的配图挑选逻辑
// 不依赖任何模型接口，用合成数据复现「帧号格式不对 → 兜底乱挑 → 时间乱跳」的 bug。
const fs = require("fs");
const path = require("path");

const htmlPath = process.env.VG2DOC_HTML || path.join(__dirname, "..", "web", "vg2doc.html");
const html = fs.readFileSync(htmlPath, "utf8");
const code = html.match(/<script>([\s\S]*?)<\/script>/)[1];

// --- 最小 DOM 桩 ---
const ctxStub = {
  getImageData: () => ({ data: new Uint8ClampedArray(4) }),
  drawImage() {}, fillRect() {}, fillText() {},
  set fillStyle(v) {}, set font(v) {},
};
function el() {
  return {
    value: "", textContent: "", scrollTop: 0, hidden: false, disabled: false,
    src: "", srcdoc: "", checked: false, width: 0, height: 0, style: {},
    classList: { add() {}, remove() {}, contains: () => false },
    addEventListener() {}, removeEventListener() {}, appendChild() {}, click() {},
    remove() {}, scrollIntoView() {}, querySelector: () => null, querySelectorAll: () => [],
    getContext: () => ctxStub, toDataURL: () => "data:image/jpeg;base64,AA",
    getBoundingClientRect: () => ({ width: 0, height: 0 }),
  };
}
const els = {};
const documentStub = {
  getElementById: (id) => (els[id] = els[id] || el()),
  querySelector: () => null, querySelectorAll: () => [],
  createElement: () => el(), body: el(),
};
const storage = { _d: {}, getItem(k) { return this._d[k] ?? null; }, setItem(k, v) { this._d[k] = String(v); } };

const api = new Function(
  "document", "window", "localStorage", "performance", "URL", "Blob", "File", "FormData", "fetch",
  "AudioContext", "OfflineAudioContext", "navigator", "location",
  code + "\n;return { normalize };"
)(
  documentStub, { open: () => null }, storage, { now: () => 0 },
  { createObjectURL: () => "x", revokeObjectURL() {} },
  function Blob() {}, function File() {}, function FormData() {},
  async () => { throw new Error("no network in test"); },
  function AudioContext() {}, function OfflineAudioContext() {},
  { userAgent: "node" }, { protocol: "file:", origin: "null" }
);

const { normalize } = api;

let pass = 0, failed = 0;
function ck(name, cond, extra) {
  if (cond) { pass++; console.log("  ✓ " + name); }
  else { failed++; console.log("  ✗ " + name + (extra !== undefined ? "  → " + JSON.stringify(extra) : "")); }
}

// ---------- 合成数据 ----------
// 刻意做得「帧比步骤窗口稀疏」：这正是线上出问题的条件——
// 步骤窗口里找不到帧时，旧逻辑会从全片按分数乱挑，导致时间跳、图注对不上。
const DUR = 480;
const NSEG = 120;
const segs = [];
for (let i = 0; i < NSEG; i++) {
  segs.push({ i, start: i * 4, end: i * 4 + 3.6, text: "第" + i + "句解说词" });
}

// 帧：每 32 秒一张（很稀疏），分数在中间最高，逼旧逻辑反复挑中段帧
const frames = [];
let fid = 0;
for (let t = 6; t < DUR; t += 32) {
  frames.push({
    id: String(fid).padStart(4, "0"),
    t,
    score: 100 - Math.abs(t - DUR / 2) * 0.2,   // 中间分高
    desc: "画面描述" + fid,
    dataUrl: "d" + fid,
  });
  fid++;
}

// 章节：20 步，每步间隔 24 秒（窗口 24s，但帧 32s 一张 → 大量窗口内无帧）
const steps = [];
for (let k = 0; k < 20; k++) {
  const segIdx = k * 6;
  const ft = frames[Math.min(frames.length - 1, k)].id;
  let figure;
  if (k % 4 === 0) figure = "F" + ft;                    // 正常 "F0012"
  else if (k % 4 === 1) figure = "F" + Number(ft);      // "F12"
  else if (k % 4 === 2) figure = Number(ft);            // 纯数字
  else figure = null;                                   // null
  steps.push({ seg: segIdx, text: "步骤" + k, caption: "模型写的图注" + k, figure, bullets: [] });
}
const chapters = [{ title: "第一章", summary: "", steps }];

const sb = normalize(chapters, segs, frames, DUR);
const all = [];
for (const ch of sb.chapters) for (const s of ch.steps) all.push(s);

ck("步骤数不变（20）", all.length === 20, all.length);

// 1) 时间单调
let mono = true, prev = -Infinity, bad = null;
for (const s of all) {
  if (!s.figureObj) continue;
  if (s.figureObj.t < prev - 0.001) { mono = false; bad = { prev, now: s.figureObj.t }; break; }
  prev = s.figureObj.t;
}
ck("配图时间单调不倒退", mono, bad);

// 2) 每张图都落在自己步骤窗口附近（±25s）
let far = null;
let checked = 0;
for (const s of all) {
  if (!s.figureObj) continue;
  checked++;
  const d = Math.abs(s.figureObj.t - (s.start + s.end) / 2);
  const tol = (s.end - s.start) / 2 + 25;
  if (d > tol && !far) far = { step: s.text, win: [s.start, s.end], t: s.figureObj.t, d };
}
ck("配图都落在步骤时间窗附近", !far, far);
ck("至少选出了大部分配图（≥15）", checked >= 15, checked);

// 3) 重复使用同一张图？不应发生
const ids = all.filter((s) => s.figureObj).map((s) => s.figureObj.id);
ck("没有重复用同一张图", new Set(ids).size === ids.length, ids.length - new Set(ids).size);

// 4) 兜底时图注换成该图自己的描述（保证图注↔图片一致）
let mismatch = null;
for (const s of all) {
  if (!s.figureObj) continue;
  // 若图注是 "模型写的图注N" 说明用了模型给的帧；若以 "画面描述" 开头说明走了兜底替换
  const isModel = /^模型写的图注/.test(s.caption);
  const isDesc = /^画面描述/.test(s.caption);
  if (!isModel && !isDesc) { mismatch = s.caption; break; }
}
ck("图注要么是模型写的、要么是兜底图的自身描述", !mismatch, mismatch);

console.log(`\n结果：${pass} 通过 / ${failed} 失败`);
process.exit(failed ? 1 : 0);
