// 一次成文（图文同模型）的构造逻辑测试，不联网
const fs = require("fs");
const path = require("path");

const htmlPath = process.env.VG2DOC_HTML || path.join(__dirname, "..", "web", "vg2doc.html");
const code = fs.readFileSync(htmlPath, "utf8").match(/<script>([\s\S]*?)<\/script>/)[1];

const ctxStub = {
  getImageData: () => ({ data: new Uint8ClampedArray(4) }),
  drawImage() {}, fillRect() {}, fillText() {},
  set fillStyle(v) {}, set font(v) {},
};
function el(id) {
  return {
    id, value: "", textContent: "", scrollTop: 0, hidden: false, disabled: false,
    src: "", srcdoc: "", checked: false, width: 0, height: 0, style: {}, type: "",
    classList: { add() {}, remove() {}, contains: () => false },
    addEventListener() {}, removeEventListener() {}, appendChild() {}, click() {},
    remove() {}, scrollIntoView() {}, querySelector: () => null, querySelectorAll: () => [],
    getContext: () => ctxStub, toDataURL: () => "data:image/jpeg;base64,AA",
    getBoundingClientRect: () => ({ width: 0, height: 0 }),
  };
}
const els = {};
const documentStub = {
  getElementById: (id) => (els[id] = els[id] || el(id)),
  querySelector: () => null, querySelectorAll: () => [],
  createElement: () => el(), body: el(),
};
const storage = { _d: {}, getItem(k) { return this._d[k] ?? null; }, setItem(k, v) { this._d[k] = String(v); } };

let captured = null;
const fakeFetch = async (url, init) => {
  captured = { url, body: JSON.parse(init.body) };
  return {
    ok: true, status: 200,
    headers: { get: () => "application/json" },
    json: async () => ({
      choices: [{ finish_reason: "stop", message: { content: '{"chapters":[]}' } }],
    }),
    text: async () => "",
  };
};

const api = new Function(
  "document", "window", "localStorage", "performance", "URL", "Blob", "File", "FormData", "fetch",
  "AudioContext", "OfflineAudioContext", "navigator", "location",
  code + "\n;return { canOnePass, callLlmWithImages, cfg, buildUserPrompt, fmtTime };"
)(
  documentStub, { open: () => null }, storage, { now: () => 0 },
  { createObjectURL: () => "x", revokeObjectURL() {} },
  function Blob() {}, function File() {}, function FormData() {},
  fakeFetch,
  function AudioContext() {}, function OfflineAudioContext() {},
  { userAgent: "node" }, { protocol: "file:", origin: "null" }
);

let pass = 0, failed = 0;
const ck = (name, cond, extra) => {
  if (cond) { pass++; console.log("  ✓ " + name); }
  else { failed++; console.log("  ✗ " + name + (extra !== undefined ? "  → " + JSON.stringify(extra) : "")); }
};

// 统一设置配置
function setCfg(o) {
  const d = {
    apiKey: "sk-test", apiUrl: "https://api.deepseek.com",
    llmModel: "deepseek-flash", visModel: "deepseek-flash",
    llmUrl: "", visUrl: "", llmKey: "", visKey: "",
    thinkOutline: true, onePass: true,
  };
  Object.assign(d, o);
  for (const [k, v] of Object.entries(d)) {
    const e = documentStub.getElementById(k);
    if (k === "thinkOutline" || k === "onePass") e.checked = !!v;
    else e.value = v;
  }
}

console.log("\n[A] canOnePass 判定");
setCfg({});
ck("同模型同接口 → 可合并", api.canOnePass() === true);

setCfg({ visModel: "qwen3-vl" });
ck("视觉模型不同 → 不合并", api.canOnePass() === false);

setCfg({ visUrl: "http://127.0.0.1:8080/v1" });
ck("视觉接口不同 → 不合并", api.canOnePass() === false);

setCfg({ visKey: "sk-other" });
ck("视觉 key 不同 → 不合并", api.canOnePass() === false);

setCfg({ onePass: false });
ck("用户关掉开关 → 不合并", api.canOnePass() === false);

async function main() {
console.log("\n[B] 请求体：图文交错");
setCfg({});
const imgs = [
  { id: "0003", t: 52, dataUrl: "data:image/jpeg;base64,AAA" },
  { id: "0007", t: 96, dataUrl: "data:image/jpeg;base64,BBB" },
];
await api.callLlmWithImages("这里是解说稿", imgs);
const content = captured.body.messages[1].content;
ck("content 是数组", Array.isArray(content));
ck("首项是文本（解说稿）", content[0].type === "text" && content[0].text.includes("这里是解说稿"));
const imgsInBody = content.filter((c) => c.type === "image_url");
ck("两张图都带上了", imgsInBody.length === 2, imgsInBody.length);
ck("图片用 data URL 原样传", imgsInBody[0].image_url.url.startsWith("data:image/jpeg"));
ck("没有传 detail 字段（会降采样）", imgsInBody.every((c) => !("detail" in c.image_url)));
const labels = content.filter((c) => c.type === "text").map((c) => c.text);
ck("每张图前都有 [Fxxxx] 帧号标签", labels.some((t) => /\[F0003\]/.test(t)) && labels.some((t) => /\[F0007\]/.test(t)), labels);
ck("帧号与图片一一对应（标签紧跟其后）",
   content[1].type === "text" && /F0003/.test(content[1].text) &&
   content[2].type === "image_url" &&
   content[3].type === "text" && /F0007/.test(content[3].text) &&
   content[4].type === "image_url");

console.log("\n[C] 提示词：说明图是原图、caption 要对着图写");
const p = api.buildUserPrompt("测试", 100, "解说", "", 8, false, true);
ck("提示已附图", /附了这一段候选截图的\*\*原图\*\*/.test(p), p.slice(0, 120));
ck("要求每步都必须给 figure（不许偷懒 null）", /每个步骤都必须给 figure/.test(p) && /不要偷懒填 null/.test(p));
ck("要求每步都给 caption 且描述选中的图", /每个步骤都必须给 caption/.test(p) && /真实可见的东西/.test(p));
ck("禁止 caption 照抄步骤正文", /caption 绝对不能照抄步骤正文/.test(p));
ck("禁止多步共用同一张图", /不要多个步骤共用同一张图/.test(p));
const p2 = api.buildUserPrompt("测试", 100, "解说", "", 8, false, false);
ck("两段式提示不含附图说明", !/附了这一段候选截图/.test(p2));

console.log("\n[D] 一次成文用的仍是同一套 JSON 结构");
ck("response_format=json_object", captured.body.response_format && captured.body.response_format.type === "json_object");
ck("使用成文模型", captured.body.model === "deepseek-flash");
ck("思考模式按勾选下发", captured.body.thinking && captured.body.thinking.type === "enabled", captured.body.thinking);
ck("开思考时 max_tokens 给足（≥20000）", captured.body.max_tokens >= 20000, captured.body.max_tokens);

console.log(`\n结果：${pass} 通过 / ${failed} 失败`);
process.exit(failed ? 1 : 0);
}

main().catch((e) => { console.error(e); process.exit(1); });
