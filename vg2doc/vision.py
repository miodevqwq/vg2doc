"""视觉标注阶段：用本地 Qwen3-VL（llama.cpp）给每张候选帧写一句画面描述。

为什么要这一步：没有视觉时，图注只能从解说词里猜，经常出现「图注说左边、
画面其实在右边」。有了逐帧描述，图注才能真正描述画面，模型也能据此挑图。
"""

from __future__ import annotations

import base64
import io
import json
import re
import time
import urllib.error
import urllib.request
from pathlib import Path

from .util import StepError, log, read_json, warn, write_json

DEFAULT_URL = "https://api.deepseek.com"
DEFAULT_MODEL = "deepseek-flash"

PROMPT = (
    "这是一张游戏实机截图。只描述你直接看到的内容，不要推测剧情或攻略步骤。\n"
    "输出要求（严格遵守）：\n"
    "1. 一句话，不超过 30 个字，直接以「角色/敌人/物品/界面」开头，\n"
    "   不要用「画面中」「画面显示」「这是一张」「图中可以看到」这类开场白。\n"
    "2. 必须有具体锚点：朝向、动作、可交互物、屏幕上的文字。\n"
    "   反例：画面中有一名角色站在通道里。\n"
    "   正例：角色面对敞开的木门，右侧有燃烧的火把。\n"
    "3. 看不清就说能看见的，不要编造。\n"
    "4. 不要描述播放器界面：进度条、时间轴、播放按钮、字幕条本身、水印、B站 logo、弹幕。\n"
    "   字幕只在内容有用时引用原文（如：字幕提示「贴墙走」），不要只说「下方有字幕」。"
)

# 水印/UP 主署名对攻略没用，清掉
_NOISE_RE = re.compile(
    r"(画面|图片)?(左上角|右上角|左下角|右下角|上方|下方)?[^，。；]*?"
    r"(bilibili|biliBili|Bilibili|水印|猫姐游戏|up\s*主)[^，。；]*[，。；]?",
    re.IGNORECASE,
)

# 播放器 UI：光说「下方有字幕」「画面有进度条」对读者是零信息，整句剔除。
# 但引用字幕内容（「字幕提示贴墙走」）是有用的，要保留。
_JUNK_CLAUSE_RE = re.compile(
    r"进度条|时间轴|播放进度|播放按钮|播放控件|播放器|水印|bilibili|弹幕|画中画|加载图标",
    re.IGNORECASE,
)
_SUB_RE = re.compile(r"字幕")
_SUB_USEFUL_RE = re.compile(r"提示|写着|内容|字样|[「“\"'].{2,}[」”\"']")


def _strip_junk_clauses(text: str) -> str:
    parts = re.split(r"([，,；;。])", text)
    out: list[str] = []
    for i in range(0, len(parts), 2):
        clause = (parts[i] or "").strip()
        sep = parts[i + 1] if i + 1 < len(parts) else ""
        if not clause:
            continue
        if _JUNK_CLAUSE_RE.search(clause):
            continue
        if _SUB_RE.search(clause) and not _SUB_USEFUL_RE.search(clause):
            continue
        out.append(clause + sep)
    return re.sub(r"[，,；;。]+$", "", "".join(out)).strip()


def _clean_desc(text: str) -> str:
    text = _NOISE_RE.sub("", text)
    text = re.sub(r"^(这是|这是一张)[^，。]*[，。]", "", text)
    text = _strip_junk_clauses(text)
    text = re.sub(r"[，。；]{2,}", "，", text)
    return text.strip(" ，。；")


def _downscale(path: Path, max_side: int, quality: int = 80) -> bytes:
    try:
        from PIL import Image
    except ImportError:
        return path.read_bytes()
    with Image.open(path) as im:
        im = im.convert("RGB")
        w, h = im.size
        scale = min(1.0, max_side / max(w, h))
        if scale < 1.0:
            im = im.resize((int(w * scale), int(h * scale)), Image.Resampling.LANCZOS)
        buf = io.BytesIO()
        im.save(buf, format="JPEG", quality=quality)
        return buf.getvalue()


class VisionClient:
    def __init__(self, url: str, model: str, *, key: str = "", max_side: int = 640, timeout: int = 120):
        self.url = url
        self.model = model
        self.key = key
        self.max_side = max_side
        self.timeout = timeout

    @staticmethod
    def _endpoint(url: str) -> str:
        url = url.rstrip("/")
        if url.endswith("/chat/completions"):
            return url
        if url.endswith("/v1"):
            return url + "/chat/completions"
        return url + "/v1/chat/completions"

    def describe(self, image: Path) -> str:
        data = base64.b64encode(_downscale(image, self.max_side)).decode("ascii")
        body = {
            "model": self.model,
            "stream": False,
            "max_tokens": 400,
            "messages": [
                {
                    "role": "user",
                    "content": [
                        {
                            "type": "image_url",
                            # 不要传 detail:"low"：DeepSeek 会真的降采样，
                            # 小字（道具名/地名/按键提示）会糊；llama.cpp 忽略该字段。
                            # 同一份代码因此在两边表现天差地别，别加回来。
                            "image_url": {"url": f"data:image/jpeg;base64,{data}"},
                        },
                        {"type": "text", "text": PROMPT},
                    ],
                }
            ],
        }
        # DeepSeek 默认开思考模式，看图这种抽取任务没必要
        if "deepseek.com" in self.url:
            body["thinking"] = {"type": "disabled"}
        headers = {"Content-Type": "application/json"}
        if self.key:
            headers["Authorization"] = f"Bearer {self.key}"
        req = urllib.request.Request(
            self._endpoint(self.url),
            data=json.dumps(body).encode("utf-8"),
            headers=headers,
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=self.timeout) as resp:
            payload = json.loads(resp.read().decode("utf-8"))
        return payload["choices"][0]["message"]["content"].strip()


def annotate(
    frame_data: dict,
    work: Path,
    *,
    url: str = DEFAULT_URL,
    model: str = DEFAULT_MODEL,
    key: str = "",
    max_side: int = 640,
    limit: int | None = None,
    force: bool = False,
) -> dict:
    cache = work / "frames.json"
    frames = frame_data.get("frames") or []
    if not frames:
        return frame_data

    todo = [f for f in frames if force or not f.get("desc")]
    if limit:
        todo = todo[:limit]
    if not todo:
        log(f"  视觉标注已存在（{len(frames)} 帧）")
        return frame_data

    client = VisionClient(url, model, key=key, max_side=max_side)

    # 先探一次，服务没起就别耗在一百次超时上
    try:
        client.describe(work / todo[0]["file"])
    except (urllib.error.URLError, ConnectionError) as exc:
        raise StepError(
            f"视觉服务连不上（{url}）。请先启动 Qwen3-VL 服务，或用 --no-vision 跳过。"
        ) from exc

    log(f"  视觉标注 {len(todo)} 帧（模型 {model}）…")
    t0 = time.time()
    done = 0
    for frame in todo:
        path = work / frame["file"]
        if not path.exists():
            continue
        try:
            frame["desc"] = _clean_desc(client.describe(path))
            done += 1
        except Exception as exc:  # 单帧失败不影响整体
            warn(f"  帧 {frame['id']} 描述失败：{exc}")
            frame.setdefault("desc", "")
    elapsed = time.time() - t0
    log(f"  完成 {done} 帧，用时 {elapsed:.0f}s（{elapsed / max(done, 1):.1f}s/帧）")

    write_json(cache, frame_data)
    return frame_data
