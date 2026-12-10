"""vg2doc 视频解析服务：把 B 站链接换成一条可直接播放的直链。

设计原则：**服务器只做「取直链」这一件事，永远不转发视频字节。**

    GET /            → 网页版（静态）
    GET /health      → 健康检查
    GET /bili?url=.. → {"code":0,"bvid","cid","title","duration","url"}
                       url 是 B 站 CDN 的直链，由浏览器自己下载

为什么不能少这一步：B 站 playurl 接口强制校验 Referer 必须是 *.bilibili.com，
浏览器伪造不了；而 B 站 CDN 是允许跨域的，所以只要拿到直链，浏览器就能自己拉流。

为什么故意不提供转发接口：这个服务会开在公网给别人用，
任何「服务器帮忙下载/中转视频」的接口都会变成带宽炸弹。这里不实现，
连开关都不留——想加也加不回来。

依赖：纯标准库（Python 3.8+），不需要装任何第三方包。

用法：
    python3 server/resolve.py --port 80 --static-dir ./web
"""

from __future__ import annotations

import argparse
import json
import os
import re
import secrets
import ssl
import sys
import threading
import time
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36")

BILI_HEADERS = {
    "Referer": "https://www.bilibili.com/",
    "User-Agent": UA,
    "Accept": "application/json, text/plain, */*",
    "Origin": "https://www.bilibili.com",
}

# 元数据缓存（标题/时长/cid）。注意：**直链不缓存**——
# B 站 CDN 对同一个签名 URL 有频率限制，复用旧链接会 403。
_META: dict[str, tuple[float, dict]] = {}
_META_TTL = 600
_META_LOCK = threading.Lock()

_BUVID = {"cookie": ""}
_BUVID_LOCK = threading.Lock()


def log(msg: str) -> None:
    print(msg, flush=True)


# ---------- 访问控制 ----------
# 思路：先过一道简单人机题换一张 1 小时的票，/bili 只认票。
# 这样「直接开个 URL 刷接口」就不行了，必须走完整流程；再叠加按 IP 限流。
# 真正的强验证（Turnstile / hCaptcha）需要第三方密钥，这里刻意不引入。
_RATE: dict[str, list[float]] = {}
_RATE_LOCK = threading.Lock()

_TOKENS: dict[str, float] = {}                       # token -> 过期时间戳
_CHALLENGES: dict[str, tuple[str, float]] = {}       # id -> (答案, 过期时间戳)
_CTX_LOCK = threading.Lock()
TOKEN_TTL = 3600                                     # 票有效期 1 小时
CHALLENGE_TTL = 180                                  # 挑战 3 分钟内有效，且一次性


def _rate_ok(ip: str, limit: int, window: float = 60.0) -> bool:
    if limit <= 0:
        return True
    now = time.time()
    with _RATE_LOCK:
        hits = _RATE.setdefault(ip, [])
        while hits and now - hits[0] > window:
            hits.pop(0)
        if len(hits) >= limit:
            return False
        hits.append(now)
        return True


# ---------- 图形验证码（纯标准库生成 PNG，不依赖 Pillow）----------
# 5x7 点阵字模，只覆盖用得到的字符
_FONT: dict[str, tuple[str, ...]] = {
    "0": ("01110", "10001", "10011", "10101", "11001", "10001", "01110"),
    "1": ("00100", "01100", "00100", "00100", "00100", "00100", "01110"),
    "2": ("01110", "10001", "00001", "00010", "00100", "01000", "11111"),
    "3": ("11111", "00010", "00100", "00010", "00001", "10001", "01110"),
    "4": ("00010", "00110", "01010", "10010", "11111", "00010", "00010"),
    "5": ("11111", "10000", "11110", "00001", "00001", "10001", "01110"),
    "6": ("00110", "01000", "10000", "11110", "10001", "10001", "01110"),
    "7": ("11111", "00001", "00010", "00100", "01000", "01000", "01000"),
    "8": ("01110", "10001", "10001", "01110", "10001", "10001", "01110"),
    "9": ("01110", "10001", "10001", "01111", "00001", "00010", "01100"),
    "+": ("00000", "00100", "00100", "11111", "00100", "00100", "00000"),
    "-": ("00000", "00000", "00000", "11111", "00000", "00000", "00000"),
}


def _png_bytes(w: int, h: int, rows: list[bytearray]) -> bytes:
    """最小 PNG 编码器（8 位真彩色，无滤波）。"""
    import struct
    import zlib

    raw = b"".join(b"\x00" + bytes(r) for r in rows)

    def chunk(tag: bytes, data: bytes) -> bytes:
        return (struct.pack(">I", len(data)) + tag + data
                + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF))

    return (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0))
        + chunk(b"IDAT", zlib.compress(raw, 6))
        + chunk(b"IEND", b"")
    )


def _render_captcha(expr: str) -> bytes:
    """把算式渲染成一张带干扰的 PNG，让人能读、让脚本不好读。

    绘制顺序很重要：干扰先画、文字最后画。反过来文字会被噪点糊掉，
    人看着难受，OCR 反而照样能认。
    """
    import random

    scale = 7                     # 每个点阵像素放大倍数
    gw, gh = 5 * scale, 7 * scale  # 单字符尺寸
    pad_x, pad_y = 16, 14
    gap = 10
    w = pad_x * 2 + len(expr) * gw + (len(expr) - 1) * gap
    h = pad_y * 2 + gh

    bg = random.randint(238, 252)
    rows = [bytearray([bg, bg, bg] * w) for _ in range(h)]

    def put(x: int, y: int, rgb: tuple[int, int, int]) -> None:
        if 0 <= x < w and 0 <= y < h:
            i = x * 3
            rows[y][i:i + 3] = bytes(rgb)

    # 1) 背景噪点
    for _ in range(140):
        v = random.randint(205, 232)
        put(random.randint(0, w - 1), random.randint(0, h - 1), (v, v, v))

    # 2) 干扰线（浅色，画在文字下面）
    for _ in range(3):
        x1, y1 = random.randint(0, w - 1), random.randint(0, h - 1)
        x2, y2 = random.randint(0, w - 1), random.randint(0, h - 1)
        c = (random.randint(178, 205),) * 3
        steps = max(abs(x2 - x1), abs(y2 - y1)) or 1
        for s in range(steps + 1):
            put(x1 + (x2 - x1) * s // steps, y1 + (y2 - y1) * s // steps, c)

    # 3) 文字画在最上层：位置抖动 + 深浅抖动
    x = pad_x
    for ch in expr:
        glyph = _FONT.get(ch)
        if glyph:
            dark = random.randint(10, 45)
            color = (dark, dark + random.randint(0, 20), dark + random.randint(10, 45))
            oy = pad_y + random.randint(-2, 2)
            ox = x + random.randint(-1, 1)
            for gy, line in enumerate(glyph):
                for gx, bit in enumerate(line):
                    if bit != "1":
                        continue
                    for dy in range(scale):
                        for dx in range(scale):
                            put(ox + gx * scale + dx, oy + gy * scale + dy, color)
        x += gw + gap

    return _png_bytes(w, h, rows)


def _captcha_data_url(expr: str) -> str:
    import base64

    return "data:image/png;base64," + base64.b64encode(_render_captcha(expr)).decode("ascii")


def _new_challenge(debug: bool = False) -> dict:
    import random

    a, b = random.randint(11, 89), random.randint(11, 89)
    if random.random() < 0.5:
        expr, answer = f"{a}+{b}", str(a + b)
    else:
        hi, lo = max(a, b), min(a, b)
        expr, answer = f"{hi}-{lo}", str(hi - lo)
    cid = secrets.token_urlsafe(12)
    now = time.time()
    with _CTX_LOCK:
        for k, (_, exp) in list(_CHALLENGES.items()):
            if exp < now:
                _CHALLENGES.pop(k, None)
        _CHALLENGES[cid] = (answer, now + CHALLENGE_TTL)
    out = {
        "id": cid,
        "image": _captcha_data_url(expr),
        "expires_in": CHALLENGE_TTL,
    }
    if debug:                      # 仅本地自动化测试：把答案也带出来，公网绝不能开
        out["answer"] = answer
    return out


def _check_challenge(cid: str, answer: str) -> bool:
    """校验并作废挑战（一次性）。"""
    with _CTX_LOCK:
        item = _CHALLENGES.pop(cid, None)
    if not item:
        return False
    right, exp = item
    if time.time() > exp:
        return False
    return str(answer).strip() == right


def _issue_token() -> dict:
    tok = secrets.token_urlsafe(24)
    exp = time.time() + TOKEN_TTL
    with _CTX_LOCK:
        for k, v in list(_TOKENS.items()):
            if v < time.time():
                _TOKENS.pop(k, None)
        _TOKENS[tok] = exp
    return {"token": tok, "expires_in": TOKEN_TTL}


def _token_ok(value: str) -> bool:
    if not value:
        return False
    with _CTX_LOCK:
        exp = _TOKENS.get(value)
    return bool(exp and exp > time.time())


class BiliError(Exception):
    def __init__(self, msg: str, status: int = 502):
        super().__init__(msg)
        self.status = status


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """不跟 3xx：b23.tv 的 Location 就够了，跟进去只会撞上 WAF 的 412。"""

    def redirect_request(self, req, fp, code, msg, headers, newurl):  # noqa: D401
        return None


_opener = urllib.request.build_opener(_NoRedirect)


def _headers() -> dict:
    return dict(BILI_HEADERS, **({"Cookie": _BUVID["cookie"]} if _BUVID["cookie"] else {}))


def _get(url: str, *, follow: bool = True, timeout: int = 20) -> bytes:
    req = urllib.request.Request(url, headers=_headers())
    opener = urllib.request.urlopen if follow else _opener.open
    with opener(req, timeout=timeout) as r:
        return r.read()


def _ensure_buvid() -> None:
    """机房 IP 不带 buvid3 会被 412，先领一对再请求。"""
    with _BUVID_LOCK:
        if _BUVID["cookie"]:
            return
        try:
            d = json.loads(_get("https://api.bilibili.com/x/frontend/finger/spi"))
            _BUVID["cookie"] = f"buvid3={d['data']['b_3']}; buvid4={d['data']['b_4']}"
            log("已获取 buvid3/buvid4")
        except Exception as exc:
            log(f"取 buvid 失败（继续尝试）：{exc}")


def _json_get(url: str) -> dict:
    raw = _get(url)
    try:
        return json.loads(raw)
    except Exception:
        head = raw[:120].decode("utf-8", "replace")
        raise BiliError(f"B 站返回的不是 JSON（可能被风控）：{head}")


def _bvid_from(page: str) -> tuple[str, str]:
    """从链接或它的 302 Location 里认出 BV 号，全程不碰 bilibili 的 HTML 页面。

    返回 (bvid, 最终链接)，最终链接用于取分P参数（b23.tv 短链会把它藏在 Location 里）。
    """
    m = re.search(r"BV[0-9A-Za-z]{10}", page)
    if m:
        return m.group(0), page
    try:
        _get(page, follow=False, timeout=15)
        raise BiliError("链接没有跳转到视频页")
    except urllib.error.HTTPError as exc:
        if exc.code in (301, 302, 303, 307, 308):
            loc = exc.headers.get("Location", "") or ""
            m = re.search(r"BV[0-9A-Za-z]{10}", loc)
            if m:
                return m.group(0), loc
            raise BiliError(f"跳转目标里没有 BV 号：{loc[:120]}")
        raise BiliError(f"打开链接失败：HTTP {exc.code}")
    except BiliError:
        raise
    except Exception as exc:
        raise BiliError(f"打开链接失败：{exc}")


def _page_no_from(page: str) -> int:
    """取出分P序号：?p=3 / &p=3 / ?page=3，缺省为 1。"""
    try:
        qs = parse_qs(urlparse(page).query)
    except Exception:
        return 1
    for key in ("p", "page"):
        vals = qs.get(key) or []
        if vals:
            try:
                n = int(str(vals[0]).strip())
                return n if n >= 1 else 1
            except (TypeError, ValueError):
                pass
    return 1


def bili_resolve(page: str, fresh: bool = False) -> dict:
    """贴一个 B 站链接，返回 {code,bvid,cid,title,duration,url}。

    支持分P：链接带 ?p=N 就取第 N P，否则取 P1。
    url 每次重新签名；标题/时长/cid 才缓存（缓存键是 bvid:pN，不能只用 bvid，
    否则同一个视频的不同 P 会互相污染）。
    """
    _ensure_buvid()
    bvid, final_page = _bvid_from(page)
    pno = _page_no_from(page) if "?" in page else 1
    # 短链把参数藏在跳转目标里，这里补一次
    if pno == 1 and final_page != page:
        pno = _page_no_from(final_page)
    cache_key = f"{bvid}:p{pno}"

    now = time.time()
    meta = None
    with _META_LOCK:
        hit = _META.get(cache_key)
        if hit and not fresh and now - hit[0] < _META_TTL:
            meta = hit[1]

    if meta is None:
        cid, title, duration, part_title = "", "", 0, ""
        pages: list = []
        try:
            view = _json_get(f"https://api.bilibili.com/x/web-interface/view?bvid={bvid}")
            if view.get("code") == 0:
                data = view["data"]
                title = data.get("title", "")
                pages = data.get("pages") or []
                if pages:
                    idx = min(max(pno, 1), len(pages)) - 1
                    pg = pages[idx]
                    cid = str(pg.get("cid"))
                    duration = pg.get("duration", 0)
                    part_title = str(pg.get("part") or "")
                else:                     # 单P：直接用顶层字段
                    cid = str(data.get("cid") or "")
                    duration = data.get("duration", 0)
            else:
                log(f"view 返回 {view.get('code')}，改用 pagelist")
        except BiliError as exc:
            log(f"view 失败（{exc}），改用 pagelist")

        if not cid:                      # 机房 IP 上 view 有时被风控
            pl = _json_get(f"https://api.bilibili.com/x/player/pagelist?bvid={bvid}")
            if pl.get("code") != 0 or not pl.get("data"):
                raise BiliError(f"pagelist 也失败：{pl.get('message')}")
            pages = pl["data"]
            idx = min(max(pno, 1), len(pages)) - 1
            pg = pages[idx]
            cid = str(pg["cid"])
            duration = pg.get("duration", 0)
            part_title = str(pg.get("part") or "")
            title = title or part_title.replace(".mp4", "")

        total = len(pages)
        if pno > total and total:
            raise BiliError(f"这个视频只有 {total} 个分P，没有 P{pno}")

        # 多P时把分P名拼进标题，否则下载出来的文件名全都一样。
        # 但分P名常常就是视频标题本身（或它的截断），这时拼上去只会重复，跳过。
        display = title
        if total > 1:
            pt = part_title.strip()
            redundant = (not pt) or pt == title or pt in title or title in pt
            display = title if redundant else f"{title} · P{pno} {pt}"

        meta = {
            "bvid": bvid, "cid": cid, "title": display, "duration": duration,
            "page": pno, "pages": total,
        }
        with _META_LOCK:
            _META[cache_key] = (now, meta)

    # qn=64 → 720p；platform=html5 + fnval=1 → 单文件 MP4（H.264，浏览器能解）
    play = _json_get(
        "https://api.bilibili.com/x/player/playurl"
        f"?bvid={bvid}&cid={meta['cid']}&qn=64&fnval=1&platform=html5&high_quality=1"
    )
    if play.get("code") != 0:
        raise BiliError(f"playurl 失败：{play.get('message')}")
    durl = (play.get("data") or {}).get("durl") or []
    if not durl:
        raise BiliError("没有拿到直链（可能需要登录或视频受限）")

    return {
        "code": 0,
        "bvid": bvid,
        "cid": meta["cid"],
        "title": meta["title"],
        "duration": meta["duration"],
        "page": meta.get("page", 1),
        "pages": meta.get("pages", 1),
        "url": durl[0]["url"],
    }


class Handler(BaseHTTPRequestHandler):
    server_version = "vg2doc-bili/2.0"
    protocol_version = "HTTP/1.1"
    # 连接级超时。不设的话，外网扫描器留下的半开连接会一直占着线程，
    # 攒够就把 accept 队列（backlog 128）塞满，新请求全部超时——
    # 线上真的这样死过一次：进程活着、80 还能通，443 直接排队排死。
    timeout = 20
    static_dir: str = ""
    no_auth: bool = False
    rate_limit: int = 40
    acme_dir: str = ""      # ACME 挑战文件目录（Let's Encrypt 签发/续期用）
    captcha_debug: bool = False  # 把答案带进 JSON，仅本地自动化测试用

    def _bearer(self) -> str:
        raw = self.headers.get("Authorization") or ""
        if raw.lower().startswith("bearer "):
            return raw[7:].strip()
        qs = parse_qs(urlparse(self.path).query)
        return (qs.get("token") or [""])[0].strip()

    # ---------- 基础 ----------
    def _cors(self) -> None:
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Headers", "Content-Type, Authorization")
        self.send_header("Access-Control-Allow-Methods", "GET, OPTIONS")

    def _json(self, code: int, obj: dict) -> None:
        raw = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(raw)))
        self._cors()
        self.end_headers()
        self.wfile.write(raw)

    def do_OPTIONS(self) -> None:  # noqa: N802
        self.send_response(204)
        self._cors()
        self.send_header("Content-Length", "0")
        self.end_headers()

    def do_HEAD(self) -> None:  # noqa: N802
        self.send_response(200 if self.path.split("?")[0] in ("/", "/health") else 404)
        self._cors()
        self.end_headers()

    # ---------- 路由 ----------
    def do_GET(self) -> None:  # noqa: N802
        path = self.path.split("?")[0]

        # Let's Encrypt HTTP-01 校验：把 /.well-known/acme-challenge/<token> 原样吐出来
        if path.startswith("/.well-known/acme-challenge/"):
            self._serve_acme(path.rsplit("/", 1)[-1])
            return

        if self.static_dir and path in ("/", "/index.html", "/vg2doc.html"):
            self._serve_static()
            return
        if path.startswith("/health"):
            self._json(200, {"ok": True, "service": "vg2doc-bili",
                             "static": bool(self.static_dir), "auth": not self.no_auth})
            return
        if path.startswith("/challenge"):
            ip = self.client_address[0]
            if not _rate_ok(ip, self.rate_limit):
                self._json(429, {"error": "请求太频繁，稍后再试"})
                return
            self._json(200, _new_challenge(self.captcha_debug))
            return
        if path.startswith("/bili"):
            self._bili()
            return
        self._json(404, {"error": "not found"})

    def do_POST(self) -> None:  # noqa: N802
        path = self.path.split("?")[0]
        if not path.startswith("/token"):
            self._json(404, {"error": "not found"})
            return
        ip = self.client_address[0]
        if not _rate_ok(ip, self.rate_limit):
            self._json(429, {"error": "请求太频繁，稍后再试"})
            return
        try:
            n = int(self.headers.get("Content-Length") or 0)
            body = json.loads(self.rfile.read(n) or b"{}")
        except Exception:
            self._json(400, {"error": "请求体不是合法 JSON"})
            return
        if not _check_challenge(str(body.get("id") or ""), str(body.get("answer") or "")):
            self._json(400, {"code": -1, "error": "验证答案不对或已过期"})
            return
        self._json(200, _issue_token())

    def _serve_acme(self, token: str) -> None:
        """响应 Let's Encrypt 的 HTTP-01 校验。

        certbot --webroot 会把文件写到 <webroot>/.well-known/acme-challenge/<token>，
        所以这里必须按这个标准布局去找，不能直接在 webroot 根下找。
        """
        if not self.acme_dir or not re.fullmatch(r"[A-Za-z0-9_\-]+", token or ""):
            self._json(404, {"error": "not found"})
            return
        base = Path(self.acme_dir)
        candidates = [
            base / ".well-known" / "acme-challenge" / token,   # 标准 webroot 布局
            base / token,                                      # 兼容直接平铺
        ]
        f = next((p for p in candidates if p.is_file()), None)
        if f is None:
            self._json(404, {"error": "not found"})
            return
        body = f.read_bytes()
        self.send_response(200)
        self.send_header("Content-Type", "application/octet-stream")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _serve_static(self) -> None:
        file = Path(self.static_dir) / "vg2doc.html"
        if not file.exists():
            self._json(404, {"error": "找不到网页文件"})
            return
        body = file.read_bytes()
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-cache")
        self._cors()
        self.end_headers()
        self.wfile.write(body)

    def _bili(self) -> None:
        qs = parse_qs(urlparse(self.path).query)
        page = (qs.get("url") or [""])[0].strip()
        fresh = (qs.get("fresh") or [""])[0] == "1"
        if not page.startswith(("http://", "https://")):
            self._json(400, {"code": -1, "error": "缺少 url 参数"})
            return

        ok = True
        why = ""
        if not self.no_auth:
            ok = _token_ok(self._bearer())
            why = "需要先通过人机验证（令牌缺失或已过期）"
        if not ok:
            log(f"拒绝 {self.client_address[0]}：{why}")
            self._json(401, {"code": -1, "error": why})
            return

        ip = self.client_address[0]
        if not _rate_ok(ip, self.rate_limit):
            self._json(429, {"code": -1, "error": f"请求太频繁（每分钟上限 {self.rate_limit} 次）"})
            return

        try:
            result = bili_resolve(page, fresh=fresh)
        except BiliError as exc:
            self._json(exc.status, {"code": -1, "error": str(exc)})
            return
        except Exception as exc:  # pragma: no cover
            self._json(500, {"code": -1, "error": f"{type(exc).__name__}: {exc}"})
            return
        self._json(200, result)

    def log_message(self, fmt: str, *args) -> None:
        if os.environ.get("VG2DOC_VERBOSE"):
            super().log_message(fmt, *args)


class Server(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True
    request_queue_size = 128

    # 同时处理的连接数上限。ThreadingHTTPServer 是"一个连接一个线程"，
    # 不封顶的话，被扫描器反复半开就能把线程堆到几十上百个，
    # 最后 accept 队列塞满、服务假死。封顶后多余连接排队等超时，至少不会拖垮进程。
    MAX_WORKERS = 32

    def __init__(self, *a, **kw):
        super().__init__(*a, **kw)
        self._slots = threading.BoundedSemaphore(self.MAX_WORKERS)

    def process_request(self, request, client_address):
        if not self._slots.acquire(timeout=30):
            # 排太久了，直接关掉这个连接，别让它继续占位
            try:
                request.close()
            except Exception:
                pass
            return
        try:
            super().process_request(request, client_address)
        except Exception:
            self._slots.release()
            raise

    def process_request_thread(self, request, client_address):
        try:
            super().process_request_thread(request, client_address)
        finally:
            try:
                self._slots.release()
            except Exception:
                pass


class TLSServer(Server):
    """TLS 版 Server：**每个连接**在各自的工作线程里做握手。

    千万不能写成 `tls_srv.socket = ctx.wrap_socket(listen_sock)`——
    那样握手会在 accept 循环线程里串行执行，任何一个扫描器连上来不发数据，
    整个 443 的 accept 就卡死（而 80 端口还正常，看起来像"假死"）。
    线上 443 反复挂掉就是这么来的。
    """

    def __init__(self, addr, handler, ctx):
        self.ctx = ctx
        super().__init__(addr, handler)

    def finish_request(self, request, client_address):
        # 这段跑在工作线程里，慢客户端只会占它自己那个线程
        try:
            request.settimeout(20)          # 握手也别无限等
            tls_conn = self.ctx.wrap_socket(request, server_side=True)
        except (ssl.SSLError, OSError, ValueError):
            return                          # 握手失败就丢弃，不影响别人
        try:
            super().finish_request(tls_conn, client_address)
        finally:
            try:
                tls_conn.close()
            except Exception:
                pass


def main() -> int:
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

    ap = argparse.ArgumentParser(description="vg2doc 视频解析服务（只取直链，不转发视频）")
    ap.add_argument("--port", type=int, default=18800)
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--static-dir", default="", help="托管网页版：指向含 vg2doc.html 的目录")
    ap.add_argument("--allow-any-origin", action="store_true", help=argparse.SUPPRESS)
    ap.add_argument("--no-auth", action="store_true",
                    help="关闭人机验证（自己部署、不想让访客做题时用）")
    ap.add_argument("--rate-limit", type=int, default=40,
                    help="每个 IP 每分钟最多请求数（0 = 不限）")
    ap.add_argument("--acme-dir", default="",
                    help="ACME 挑战文件目录，配合 certbot --webroot 签发/续期用")
    ap.add_argument("--tls-cert", default="", help="证书文件（fullchain.pem），给了才开 HTTPS")
    ap.add_argument("--tls-key", default="", help="私钥文件（privkey.pem）")
    ap.add_argument("--tls-port", type=int, default=443)
    ap.add_argument("--captcha-debug", action="store_true",
                    help="把验证码答案带进接口返回，仅本地自动化测试用（公网别开）")
    args = ap.parse_args()

    Handler.static_dir = args.static_dir
    Handler.no_auth = args.no_auth
    Handler.rate_limit = args.rate_limit
    Handler.acme_dir = args.acme_dir
    Handler.captcha_debug = args.captcha_debug

    srv = Server((args.host, args.port), Handler)
    scheme = "https" if args.tls_cert else "http"
    log(f"解析服务已启动：{scheme}://{args.host}:{args.port}")
    log("  只提供 /bili（取直链）与静态页面，不转发任何视频字节")
    log(f"  人机验证：{'⚠ 已关闭（任何人可直调 /bili）' if args.no_auth else '开启（做题换 1 小时令牌）'}")
    log(f"  限流：{'关闭' if args.rate_limit <= 0 else str(args.rate_limit) + ' 次/分钟/IP'}")
    if args.static_dir:
        log(f"  网页目录 {args.static_dir}")
    if args.acme_dir:
        log(f"  ACME 挑战目录 {args.acme_dir}")

    # HTTPS 监听：同一个 Handler，另起一个带 TLS 的 server 跑在后台线程
    tls_srv = None
    if args.tls_cert and args.tls_key:
        ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        ctx.minimum_version = ssl.TLSVersion.TLSv1_2
        ctx.load_cert_chain(args.tls_cert, args.tls_key)
        tls_srv = TLSServer((args.host, args.tls_port), Handler, ctx)
        threading.Thread(target=tls_srv.serve_forever, daemon=True).start()
        log(f"  HTTPS 已开启：https://{args.host}:{args.tls_port}")

    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        log("已停止")
    return 0


if __name__ == "__main__":
    sys.exit(main())
