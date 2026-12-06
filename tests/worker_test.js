/* 在 Node 里直接跑 Cloudflare Worker 的逻辑（Node 22 有 fetch/Request/Response）。
   这样用户部署前就能确认代码是对的。 */
const fs = require("fs");
const os = require("os");
const path = require("path");
const { pathToFileURL } = require("url");

const SRC = path.join(__dirname, "..", "server", "worker.js");

(async () => {
  // 需要 .mjs 才能按 ESM 解析 export default
  const tmp = path.join(os.tmpdir(), "vg2doc_worker_test.mjs");
  fs.copyFileSync(SRC, tmp);
  const mod = await import(pathToFileURL(tmp).href);
  const worker = mod.default;

  let pass = 0, fail = 0;
  const check = (n, c, x) => {
    if (c) { pass++; console.log("  ✓ " + n); }
    else { fail++; console.log("  ✗ " + n + (x !== undefined ? "  → " + JSON.stringify(x).slice(0, 220) : "")); }
  };

  async function call(qs, method = "GET") {
    const req = new Request("https://demo.workers.dev/" + qs, { method });
    const resp = await worker.fetch(req, {}, {});
    const text = await resp.text();
    let body = null;
    try { body = JSON.parse(text); } catch (e) { body = text.slice(0, 120); }
    return { status: resp.status, cors: resp.headers.get("access-control-allow-origin"), body };
  }

  console.log("\n[1] OPTIONS 预检");
  const opt = await call("?url=x", "OPTIONS");
  check("204", opt.status === 204, opt.status);
  check("允许跨域", opt.cors === "*", opt.cors);

  console.log("\n[2] /health");
  const h = await call("health");
  check("ok", h.body && h.body.ok === true, h.body);

  console.log("\n[3] 参数校验");
  const bad = await call("?url=" + encodeURIComponent("不是链接"));
  check("拒绝非法 url", bad.status === 400, bad.status);

  console.log("\n[4] 完整 BV 链接");
  const full = await call("?url=" + encodeURIComponent("https://www.bilibili.com/video/BV1Hb42177qc"));
  check("code=0", full.body && full.body.code === 0, full.body);
  check("拿到标题", /指纹石盾/.test((full.body && full.body.title) || ""), full.body && full.body.title);
  check("拿到 cid", !!(full.body && full.body.cid), full.body && full.body.cid);
  check("拿到直链", !!(full.body && full.body.url), (full.body && full.body.url || "").slice(0, 60));
  if (full.body && full.body.url) {
    const host = full.body.url.split("/")[2];
    check("直链是 B 站 CDN", /bilivideo\.com$/.test(host), host);
  }

  console.log("\n[5] b23.tv 短链（跟跳转）");
  const short = await call("?url=" + encodeURIComponent("https://b23.tv/okfdhlb"));
  check("code=0", short.body && short.body.code === 0, short.body);
  check("认出同一个 BV", (short.body && short.body.bvid) === "BV1Hb42177qc", short.body && short.body.bvid);

  console.log(`\n结果：${pass} 通过 / ${fail} 失败`);
  if (fail === 0) console.log("→ Worker 逻辑没问题，可以按步骤部署。");
  process.exit(fail ? 1 : 0);
})().catch((e) => { console.error("异常：", e); process.exit(1); });
