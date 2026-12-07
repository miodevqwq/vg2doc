// 回归测试：normalize 的配图挑选逻辑
// 不依赖任何模型接口。
const fs = require("fs");
const path = require("path");

const htmlPath = process.env.VG2DOC_HTML || path.join(__dirname, "..", "web", "vg2doc.html");
const code = fs.readFileSync(htmlPath, "utf8").match(/<script>([\s\S]*?)<\/script>/)[1];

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
  code + "\n;return { normalize, cleanDesc, stripJunkClauses };"
)(
  documentStub, { open: () => null }, storage, { now: () => 0 },
  { createObjectURL: () => "x", revokeObjectURL() {} },
  function Blob() {}, function File() {}, function FormData() {},
  async () => { throw new Error("no network"); },
  function AudioContext() {}, function OfflineAudioContext() {},
  { userAgent: "node" }, { protocol: "file:", origin: "null" }
);
const { normalize, cleanDesc } = api;

let pass = 0, failed = 0;
function ck(name, cond, extra) {
  if (cond) { pass++; console.log("  ✓ " + name); }
  else { failed++; console.log("  ✗ " + name + (extra !== undefined ? "  → " + JSON.stringify(extra) : "")); }
}

// 公共数据：帧很稀疏（32s 一张），步骤窗口 24s —— 窗口内常常没有帧
const DUR = 480;
const segs = [];
for (let i = 0; i < 120; i++) segs.push({ i, start: i * 4, end: i * 4 + 3.6, text: "第" + i + "句" });
const frames = [];
let fid = 0;
for (let t = 6; t < DUR; t += 32) {
  frames.push({
    id: String(fid).padStart(4, "0"), t,
    score: 100 - Math.abs(t - DUR / 2) * 0.2,
    desc: "画面描述" + fid, dataUrl: "d" + fid,
  });
  fid++;
}
function mkSteps(figureFn) {
  const steps = [];
  for (let k = 0; k < 20; k++) {
    steps.push({ seg: k * 6, text: "步骤" + k, caption: "模型写的图注" + k,
      figure: figureFn(k), bullets: [] });
  }
  return [{ title: "第一章", summary: "", steps }];
}
const flat = (sb) => sb.chapters.flatMap((c) => c.steps);

// ---------- 场景 A：模型给了正确帧号（含各种脏格式）----------
console.log("\n[A] 模型给出帧号（F0003 / F3 / 3 混用）");
{
  const mkChapters = mkSteps((k) => {
    const id = frames[Math.min(frames.length - 1, k)].id;
    if (k % 3 === 0) return "F" + id;          // F0003
    if (k % 3 === 1) return "F" + Number(id);  // F3
    return Number(id);                          // 3
  });
  const out = flat(normalize(mkChapters, segs, frames, DUR));
  const withFig = out.filter((s) => s.figureObj);
  // 只有 15 张不同帧，20 步里后 5 步必然复用不到 → 会走兜底，属正常
  ck("脏格式帧号都能认出来（前 15 步都是模型选的）",
     out.slice(0, 15).every((s) => s.figureObj && /^模型写的图注/.test(s.caption)),
     out.slice(0, 15).filter((s) => !/^模型写的图注/.test(s.caption)).length);

  let mono = true, prev = -Infinity;
  for (const s of withFig) { if (s.figureObj.t < prev) { mono = false; break; } prev = s.figureObj.t; }
  ck("按模型顺序选图，时间不倒退", mono);
  ck("图注保留模型写的（不替换）", out.every((s) => !s.figureObj || /^模型写的图注/.test(s.caption)));
}

// ---------- 场景 B：模型全给 null，只能兜底 ----------
console.log("\n[B] 模型全给 null → 兜底必须就近、单调");
{
  const mkChapters = mkSteps(() => null);
  const out = flat(normalize(mkChapters, segs, frames, DUR));
  const withFig = out.filter((s) => s.figureObj);
  ck("能兜底出大部分图（≥15）", withFig.length >= 15, withFig.length);

  let mono = true, prev = -Infinity, bad = null;
  for (const s of withFig) {
    if (s.figureObj.t < prev - 0.001) { mono = false; bad = { prev, now: s.figureObj.t }; break; }
    prev = s.figureObj.t;
  }
  ck("兜底后时间单调不倒退", mono, bad);

  let far = null;
  for (const s of out) {
    if (!s.figureObj) continue;
    const d = Math.abs(s.figureObj.t - (s.start + s.end) / 2);
    if (d > (s.end - s.start) / 2 + 25 && !far) far = { step: s.text, win: [s.start, s.end], t: s.figureObj.t, d };
  }
  ck("兜底的图都落在步骤窗口附近", !far, far);

  const ids = withFig.map((s) => s.figureObj.id);
  ck("没有重复用同一张图", new Set(ids).size === ids.length, ids.length - new Set(ids).size);
  ck("兜底时图注换成该图自己的描述", out.filter((s) => s.figureObj).every((s) => /^画面描述/.test(s.caption)));
}

// ---------- 场景 C：图注不被硬截断 ----------
console.log("\n[C] 兜底图注不做 24 字硬截断");
{
  const longDesc = "在圆形砖砌管道内一名背对镜头背部长有树枝状结构的角色正面对前方发光的树状物体";
  const f2 = frames.map((f) => ({ ...f, desc: longDesc }));
  const mkChapters2 = mkSteps(() => null);
  const out = flat(normalize(mkChapters2, segs, f2, DUR));
  const caps = out.filter((s) => s.figureObj).map((s) => s.caption);
  ck("图注长度超过 24 字（没有被硬截断）", caps.every((c) => c.length > 24), caps[0] && caps[0].length);
  ck("图注不出现半个引号/半句", caps.every((c) => !/[“"][^”"]*$/.test(c)), caps[0]);
}

// ---------- 场景 D：播放器 UI 垃圾信息必须剔掉 ----------
console.log("\n[D] 播放器 UI（字幕条/进度条/水印/弹幕）不该进图注");
{
  const cases = [
    ["角色面对敞开的木门，右侧有燃烧的火把，下方有字幕", "角色面对敞开的木门，右侧有燃烧的火把"],
    ["画面下方有字幕", ""],
    ["画面有进度条", ""],
    ["角色站在木梁上，下方有字幕，红色箭头指向下方", "角色站在木梁上，红色箭头指向下方"],
    ["字幕提示「贴墙走」，角色悬挂在拱顶下方", "字幕提示「贴墙走」，角色悬挂在拱顶下方"],
    ["角色站在圆形管道内，右下角有B站水印", "角色站在圆形管道内"],
    ["角色面对标着345的铁栅栏门，地上散落干草", "角色面对标着345的铁栅栏门，地上散落干草"],
    ["弹幕飘过，角色站在石砌走廊", "角色站在石砌走廊"],
  ];
  let bad = null;
  for (const [inp, want] of cases) {
    const got = cleanDesc(inp);
    if (got !== want && !bad) bad = { inp, want, got };
  }
  ck("8 种 UI 垃圾句式都按预期处理", !bad, bad);

  const all = cases.map(([i]) => cleanDesc(i)).join("");
  ck("剔除后不残留「下方有字幕/有进度条/水印/弹幕」", !/下方有字幕|有进度条|水印|弹幕/.test(all), all);
  ck("有内容的字幕引用被保留", cleanDesc("字幕提示「贴墙走」，角色悬挂").includes("贴墙走"));
}

console.log(`\n结果：${pass} 通过 / ${failed} 失败`);
process.exit(failed ? 1 : 0);
