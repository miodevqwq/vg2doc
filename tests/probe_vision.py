"""试跑本地 Qwen3-VL：拿真实游戏截图看它能描述出什么。"""

from __future__ import annotations

import base64
import json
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

URL = "http://127.0.0.1:8080/v1/chat/completions"
MODEL = "Qwen3-VL-2B-Instruct"

PROMPT = (
    "这是一张游戏实机截图。请只描述你能直接看到的内容，不要推测剧情。"
    "用一句中文回答，尽量包含：所在场景、角色朝向或动作、画面上可见的交互物/敌人/道具、"
    "以及任何显示出来的文字（菜单、道具名、地名、按键提示）。"
    "如果看不清就说得笼统一些，不要编造。"
)


def ask(path: Path, prompt: str = PROMPT, max_tokens: int = 160) -> str:
    data = base64.b64encode(path.read_bytes()).decode("ascii")
    body = {
        "model": MODEL,
        "stream": False,
        "temperature": 0,
        "max_tokens": max_tokens,
        "messages": [
            {
                "role": "user",
                "content": [
                    {
                        "type": "image_url",
                        "image_url": {"url": f"data:image/jpeg;base64,{data}"},
                    },
                    {"type": "text", "text": prompt},
                ],
            }
        ],
    }
    req = urllib.request.Request(
        URL,
        data=json.dumps(body).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=120) as resp:
        payload = json.loads(resp.read().decode("utf-8"))
    return payload["choices"][0]["message"]["content"].strip()


def main() -> int:
    work = ROOT / "out" / "erdtree-shield" / "work" / "frames"
    picks = ["0011.jpg", "0024.jpg", "0109.jpg", "0145.jpg", "0154.jpg", "0158.jpg"]
    for name in picks:
        p = work / name
        if not p.exists():
            print(f"-- {name} 不存在")
            continue
        t0 = time.time()
        try:
            out = ask(p)
        except Exception as exc:
            print(f"-- {name} 失败: {exc}")
            continue
        dt = time.time() - t0
        print(f"\n[{name}] {dt:.1f}s\n  {out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
