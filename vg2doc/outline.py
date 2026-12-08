"""结构化阶段：把转写稿切成章节/步骤，并给每步配上最合适的截图。

设计要点：模型只负责「文字与分段」，不负责挑图。
模型输出 step.seg（段落索引），我们据此算出时间窗，再从候选帧里按窗口挑图。
这样即使模型胡说也不会引用到不存在的图片。
"""

from __future__ import annotations

import json
import os
import re
import time
import urllib.error
import urllib.request

from .util import StepError, log, warn
from .util import hhmmss
from pathlib import Path

DEFAULT_BASE = "https://api.deepseek.com"
DEFAULT_MODEL = "deepseek-flash"

SYSTEM_PROMPT = """你是一位老派游戏攻略编辑，擅长把视频解说整理成纸质杂志风格的图文攻略。
你的读者想「照着做就能通关」，所以要具体、可执行、按顺序来。

规则：
1. 只依据给定的解说文字，不要编造解说里没有的机制、数值或结论。
2. 按「章节 → 步骤」两级组织。章节是一段连续的游玩目标（如「进入遗迹」「打第一个 Boss」）。
3. **一步只讲一个动作或一个岔路口**，不要把好几个动作塞进同一步。
   宁可步骤多、每步短，也不要一句话概括一整段路。
4. 每个步骤以一句祈使句开头（如「贴着左侧墙壁前进」），必要时补充 0-3 条要点。
5. 每个步骤必须给出 seg：该步骤开始处的解说段落编号（整数）。
6. 时间上不能倒退：同一章内 seg 必须递增。
7. 只输出 JSON，不要解释，也不要代码块标记。"""

USER_TEMPLATE = """{intro}
总时长 {duration}。**这一段最多只输出 {max_steps} 个步骤**，宁可粗一点也不要超。

{transcript}
{frames}
{extra}请输出 JSON：
{{
  "chapters": [
    {{
      "title": "章节标题（不超过 14 字）",
      "summary": "一句话说明这一章要达成什么",
      "steps": [
        {{
          "seg": 12,
          "text": "步骤正文，一到两句话，祈使句开头",
          "bullets": ["可选要点，没有就给空数组"],
          "caption": "这一步骤配图的图注，一句话，不超过 24 字，必须描述画面里真实可见的东西",
          "figure": "F0012（从上面的候选截图里选，时间必须落在本步范围内；没有合适的就填 null）"
        }}
      ]
    }}
  ]
}}"""

FRAMES_TEMPLATE = """
可用截图（格式 `[帧号] 时间 画面里有什么`）。请为每个步骤选一张最能说明它的图，
图注必须依据这张图的实际画面来写，不要照抄解说：

{frames}
"""


def _post_json(url: str, payload: dict, api_key: str, timeout: int = 180) -> dict:
    data = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(
        url,
        data=data,
        headers={
            "Content-Type": "application/json",
            "Authorization": f"Bearer {api_key}",
        },
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8"))


def _extract_json(text: str) -> dict:
    text = text.strip()
    if text.startswith("```"):
        text = re.sub(r"^```[a-zA-Z]*\s*", "", text)
        text = re.sub(r"\s*```$", "", text)
    start = text.find("{")
    end = text.rfind("}")
    if start < 0 or end < 0:
        raise ValueError("响应里没有 JSON")
    return json.loads(text[start : end + 1])


class LLM:
    def __init__(self, base: str, api_key: str, model: str, thinking: bool = True,
                 image_max_side: int = 640):
        self.base = base.rstrip("/")
        self.api_key = api_key
        self.model = model
        # 成文值得开思考（多步交叉推理：对齐分段、挑图、依据画面写图注）；
        # 换别家接口时不下发这个参数，避免 400。
        self.thinking = thinking
        self.is_deepseek = "deepseek.com" in self.base
        self.image_max_side = image_max_side

    def _payload(self, messages: list[dict]) -> dict:
        payload = {
            "model": self.model,
            "messages": messages,
            "response_format": {"type": "json_object"},
            # 开思考后输出会大很多，给足 max_tokens 免得半截 JSON 被截断
            "max_tokens": 24000 if (self.is_deepseek and self.thinking) else 8000,
        }
        if self.is_deepseek:
            payload["thinking"] = {"type": "enabled" if self.thinking else "disabled"}
        else:
            payload["temperature"] = 0.3
        return payload

    def _send(self, payload: dict) -> dict:
        resp = _post_json(f"{self.base}/chat/completions", payload, self.api_key)
        choice = resp["choices"][0]
        if choice.get("finish_reason") == "length":
            raise StepError("输出被截断（finish_reason=length），需要更小的分段")
        content = choice["message"]["content"]
        return _extract_json(content)

    def chat_json(self, system: str, user: str, retries: int = 3) -> dict:
        payload = self._payload([
            {"role": "system", "content": system},
            {"role": "user", "content": user},
        ])
        last_exc: Exception | None = None
        for attempt in range(retries):
            try:
                return self._send(payload)
            except urllib.error.HTTPError as exc:
                body = exc.read().decode("utf-8", "replace")[:400]
                last_exc = StepError(f"LLM 接口 {exc.code}：{body}")
                if exc.code in (401, 403):
                    raise last_exc
            except StepError:
                raise
            except Exception as exc:  # 网络抖动/JSON 截断
                last_exc = exc
            time.sleep(1.5 * (attempt + 1))
        raise StepError(f"LLM 调用失败：{last_exc}")


    def chat_json_images(self, system: str, user: str,
                         images: list[tuple[str, bytes]], retries: int = 3) -> dict:
        """一次成文：把解说和候选截图原图一起发过去。

        相比"先逐帧转文字、再读文字写攻略"，少了中间那层信息损失，
        也省掉 N 次逐帧调用的输出 token。
        """
        import base64

        content: list[dict] = [{"type": "text", "text": user}]
        for label, raw in images:
            content.append({"type": "text", "text": label})
            b64 = base64.b64encode(raw).decode("ascii")
            # 不传 detail：DeepSeek 会按 low 降采样，小字全糊
            content.append({
                "type": "image_url",
                "image_url": {"url": f"data:image/jpeg;base64,{b64}"},
            })
        payload = self._payload([
            {"role": "system", "content": system},
            {"role": "user", "content": content},
        ])
        last_exc: Exception | None = None
        for attempt in range(retries):
            try:
                return self._send(payload)
            except urllib.error.HTTPError as exc:
                body = exc.read().decode("utf-8", "replace")[:400]
                last_exc = StepError(f"LLM 接口 {exc.code}：{body}")
                if exc.code in (401, 403):
                    raise last_exc
            except StepError:
                raise
            except Exception as exc:
                last_exc = exc
                time.sleep(1.5 * (attempt + 1))
        raise StepError(f"LLM 调用失败：{last_exc}")


def _fmt_transcript(segments: list[dict], start: int, end: int) -> str:
    from .util import hhmmss

    lines = []
    for seg in segments[start:end]:
        lines.append(f"[{seg['i']}] {hhmmss(seg['start'])} {seg['text']}")
    return "\n".join(lines)


def _chunks(segments: list[dict], budget: int = 3000) -> list[tuple[int, int]]:
    """按字符预算切块，保证块内段落连续。"""
    out = []
    start = 0
    size = 0
    for idx, seg in enumerate(segments):
        size += len(seg["text"]) + 12
        if size >= budget and idx > start:
            out.append((start, idx))
            start = idx
            size = 0
    if start < len(segments):
        out.append((start, len(segments)))
    return out or [(0, len(segments))]


def _naive_storyboard(segments: list[dict], duration: float) -> dict:
    """无 LLM 时的降级方案：每 25 秒一步，直接用解说做正文。"""
    steps = []
    buf: list[str] = []
    anchor: dict | None = None
    for seg in segments:
        if anchor is None:
            anchor = seg
        buf.append(seg["text"])
        if seg["end"] - anchor["start"] >= 25:
            steps.append(
                {
                    "seg": anchor["i"],
                    "start": anchor["start"],
                    "end": seg["end"],
                    "text": "".join(buf).strip(),
                    "bullets": [],
                    "caption": "",
                }
            )
            buf = []
            anchor = None
    if buf and anchor is not None:
        steps.append(
            {
                "seg": anchor["i"],
                "start": anchor["start"],
                "end": duration,
                "text": "".join(buf).strip(),
                "bullets": [],
                "caption": "",
            }
        )
    return {
        "chapters": [
            {
                "title": "全程记录",
                "summary": "按时间顺序整理的通关记录。",
                "steps": steps,
            }
        ]
    }


def _norm_fid(raw: object) -> str:
    """把模型返回的帧号统一成 4 位补零：'F12' / '12' / 12 → '0012'。"""
    digits = "".join(ch for ch in str(raw or "") if ch.isdigit())
    return digits.zfill(4) if digits else ""


def _assign_figures(chapters: list[dict], frames: list[dict], min_gap: float = 2.0) -> int:
    """给每个步骤挑一张图。

    优先用模型选的图（它看过画面描述），只校验"帧存在且未被占用"。

    找不到时的兜底**按时间就近挑**，绝不按分数从全片乱挑——
    否则图注（模型按原帧写的）会和图片对不上，时间戳也会来回跳。

    顺序问题不在这里卡（卡了会掉进兜底、换成更差的图），
    留到最后统一按时间重排：帧集合照收，只把配对顺序理顺。
    """
    by_id = {f["id"]: f for f in frames}
    used: list[dict] = []
    count = 0

    def dist_to_step(f: dict, step: dict) -> float:
        return abs(f["t"] - (step["start"] + step["end"]) / 2)

    for chapter in chapters:
        for step in chapter["steps"]:
            raw = step.get("figure") or ""
            frame = by_id.get(_norm_fid(raw)) or by_id.get(str(raw).strip())

            # 模型给的帧：只要存在且没被别的步骤占用就用
            if frame and frame in used:
                frame = None

            fell_back = frame is None
            if fell_back:
                free = [f for f in frames if f not in used]
                # 1) 窗口内的帧，取最接近步骤中心的
                pool = [
                    f for f in free
                    if step["start"] - 3 <= f["t"] <= step["end"] + 3
                ]
                # 2) 窗口内没有，退到「时间上最接近」的帧（且不太远）
                if not pool:
                    near = sorted(free, key=lambda f: dist_to_step(f, step))
                    near = [f for f in near if dist_to_step(f, step) <= 25]
                    pool = near[:1]
                if pool:
                    pool.sort(key=lambda f: (-f["score"] * 0.3) + dist_to_step(f, step))
                    frame = pool[0]

            if frame:
                used.append(frame)
                # 兜底挑到的图与模型写图注时想的不是同一张，改用该图自身的描述
                if fell_back and frame.get("desc"):
                    step["caption"] = str(frame["desc"])[:24]
                step["figures"] = [
                    {"id": frame["id"], "t": frame["t"], "file": frame["file"]}
                ]
                count += 1
            else:
                step["figures"] = []

    # ---- 严格按时间重排 ----
    # 模型偶尔会把前后两步的图挑反。与其拒绝（那会掉进兜底、换成更差的图），
    # 不如把选中的帧按时间排序、再按步骤顺序重新配对：一张不丢，时间线严格递增。
    # 图注必须跟着帧走，否则重排后图注描述的是另一张图。
    slots = []
    for chapter in chapters:
        for step in chapter["steps"]:
            if step["figures"]:
                slots.append((step, step["figures"][0], step.get("caption") or ""))
    if len(slots) > 1:
        by_time = sorted(slots, key=lambda x: x[1]["t"])
        moved = 0
        for slot, ordered in zip(slots, by_time):
            if slot[1]["id"] != ordered[1]["id"]:
                moved += 1
            slot[0]["figures"] = [ordered[1]]
            slot[0]["caption"] = ordered[2]
        if moved:
            log(f"  配图顺序修正：{moved} 处倒序已按时间重排（帧不丢，只调整配对）")
    return count


def build_storyboard(
    meta: dict,
    transcript: dict,
    frames: dict,
    *,
    llm_base: str,
    llm_key: str,
    llm_model: str,
    use_llm: bool = True,
    thinking: bool = True,
    one_pass: bool = False,
    image_max_side: int = 640,
) -> dict:
    segments = transcript["segments"]
    duration = float(meta.get("duration") or transcript.get("duration") or 0)

    # 没有语音解说时，用「画面描述」当解说：每帧一段，时间取帧时间。
    # 后面分块、挑图、渲染全部复用，不用写第二套。
    no_transcript = not segments
    if no_transcript:
        usable = [f for f in frames["frames"] if f.get("desc")]
        if not usable:
            raise StepError(
                "既没有语音解说，也没有可用的画面描述"
                "（视觉接口可能没配置或不可用），无法生成攻略。"
            )
        segments = []
        for i, f in enumerate(usable):
            nxt = usable[i + 1]["t"] if i + 1 < len(usable) else min(duration, f["t"] + 6)
            segments.append(
                {"i": i, "start": f["t"], "end": nxt, "text": str(f["desc"])}
            )
        transcript = dict(transcript, segments=segments)
        log(f"  没有语音，改用 {len(segments)} 条画面描述来组织攻略")

    if not use_llm or not llm_key:
        if not llm_key:
            warn("没有配置 API key，降级为无 LLM 模式（只做时间轴整理）。")
        plan = _naive_storyboard(segments, duration)
        plan["chapters"][0]["steps"] = [
            s for s in plan["chapters"][0]["steps"]
        ]
        for chapter in plan["chapters"]:
            for step in chapter["steps"]:
                if not step.get("caption"):
                    step["caption"] = ""
    else:
        client = LLM(llm_base, llm_key, llm_model, thinking=thinking,
                     image_max_side=image_max_side)
        chunks = _chunks(segments)
        log(f"  LLM 分段：{len(chunks)} 个上下文块，模型 {llm_model}"
            + ("（一次成文：直接看图写）" if one_pass else ""))

        work_dir = Path(frames["frames"][0]["file"]).parent if frames.get("frames") else None

        def _chunk_images(lo: float, hi: float, limit: int = 12):
            """挑这一段的候选帧，读成 JPEG 字节。

            按**时间分层**取，不能只取分数最高的——否则某些步骤的时间段一张候选
            都没有，模型只能干瞪眼，那些步骤最后要么没图、要么图注退化成步骤正文。
            """
            from .vision import _downscale

            pool = [f for f in frames["frames"] if lo - 2 <= f["t"] <= hi + 2]
            if not pool:
                pool = list(frames["frames"])
            pool.sort(key=lambda f: f["t"])
            k = max(6, min(24, limit))
            if len(pool) > k:
                picked, seen = [], set()
                for i in range(k):
                    a = (i * len(pool)) // k
                    b = max(a + 1, ((i + 1) * len(pool)) // k)
                    bucket = sorted(pool[a:b], key=lambda f: -f.get("score", 0))
                    pick = next((f for f in bucket if f["id"] not in seen), bucket[0])
                    if pick["id"] not in seen:
                        seen.add(pick["id"])
                        picked.append(pick)
                pool = sorted(picked, key=lambda f: f["t"])
            out = []
            for f in pool:
                p = Path(f["file"])
                if not p.is_absolute() and work_dir:
                    p = work_dir / p.name
                try:
                    out.append((f"[F{f['id']}] {hhmmss(f['t'])}", _downscale(p, image_max_side)))
                except Exception:
                    continue
            return out

        def outline_range(start: int, end: int, depth: int = 0) -> list[dict]:
            span = end - start
            # 按「时长」估步骤数：大约每 25 秒一个步骤。
            # 用段落数估会翻车——解说稀疏的视频段落很少但每段很长。
            span_sec = segments[end - 1]["end"] - segments[start]["start"] if span else 0
            max_steps = max(6, min(20, int(span_sec / 25) + 2))

            frames_text = ""
            lo_t = segments[start]["start"] - 2.0
            hi_t = segments[end - 1]["end"] + 2.0
            window = [
                f
                for f in (frames or {}).get("frames", [])
                if lo_t <= f["t"] <= hi_t and f.get("desc")
            ]
            if window:
                lines = [
                    f"[F{f['id']}] {f['t']:.0f}s {f['desc']}" for f in window
                ]
                frames_text = FRAMES_TEMPLATE.format(frames="\n".join(lines))

            user = USER_TEMPLATE.format(
                intro=(
                    f"下面是视频《{meta.get('title', '视频')}》**没有语音解说**，"
                    "每一行是「某个时间点的画面内容」，格式为 `[段落号] 时间 画面里有什么`。"
                    "请**仅凭画面**推断玩家在做什么、下一步该干什么。"
                    if no_transcript
                    else f"下面是视频《{meta.get('title', '视频')}》的解说稿，"
                    "每行格式为 `[段落号] 时间 内容`。"
                ),
                duration=f"{int(duration // 60)} 分 {int(duration % 60)} 秒",
                transcript=_fmt_transcript(segments, start, end),
                frames=frames_text,
                max_steps=max_steps,
                extra=(
                    "注意：没有解说，步骤正文要基于画面能看出来的事实来写，"
                    "不要编造解说里没有的机制或数值；拿不准就写得笼统些。\n"
                    if no_transcript
                    else ""
                ),
            )
            try:
                if one_pass:
                    imgs = _chunk_images(
                        segments[start]["start"], segments[end - 1]["end"], max_steps * 2
                    )
                    if imgs:
                        result = client.chat_json_images(SYSTEM_PROMPT, user, imgs)
                        return result.get("chapters") or []
                    warn(f"  [{start}-{end}] 没有可用的候选截图，这块按纯文本处理")
                result = client.chat_json(SYSTEM_PROMPT, user)
                return result.get("chapters") or []
            except StepError as exc:
                # 输出被截断 / JSON 坏了：把这一段一分为二再来。
                # 长视频直接整块喂给模型几乎必然超长，二分是最稳的兜底。
                if depth >= 3 or span <= 6:
                    warn(f"  [{start}-{end}] 结构化失败（{exc}），放弃这一段")
                    return []
                mid = start + span // 2
                log(f"  [{start}-{end}] 失败，二分重试 → [{start}-{mid}] + [{mid}-{end}]")
                return outline_range(start, mid, depth + 1) + outline_range(mid, end, depth + 1)

        all_chapters: list[dict] = []
        for ci, (start, end) in enumerate(chunks):
            chapters = outline_range(start, end)
            if ci > 0 and chapters and all_chapters:
                prev = all_chapters[-1]
                first = chapters[0]
                if prev["title"] == first.get("title"):
                    prev["steps"].extend(first.get("steps") or [])
                    chapters = chapters[1:]
            all_chapters.extend(chapters)
            log(f"    块 {ci + 1}/{len(chunks)} → 累计 {len(all_chapters)} 章")

        if not all_chapters:
            raise StepError("LLM 没有返回可用的章节结构。")
        plan = {"chapters": all_chapters}

    # 规整：seg → 时间窗，校验单调递增
    seg_by_i = {s["i"]: s for s in segments}
    max_seg = max(seg_by_i) if seg_by_i else 0
    flat_steps: list[dict] = []
    for chapter in plan["chapters"]:
        steps = []
        for raw in chapter.get("steps") or []:
            seg_i = raw.get("seg")
            if not isinstance(seg_i, int) or seg_i not in seg_by_i:
                continue
            steps.append(
                {
                    "seg": seg_i,
                    "start": seg_by_i[seg_i]["start"],
                    "text": str(raw.get("text") or "").strip(),
                    "bullets": [str(b).strip() for b in (raw.get("bullets") or []) if str(b).strip()],
                    "caption": str(raw.get("caption") or "").strip(),
                    "figure": str(raw.get("figure") or "").strip(),
                }
            )
        steps.sort(key=lambda s: s["seg"])
        # 去掉倒退的步骤
        cleaned = []
        last = -1
        for s in steps:
            if s["seg"] <= last:
                continue
            cleaned.append(s)
            last = s["seg"]
        chapter["steps"] = cleaned
        flat_steps.extend(cleaned)

    if not flat_steps:
        raise StepError("结构化结果为空。")

    # 时间窗：本步起点 → 下一步起点
    flat_steps.sort(key=lambda s: s["seg"])
    for idx, step in enumerate(flat_steps):
        nxt = flat_steps[idx + 1] if idx + 1 < len(flat_steps) else None
        step["end"] = nxt["start"] if nxt else duration
        if step["end"] <= step["start"]:
            step["end"] = min(step["start"] + 8, duration)
        if not step["text"]:
            step["text"] = seg_by_i[step["seg"]]["text"]

    n = _assign_figures(plan["chapters"], frames["frames"])

    for ci, chapter in enumerate(plan["chapters"], 1):
        chapter["id"] = f"c{ci}"
        chapter["title"] = chapter.get("title") or f"第 {ci} 章"
        chapter["summary"] = chapter.get("summary") or ""
        for si, step in enumerate(chapter["steps"], 1):
            step["id"] = f"{chapter['id']}-s{si}"
            # 不拿步骤正文当图注：正文是"怎么做"，图注是"画面里有什么"。
            # 没写就留空，渲染时只显示「图 N · 时间」。
            step["caption"] = str(step.get("caption") or "").strip()

    # 去掉空章节
    plan["chapters"] = [c for c in plan["chapters"] if c["steps"]]
    log(f"  生成 {len(plan['chapters'])} 章 / {len(flat_steps)} 步 / {n} 张配图")
    return plan
