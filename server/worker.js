/**
 * vg2doc · B 站直链代理（Cloudflare Worker，免费额度即可）
 *
 * 为什么需要它：B 站的 playurl 接口强制校验 Referer 必须是 *.bilibili.com，
 * 浏览器无法伪造 Referer，这一步过不去。
 * 但它只返回 2KB 的 JSON —— 而视频字节在 CDN 上，且 CDN 允许跨域（ACAO: *）。
 * 所以这个 Worker 只做「带 Referer 调两个小接口」，返回直链 JSON；
 * 视频流由浏览器直接从 CDN 拉，Worker 不中转、不耗流量。
 * 一次生成 ≈ 2 个请求，免费额度 10 万/天完全够用。
 *
 * 部署：
 *   1. https://workers.cloudflare.com/ → Create Worker
 *   2. 粘贴本文件 → Deploy
 *   3. 把 https://xxx.workers.dev 填进网页版的「解析服务地址」，类型选「B 站直连」
 *
 * 接口：GET /?url=<b23.tv 或 www.bilibili.com/video/BV... 链接>
 *       → { code, title, duration, cid, bvid, url }
 */

const UA =
  "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 " +
  "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36";

const CORS = {
  "Access-Control-Allow-Origin": "*",
  "Access-Control-Allow-Headers": "*",
  "Access-Control-Allow-Methods": "GET, OPTIONS",
};

const BILI_HEADERS = {
  Referer: "https://www.bilibili.com/",
  "User-Agent": UA,
  Accept: "application/json",
};

// 机房 IP（Cloudflare 就是）直接调 api.bilibili.com 会被 412，
// 必须先领一对 buvid3/buvid4 当 Cookie。模块级缓存，每个 isolate 领一次。
let _cookie = "";
async function biliHeaders() {
  if (!_cookie) {
    try {
      const r = await fetch("https://api.bilibili.com/x/frontend/finger/spi", {
        headers: BILI_HEADERS,
      });
      const d = await r.json();
      if (d.code === 0 && d.data) {
        _cookie = `buvid3=${d.data.b_3}; buvid4=${d.data.b_4}`;
      }
    } catch (e) {
      _cookie = "";
    }
  }
  return _cookie ? { ...BILI_HEADERS, Cookie: _cookie } : BILI_HEADERS;
}

function json(obj, status = 200) {
  return new Response(JSON.stringify(obj), {
    status,
    headers: { "Content-Type": "application/json; charset=utf-8", ...CORS },
  });
}

function findBvid(text) {
  const m = /(BV[0-9A-Za-z]{10})/.exec(text || "");
  return m ? m[1] : "";
}

export default {
  async fetch(request) {
    const url = new URL(request.url);

    if (request.method === "OPTIONS") {
      return new Response(null, { status: 204, headers: CORS });
    }
    if (url.pathname === "/health") {
      return json({ ok: true, service: "vg2doc-bili-proxy" });
    }

    const page = (url.searchParams.get("url") || "").trim();
    if (!/^https?:\/\//i.test(page)) {
      return json({ code: -1, error: "缺少 url 参数" }, 400);
    }

    // 1) 短链先跟跳转，拿到真正的视频页
    let finalUrl = page;
    let html = "";
    try {
      const resp = await fetch(page, {
        headers: await biliHeaders(),
        redirect: "follow",
        cf: { cacheTtl: 60 },
      });
      finalUrl = resp.url || page;
      if (!findBvid(finalUrl)) {
        html = await resp.text();           // b23.tv 有时只在页面里给链接
      }
    } catch (e) {
      return json({ code: -1, error: "打开链接失败：" + String(e) }, 502);
    }

    const bvid = findBvid(finalUrl) || findBvid(html);
    if (!bvid) {
      return json({ code: -1, error: "没能从链接里认出 BV 号：" + finalUrl }, 400);
    }

    // 2) view：拿 cid / 标题 / 时长
    let cid = "";
    let title = "";
    let duration = 0;
    try {
      const r = await fetch(
        `https://api.bilibili.com/x/web-interface/view?bvid=${bvid}`,
        { headers: await biliHeaders(), cf: { cacheTtl: 60 } }
      );
      const d = await r.json();
      if (d.code !== 0) return json({ code: d.code, error: "view 接口失败：" + d.message }, 502);
      cid = String(d.data.cid);
      title = d.data.title;
      duration = d.data.duration;
    } catch (e) {
      return json({ code: -1, error: "view 接口异常：" + String(e) }, 502);
    }

    // 3) playurl：qn=64 → 720p；platform=html5 + fnval=1 → 单文件 MP4（H.264）
    let direct = "";
    try {
      const r = await fetch(
        "https://api.bilibili.com/x/player/playurl" +
          `?bvid=${bvid}&cid=${cid}&qn=64&fnval=1&platform=html5&high_quality=1`,
        { headers: await biliHeaders(), cf: { cacheTtl: 30 } }
      );
      const d = await r.json();
      if (d.code !== 0) return json({ code: d.code, error: "playurl 失败：" + d.message }, 502);
      const durl = d.data && d.data.durl;
      if (!durl || !durl.length) {
        return json({ code: -1, error: "没有拿到直链（可能需要登录或视频受限）" }, 502);
      }
      direct = durl[0].url;
    } catch (e) {
      return json({ code: -1, error: "playurl 异常：" + String(e) }, 502);
    }

    return json({ code: 0, bvid, cid, title, duration, url: direct });
  },
};
