"""获取阶段：把 URL 或本地文件变成 work 目录里的 video + 字幕。"""

from __future__ import annotations

import re
import shutil
from pathlib import Path
from urllib.parse import parse_qs, urlparse

from .util import StepError, log, probe_duration, read_json, run, warn, write_json, ffmpeg

SUBTITLE_EXTS = (".vtt", ".srt", ".ass", ".json3")
SUB_LANGS = ["zh-Hans", "zh-CN", "zh", "zh-Hant", "zh-TW", "en", "en-US"]


def is_url(src: str) -> bool:
    return bool(re.match(r"^https?://", src.strip(), re.I))


def page_no(src: str) -> int:
    """从链接里取分P序号：?p=3 / ?page=3，缺省 1。"""
    try:
        qs = parse_qs(urlparse(src.strip()).query)
    except Exception:
        return 1
    for key in ("p", "page"):
        for v in qs.get(key) or []:
            try:
                n = int(str(v).strip())
                if n >= 1:
                    return n
            except (TypeError, ValueError):
                pass
    return 1


def _ydl_opts(work: Path, max_height: int, cookies_from_browser, cookies_file,
              ipv6: bool = False, prefer_avc: bool = False, page: int = 1):
    # 浏览器只能解 H.264。B 站同一分辨率通常同时有 avc1 和 hev1 两路，
    # 指定 prefer_avc 就能拿到能直接在 <video> 里播的那一路。
    if prefer_avc:
        fmt = (
            f"bv*[vcodec^=avc1][height<={max_height}]+ba/"
            f"bv*[height<={max_height}]+ba/"
            f"b[height<={max_height}]/bv*+ba/b"
        )
    else:
        fmt = (
            f"bv*[height<={max_height}]+ba/b[height<={max_height}]/bv*+ba/b"
        )
    opts = {
        "outtmpl": str(work / "video.%(ext)s"),
        "format": fmt,
        "merge_output_format": "mp4",
        # B 站多P视频在 yt-dlp 眼里是 playlist。带 ?p=N 时要取第 N 个，
        # 不能一味 noplaylist，否则永远只拿 P1。
        "noplaylist": page <= 1,
        **({"playlist_items": str(page)} if page > 1 else {}),
        "quiet": True,
        "no_warnings": True,
        "socket_timeout": 20,
        "writesubtitles": True,
        "writeautomaticsub": True,
        "subtitleslangs": SUB_LANGS,
        "subtitlesformat": "vtt/srt/best",
        "retries": 5,
        "fragment_retries": 5,
        "concurrent_fragment_downloads": 4,
        # 合并音视频要用 ffmpeg；这里直接指向 imageio-ffmpeg 自带的那份，
        # 用户不必自己装 ffmpeg 或改 PATH。
        "ffmpeg_location": ffmpeg(),
        "http_headers": {
            "User-Agent": (
                "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                "(KHTML, like Gecko) Chrome/124.0 Safari/537.36"
            ),
            "Referer": "https://www.bilibili.com/",
        },
    }
    # 国内很多网络的 IPv6 是「有地址无路由」，握手会一直挂到超时，
    # 而 yt-dlp 默认会先试 IPv6。强制 IPv4 能省掉几十秒的空等。
    if not ipv6:
        opts["source_address"] = "0.0.0.0"
    if cookies_from_browser:
        opts["cookiesfrombrowser"] = (cookies_from_browser,)
    if cookies_file:
        opts["cookiefile"] = str(cookies_file)
    return opts


def _find_video(work: Path) -> Path | None:
    for pattern in ("video.mp4", "video.mkv", "video.webm", "video.*"):
        for p in sorted(work.glob(pattern)):
            if p.suffix.lower() in {".mp4", ".mkv", ".webm", ".flv", ".ts"}:
                return p
    return None


def _cleanup_stale(work: Path) -> None:
    """清掉分轨下载留下的中间文件（video.f100024.mp4 这类）。"""
    for p in work.glob("video.f*"):
        try:
            p.unlink()
        except OSError:
            pass


def _download(url: str, work: Path, max_height: int, cookies_from_browser, cookies_file,
              ipv6: bool, prefer_avc: bool = False):
    """按清晰度逐级降级下载：国内 CDN 经常在某个码率上拒绝连接。"""
    import yt_dlp

    heights = [max_height] + [h for h in (720, 480, 360) if h < max_height]
    last_exc: Exception | None = None
    for idx, height in enumerate(heights):
        if idx > 0:
            log(f"  改用 {height}p 重试…")
        opts = _ydl_opts(work, height, cookies_from_browser, cookies_file, ipv6,
                         prefer_avc, page=page_no(url))
        with yt_dlp.YoutubeDL(opts) as ydl:
            try:
                info = ydl.extract_info(url, download=True)
                _cleanup_stale(work)
                return info
            except Exception as exc:
                last_exc = exc
    raise StepError(f"下载失败（已尝试 {'/'.join(str(h) for h in heights)}p）：{last_exc}")


def _collect_subs(work: Path) -> list[Path]:
    subs = [
        p
        for p in sorted(work.glob("video*"))
        if p.suffix.lower() in SUBTITLE_EXTS and p.stem.startswith("video")
    ]
    return subs


def acquire(
    src: str,
    work: Path,
    *,
    max_height: int = 1080,
    cookies_from_browser: str | None = None,
    cookies_file: str | None = None,
    ipv6: bool = False,
    prefer_avc: bool = False,
    force: bool = False,
) -> dict:
    """返回 meta：{title,url,uploader,duration,video,subs,kind}。"""
    work.mkdir(parents=True, exist_ok=True)
    meta_path = work / "meta.json"
    if meta_path.exists() and not force:
        meta = read_json(meta_path)
        if meta and Path(meta.get("video", "")).exists():
            log(f"  复用已有素材：{Path(meta['video']).name}")
            return meta

    if not is_url(src):
        path = Path(src).expanduser().resolve()
        if not path.exists():
            raise StepError(f"本地文件不存在：{path}")
        duration = probe_duration(path)
        meta = {
            "kind": "local",
            "title": path.stem,
            "url": "",
            "uploader": "",
            "duration": duration,
            "video": str(path),
            "subs": [],
        }
        write_json(meta_path, meta)
        log(f"  本地视频 {duration:.0f}s")
        return meta

    try:
        import yt_dlp
    except ImportError as exc:  # pragma: no cover
        raise StepError("缺少 yt-dlp：pip install yt-dlp") from exc

    log("  正在解析并下载（B 站/YouTube 视网络情况可能要一会儿）…")
    info = _download(src, work, max_height, cookies_from_browser, cookies_file, ipv6, prefer_avc)
    if info.get("_type") == "playlist":
        info = info["entries"][0]

    video = _find_video(work)
    if not video:
        raise StepError("下载完成但没找到视频文件。")

    subs = _collect_subs(work)
    if subs:
        log(f"  抓到 {len(subs)} 个字幕文件：{', '.join(p.name for p in subs)}")
    else:
        log("  没有可用字幕，稍后走本地 whisper。")

    meta = {
        "kind": "url",
        "title": info.get("title") or src,
        "url": info.get("webpage_url") or src,
        "uploader": info.get("uploader") or "",
        "duration": float(info.get("duration") or probe_duration(video)),
        "video": str(video),
        "subs": [str(p) for p in subs],
        "extractor": info.get("extractor_key") or "",
        "description": (info.get("description") or "")[:2000],
    }
    write_json(meta_path, meta)
    log(f"  {meta['title']}  {meta['duration']:.0f}s")
    return meta


def extract_audio(video: Path, work: Path, force: bool = False) -> Path:
    """抽 16k 单声道 wav 给 whisper。"""
    out = work / "audio.wav"
    if out.exists() and not force:
        return out
    log("  抽取音轨…")
    proc = run(
        [
            ffmpeg(), "-hide_banner", "-loglevel", "error", "-y",
            "-i", str(video),
            "-vn", "-ac", "1", "-ar", "16000", "-c:a", "pcm_s16le",
            str(out),
        ]
    )
    if proc.returncode != 0 or not out.exists():
        raise StepError(f"音轨抽取失败：{proc.stderr[-800:]}")
    return out
