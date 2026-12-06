/* 在 Node 里用 DOM 桩跑单文件 HTML 的核心逻辑，验证移植是否正确。 */
const fs = require("fs");
const path = require("path");

const HTML = path.join(__dirname, "..", "web", "vg2doc.html");
const html = fs.readFileSync(HTML, "utf8");
const m = html.match(/<script>([\s\S]*?)<\/script>/);
if (!m) { console.error("找不到 <script>"); process.exit(1); }
const code = m[1];

/* ---- DOM / 浏览器桩 ---- */
const ctxStub = {
  getImageData: () => ({ data: new Uint8ClampedArray(4) }),
  drawImage() {}, fillRect() {}, fillText() {},
  set fillStyle(v) {}, set font(v) {},
};
function makeEl() {
  return {
    value: "", textContent: "", scrollTop: 0, hidden: false, disabled: false,
    srcdoc: "", width: 0, height: 0, style: {},
    classList: { add() {}, remove() {}, contains: () => false },
    addEventListener() {}, removeEventListener() {}, appendChild() {},
    click() {}, remove() {}, scrollIntoView() {},
    querySelector: () => null, querySelectorAll: () => [],
    getContext: () => ctxStub,
    toDataURL: () => "data:image/jpeg;base64,AAAA",
    getBoundingClientRect: () => ({ width: 0, height: 0 }),
  };
}
const els = {};
const documentStub = {
  getElementById(id) { return (els[id] = els[id] || makeEl()); },
  querySelector: () => null,
  querySelectorAll: () => [],
  createElement: () => makeEl(),
  body: makeEl(),
};
const storage = {
  _d: {},
  getItem(k) { return this._d[k] === undefined ? null : this._d[k]; },
  setItem(k, v) { this._d[k] = String(v); },
};
const win = { open: () => null, AudioContext: function () {} };

const factory = new Function(
  "document", "window", "localStorage", "performance", "URL", "Blob", "File",
  "FormData", "fetch", "AudioContext", "OfflineAudioContext", "navigator", "location",
  code + "\n;return { fmtTime, sanitizeName, mergeSegments, splitPlainText, cleanDesc, normalize, buildGuideHtml, extractJson, splitPlainText };"
);

const api = factory(
  documentStub, win, storage,
  { now: () => 0 },
  { createObjectURL: () => "blob:x", revokeObjectURL() {} },
  function Blob() {}, function File() {}, function FormData() {},
  async () => { throw new Error("no network in test"); },
  function AudioContext() {}, function OfflineAudioContext() {},
  { userAgent: "node" },
  { protocol: "file:", origin: "null" }
);

let pass = 0, fail = 0;
function check(name, cond, extra) {
  if (cond) { pass++; console.log("  ✓ " + name); }
  else { fail++; console.log("  ✗ " + name + (extra ? "  → " + extra : "")); }
}

console.log("\n[1] 时间格式化");
check("0 秒", api.fmtTime(0) === "0:00", api.fmtTime(0));
check("65 秒", api.fmtTime(65) === "1:05", api.fmtTime(65));
check("3661 秒", api.fmtTime(3661) === "1:01:01", api.fmtTime(3661));

console.log("\n[2] 文件名清洗");
const dirty = api.sanitizeName('艾尔登法环：指纹石盾/获取*详解?');
check("去掉非法字符", !/[\\/:*?"<>|]/.test(dirty), dirty);
check("保留中文", dirty.includes("指纹石盾"), dirty);

console.log("\n[3] 段落合并");
const merged = api.mergeSegments([
  { start: 0, end: 2, text: "先往前走" },
  { start: 2, end: 4, text: "然后左转" },
  { start: 30, end: 32, text: "到门口了" },
]);
check("停顿处切开", merged.length === 2, JSON.stringify(merged));
check("索引连续", merged.every((s, i) => s.i === i));

console.log("\n[4] 纯文本按时间分配");
const segs = api.splitPlainText("第一句。第二句。第三句。", 30);
check("切成 3 段", segs.length === 3, String(segs.length));
check("最后一段到 30s", Math.abs(segs[2].end - 30) < 0.5, String(segs[2].end));
check("时间不重叠", segs[1].start >= segs[0].end - 1e-6);

console.log("\n[5] 画面描述清洗");
const cleaned = api.cleanDesc("画面左上角有“猫姐游戏 bilibili”的水印，角色站在屋顶上。");
check("去掉水印", !/bilibili|水印/i.test(cleaned), cleaned);
check("保留正文", cleaned.includes("屋顶"), cleaned);

console.log("\n[6] JSON 提取");
check("带代码块", api.extractJson('```json\n{"a":1}\n```').a === 1);
check("前后有废话", api.extractJson('好的：{"a":2} 完毕').a === 2);

console.log("\n[7] 结构化规整（脏输出容错）");
const transcripts = [
  { i: 0, start: 0, end: 5, text: "出发" },
  { i: 1, start: 5, end: 10, text: "左转" },
  { i: 2, start: 10, end: 15, text: "跳下去" },
  { i: 3, start: 15, end: 20, text: "拿盾" },
];
const frames = [
  { id: "0000", t: 2, score: 10, dataUrl: "data:0" },
  { id: "0001", t: 7, score: 30, dataUrl: "data:1" },
  { id: "0002", t: 12, score: 20, dataUrl: "data:2" },
  { id: "0003", t: 17, score: 25, dataUrl: "data:3" },
];
const sb = api.normalize([
  {
    title: "第一章", summary: "测试",
    steps: [
      { seg: 0, text: "先出发", bullets: ["a"], caption: "出发画面", figure: "F0000" },
      { seg: 99, text: "应被丢弃", bullets: [], caption: "", figure: null },
      { seg: 2, text: "跳下去", bullets: [], caption: "跳跃", figure: "F9999" },
      { seg: 3, text: "拿盾", bullets: [], caption: "拿盾", figure: "F0003" },
    ],
  },
], transcripts, frames, 20);

const steps = sb.chapters[0].steps;
check("丢弃不存在的 seg", !steps.some((s) => s.seg === 99));
check("步骤数 3", steps.length === 3, String(steps.length));
check("每步都有配图", steps.every((s) => s.figureObj), JSON.stringify(steps.map((s) => s.figureObj && s.figureObj.id)));
check("无效 figure 已回退", steps[1].figureObj.id !== "F9999");
check("配图时间在窗口内", steps.every((s) => s.figureObj.t >= s.start - 3 && s.figureObj.t <= s.end + 3));
check("时间窗不重叠", steps[0].end <= steps[1].start + 1e-6 && steps[1].end <= steps[2].start + 1e-6,
  JSON.stringify(steps.map((s) => [s.start, s.end])));
check("图注保留", steps[0].caption === "出发画面");

console.log("\n[8] 成品 HTML");
const page = api.buildGuideHtml("测试视频", sb, { source: "a.mp4", url: "", duration: 20, lede: "" });
check("有标题", page.includes("测试视频"));
check("有图注编号", page.includes("图 1"));
check("有视频时间戳", page.includes("0:02") || page.includes("0:00"));
check("图片内嵌为 data URI", page.includes('src="data:'));
check("无残留占位符", !page.includes("%%"));
check("有目录锚点", page.includes('href="#c1"'));
check("结构完整", page.startsWith("<!DOCTYPE html>") && page.trim().endsWith("</html>"));

console.log(`\n结果：${pass} 通过 / ${fail} 失败`);
process.exit(fail ? 1 : 0);
