"""取帧阶段：场景切换检测 + 均匀采样 → 打分去重 → 导出图片。"""

from __future__ import annotations

import re
from pathlib import Path

from .util import StepError, ffmpeg, log, read_json, run, write_json

PTS_RE = re.compile(r"pts_time:(\d+(?:\.\d+)?)")


def _scene_times(video: Path, threshold: float, offset: float = 0.7) -> list[float]:
    """用 ffmpeg 的 scene 分数找镜头切换点。

    取点时刻要稍微往后挪一点：切换点本身往往是转场/黑场或标题卡的第一帧，
    往后 0.7 秒通常才是这一幕真正的画面。
    """
    log(f"  场景检测（阈值 {threshold}）…")
    proc = run(
        [
            ffmpeg(), "-hide_banner", "-i", str(video),
            "-vf", f"select='gt(scene,{threshold})',showinfo",
            "-an", "-f", "null", "-",
        ]
    )
    times = [float(m.group(1)) + offset for m in PTS_RE.finditer(proc.stderr)]
    log(f"  检测到 {len(times)} 个切换点")
    return times


def _grid_times(duration: float, every: float) -> list[float]:
    t = every
    out = []
    while t < duration:
        out.append(round(t, 3))
        t += every
    return out


def _extract_frame(video: Path, t: float, out: Path, width: int, quality: int) -> bool:
    out.parent.mkdir(parents=True, exist_ok=True)
    proc = run(
        [
            ffmpeg(), "-hide_banner", "-loglevel", "error", "-y",
            "-ss", f"{t:.3f}", "-i", str(video),
            "-frames:v", "1",
            "-vf", f"scale='min({width},iw)':-2",
            "-q:v", str(quality),
            str(out),
        ]
    )
    return proc.returncode == 0 and out.exists() and out.stat().st_size > 2000


def _score(path: Path) -> tuple[float, int, float]:
    """返回 (分数, aHash, 亮度)。

    分数 = 清晰度 × 曝光 × 画面丰富度。
    「画面丰富度」是专门用来压标题卡的：黑底白字的大标题边缘极锐，
    单看清晰度会排到第一，但它的色彩和层次其实非常单调。
    """
    try:
        import numpy as np
        from PIL import Image
    except ImportError:
        return 1.0, 0, 128.0

    with Image.open(path) as im:
        gray = im.convert("L")
        small = gray.resize((320, 180))
        arr = np.asarray(small, dtype=np.float32)

        p = np.pad(arr, 1, mode="edge")
        lap = (
            p[0:-2, 1:-1] + p[2:, 1:-1] + p[1:-1, 0:-2] + p[1:-1, 2:] - 4 * p[1:-1, 1:-1]
        )
        sharp = float(lap.var())

        mean = float(arr.mean())
        std = float(arr.std())

        sat = np.asarray(im.convert("HSV").resize((160, 90)), dtype=np.float32)[:, :, 1]
        sat_mean = float(sat.mean())
        sat_std = float(sat.std())

        hash_img = gray.resize((8, 8), Image.Resampling.BILINEAR)
        ha = np.asarray(hash_img, dtype=np.float32).reshape(-1)
        bits = (ha > ha.mean()).astype(np.uint64)
        ahash = 0
        for bit in bits:
            ahash = (ahash << 1) | int(bit)

    exposure = 1.0
    if mean < 20 or mean > 240:
        exposure = 0.15
    elif mean < 40 or mean > 220:
        exposure = 0.6
    if std < 6:  # 近乎纯色（黑屏/转场）
        exposure *= 0.2

    # 色彩层次：真实游戏/实拍画面通常在 0.5 以上，纯文字卡接近 0
    richness = 0.35 + 0.65 * min(1.0, sat_std / 45.0)
    if sat_mean < 12:  # 近乎灰度，多半是标题卡或转场
        richness *= 0.55

    return (sharp**0.7) * exposure * richness, ahash, mean


def _hamming(a: int, b: int) -> int:
    return bin(a ^ b).count("1")


def frames(
    meta: dict,
    work: Path,
    *,
    threshold: float = 0.28,
    sample_every: float = 4.0,
    max_frames: int = 90,
    width: int = 960,
    quality: int = 3,
    force: bool = False,
) -> dict:
    cache = work / "frames.json"
    frames_dir = work / "frames"
    if cache.exists() and not force:
        data = read_json(cache)
        if data and data.get("frames"):
            log(f"  复用已有 {len(data['frames'])} 帧")
            return data

    video = Path(meta["video"])
    duration = float(meta.get("duration") or 0)

    candidates = _scene_times(video, threshold) + _grid_times(duration, sample_every)
    candidates = sorted({round(t, 2) for t in candidates if 0.5 <= t <= duration - 0.5})
    if len(candidates) > max_frames * 3:
        step = len(candidates) / (max_frames * 3)
        candidates = [candidates[int(i * step)] for i in range(max_frames * 3)]
    log(f"  候选帧 {len(candidates)} 个，开始抽取…")

    if frames_dir.exists():
        for old in frames_dir.glob("*.jpg"):
            old.unlink()
    frames_dir.mkdir(parents=True, exist_ok=True)

    records: list[dict] = []
    for idx, t in enumerate(candidates):
        out = frames_dir / f"{idx:04d}.jpg"
        if not _extract_frame(video, t, out, width, quality):
            continue
        score, ahash, brightness = _score(out)
        records.append(
            {
                "id": f"{idx:04d}",
                "t": t,
                "file": f"frames/{out.name}",
                "score": round(score, 2),
                "hash": ahash,
                "brightness": round(brightness, 1),
            }
        )

    if not records:
        raise StepError("一帧都没抽出来，检查视频文件是否可解码。")

    # 按分数排序去重：保留高分帧，丢掉视觉上重复的
    records.sort(key=lambda r: r["score"], reverse=True)
    kept: list[dict] = []
    for rec in records:
        dup = False
        for k in kept:
            if abs(k["t"] - rec["t"]) < 1.2:
                dup = True
                break
            if _hamming(k["hash"], rec["hash"]) <= 4:
                dup = True
                break
        if not dup:
            kept.append(rec)
        if len(kept) >= max_frames:
            break

    kept.sort(key=lambda r: r["t"])
    data = {"width": width, "duration": duration, "frames": kept}
    write_json(cache, data)
    log(f"  保留 {len(kept)} 帧")
    return data
