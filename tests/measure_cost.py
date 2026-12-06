"""量一下生成一份攻略到底花了多少 token / 时间（用真实产物，不估算）。"""

from __future__ import annotations

import json
import os
import sys
import time
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass

from vg2doc import outline  # noqa: E402

WORK = ROOT / "out" / "erdtree-shield" / "work"
# 从环境变量读取，别把 key 写进仓库
API_BASE = os.environ.get("VG2DOC_API_BASE", "https://api.deepseek.com")
API_KEY = os.environ.get("VG2DOC_API_KEY", "")
MODEL = os.environ.get("VG2DOC_MODEL", "deepseek-flash")
VISION_URL = os.environ.get("VG2DOC_VISION_URL", "https://api.deepseek.com/v1/chat/completions")


def post(url: str, body: dict, key: str | None = None, timeout: int = 180) -> dict:
    headers = {"Content-Type": "application/json"}
    if key:
        headers["Authorization"] = f"Bearer {key}"
    req = urllib.request.Request(
        url, data=json.dumps(body).encode("utf-8"), headers=headers, method="POST"
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8"))


def build_prompt() -> tuple[str, str, int, int]:
    transcript = json.loads((WORK / "transcript.json").read_text(encoding="utf-8"))
    frames = json.loads((WORK / "frames.json").read_text(encoding="utf-8"))
    segments = transcript["segments"]

    frames_lines = [
        f"[F{f['id']}] {f['t']:.0f}s {f.get('desc', '')}"
        for f in frames["frames"]
        if f.get("desc")
    ]
    frames_text = outline.FRAMES_TEMPLATE.format(frames="\n".join(frames_lines))
    transcript_text = outline._fmt_transcript(segments, 0, len(segments))
    span_sec = segments[-1]["end"] - segments[0]["start"]
    max_steps = max(6, min(20, int(span_sec / 25) + 2))
    user = outline.USER_TEMPLATE.format(
        title="艾尔登法环：指纹石盾的获取详解",
        duration="8 分 7 秒",
        transcript=transcript_text,
        frames=frames_text,
        max_steps=max_steps,
    )
    return outline.SYSTEM_PROMPT, user, len(segments), len(frames["frames"])


def main() -> int:
    system, user, n_seg, n_frames = build_prompt()
    print(f"转写段数 {n_seg} / 候选帧 {n_frames}（其中带画面描述 "
          f"{sum(1 for f in json.loads((WORK / 'frames.json').read_text(encoding='utf-8'))['frames'] if f.get('desc'))}）")
    print(f"提示词字符数：system {len(system)}，user {len(user)}，合计 {len(system) + len(user)}")

    t0 = time.time()
    resp = post(
        f"{API_BASE}/chat/completions",
        {
            "model": MODEL,
            "messages": [
                {"role": "system", "content": system},
                {"role": "user", "content": user},
            ],
            "temperature": 0.3,
            "response_format": {"type": "json_object"},
            "max_tokens": 8000,
        },
        API_KEY,
    )
    dt = time.time() - t0
    usage = resp.get("usage", {})
    content = resp["choices"][0]["message"]["content"]
    print(f"\n[LLM 结构化] 用时 {dt:.1f}s")
    print(f"  prompt_tokens     = {usage.get('prompt_tokens')}")
    print(f"  completion_tokens = {usage.get('completion_tokens')}")
    print(f"  total_tokens      = {usage.get('total_tokens')}")
    print(f"  输出 JSON 字符数   = {len(content)}")

    # 视觉：单帧耗时与 token
    import base64

    frames = json.loads((WORK / "frames.json").read_text(encoding="utf-8"))["frames"]
    img = WORK / frames[0]["file"]
    data = base64.b64encode(img.read_bytes()).decode("ascii")
    body = {
        "model": "Qwen3-VL-2B-Instruct",
        "stream": False,
        "temperature": 0,
        "max_tokens": 200,
        "messages": [
            {
                "role": "user",
                "content": [
                    {"type": "image_url", "image_url": {"url": f"data:image/jpeg;base64,{data}"}},
                    {"type": "text", "text": "用一句话描述这张游戏截图里能看到什么。"},
                ],
            }
        ],
    }
    t0 = time.time()
    v = post(VISION_URL, body)
    vdt = time.time() - t0
    timings = v.get("timings", {})
    print(f"\n[视觉 单帧] 用时 {vdt:.2f}s")
    print(f"  prompt_n    = {timings.get('prompt_n')} tokens")
    print(f"  predicted_n = {timings.get('predicted_n')} tokens")
    print(f"  prompt_ms   = {timings.get('prompt_ms')}   predicted_ms = {timings.get('predicted_ms')}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
