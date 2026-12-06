"""共用工具：子进程、ffmpeg 定位、JSON、时间格式化。"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path


class StepError(RuntimeError):
    """某个流水线阶段的失败，消息面向用户。"""


def log(msg: str) -> None:
    print(msg, flush=True)


def warn(msg: str) -> None:
    print(f"! {msg}", file=sys.stderr, flush=True)


_FFMPEG: str | None = None


def ffmpeg() -> str:
    """优先用 PATH 里的 ffmpeg，其次用 imageio-ffmpeg 自带的静态构建。"""
    global _FFMPEG
    if _FFMPEG:
        return _FFMPEG
    exe = shutil.which("ffmpeg")
    if exe:
        _FFMPEG = exe
        return exe
    try:
        import imageio_ffmpeg

        _FFMPEG = imageio_ffmpeg.get_ffmpeg_exe()
        return _FFMPEG
    except Exception as exc:  # pragma: no cover - 依赖缺失路径
        raise StepError(
            "找不到 ffmpeg。请安装 ffmpeg 到 PATH，或 `pip install imageio-ffmpeg`。"
        ) from exc


def run(cmd: list[str], *, timeout: int | None = None) -> subprocess.CompletedProcess:
    """执行命令并捕获输出（文本模式，UTF-8，忽略解码错误）。"""
    return subprocess.run(
        cmd,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=timeout,
    )


def probe_duration(path: Path) -> float:
    """用 ffmpeg -i 解析时长（imageio-ffmpeg 不带 ffprobe）。"""
    proc = run([ffmpeg(), "-hide_banner", "-i", str(path)])
    m = re.search(r"Duration:\s*(\d+):(\d+):(\d+(?:\.\d+)?)", proc.stderr)
    if not m:
        raise StepError(f"无法读取视频时长：{path}")
    h, mnt, sec = int(m.group(1)), int(m.group(2)), float(m.group(3))
    return h * 3600 + mnt * 60 + sec


def hhmmss(seconds: float) -> str:
    seconds = max(0, int(round(seconds)))
    h, rem = divmod(seconds, 3600)
    m, s = divmod(rem, 60)
    if h:
        return f"{h}:{m:02d}:{s:02d}"
    return f"{m}:{s:02d}"


def read_json(path: Path, default=None):
    if not path.exists():
        return default
    return json.loads(path.read_text(encoding="utf-8"))


def write_json(path: Path, data) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8"
    )


def slugify(text: str, limit: int = 48) -> str:
    text = re.sub(r"[\\/:*?\"<>|\r\n\t]+", " ", text).strip()
    text = re.sub(r"\s+", "-", text)
    text = re.sub(r"[^\w\u4e00-\u9fff\-]+", "", text)
    return (text[:limit] or "video").strip("-") or "video"


def ensure_utf8_stdio() -> None:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass


def cache_home() -> Path:
    """模型缓存目录：默认放在工具自己的 .cache 下，避免污染用户目录。

    某些受限环境（容器、只读 HOME）里写 ~/.cache 会直接失败，
    放在工具目录旁边最稳。可用 VG2DOC_CACHE 覆盖。
    """
    env = os.environ.get("VG2DOC_CACHE")
    base = Path(env) if env else Path(__file__).resolve().parents[1] / ".cache"
    base.mkdir(parents=True, exist_ok=True)
    return base
