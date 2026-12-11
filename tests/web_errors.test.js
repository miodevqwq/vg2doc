// 错误提示：已解释过的错误不应再叠加「是不是跨域」的猜测
const fs = require("fs");
const path = require("path");

const htmlPath = process.env.VG2DOC_HTML || path.join(__dirname, "..", "web", "vg2doc.html");
const code = fs.readFileSync(htmlPath, "utf8").match(/<script>([\s\S]*?)<\/script>/)[1];

const stub = () => ({
  value: "", textContent: "", style: {}, checked: false, type: "", hidden: false,
  classList: { add() {}, remove() {}, contains: () => false },
  addEventListener() {}, removeEventListener() {}, appendChild() {},
  getContext: () => ({
    getImageData: () => ({ data: new Uint8ClampedArray(4) }),
    drawImage() {}, fillRect() {}, fillText() {}, set fillStyle(v) {}, set font(v) {},
  }),
  toDataURL: () => "", getBoundingClientRect: () => ({ width: 0, height: 0 }),
});
const els = {};
const api = new Function(
  "document", "window", "localStorage", "performance", "URL", "Blob", "File", "FormData", "fetch",
  "AudioContext", "OfflineAudioContext", "navigator", "location",
  code + "\n;return { explainFetchError, state };"
)(
  { getElementById: (id) => (els[id] = els[id] || stub()), querySelector: () => null, querySelectorAll: () => [], createElement: () => stub(), body: stub() },
  { open: () => null },
  { getItem: () => null, setItem() {} },
  { now: () => 0 },
  { createObjectURL: () => "", revokeObjectURL() {} },
  function () {}, function () {}, function () {},
  async () => { throw new Error("no net"); },
  function () {}, function () {},
  { userAgent: "node" },
  { protocol: "https:", origin: "https://miodev.dns.army" }
);

let pass = 0, failed = 0;
const ck = (n, c, e) => { if (c) { pass++; console.log("  ✓ " + n); } else { failed++; console.log("  ✗ " + n + (e !== undefined ? "  → " + JSON.stringify(e) : "")); } };

console.log("\n[错误提示]");

// 1) CDN 直连失败：已经自带解释，不该再叠跨域猜测
const cdn = new Error("直连 CDN 失败（Failed to fetch）。B 站对同一链接有频率限制，等几十秒再点一次通常就好。");
cdn.explained = true;
const r1 = api.explainFetchError(cdn);
ck("CDN 失败不再叠加跨域括号", !/跨域|CORS|中转地址/.test(r1), r1);
ck("CDN 失败保留原文", /等几十秒再点一次/.test(r1), r1);

// 2) 模型接口的裸 Failed to fetch：仍要给出跨域提示
api.state.lastFetchUrl = "https://api.deepseek.com/chat/completions";
const r2 = api.explainFetchError(new Error("Failed to fetch"));
ck("模型接口失败仍提示跨域", /跨域|CORS/.test(r2), r2);

// 3) 本地地址 + https 页面：提示 Private Network Access
api.state.lastFetchUrl = "http://127.0.0.1:8080/v1/chat/completions";
const r3 = api.explainFetchError(new Error("Failed to fetch"));
ck("公网页面调本地地址 → 提示 Private Network Access",
   /Allow-Private-Network/.test(r3), r3);

// 4) 非网络错误原样返回
const r4 = api.explainFetchError(new Error("HTTP 401 Unauthorized"));
ck("非网络错误原样返回", r4 === "HTTP 401 Unauthorized", r4);

console.log(`\n结果：${pass} 通过 / ${failed} 失败`);
process.exit(failed ? 1 : 0);
