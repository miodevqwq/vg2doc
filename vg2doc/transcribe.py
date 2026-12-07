"""转写阶段：平台字幕优先，缺失时用本地 faster-whisper。"""

from __future__ import annotations

import html
import os
import re
from pathlib import Path

from .acquire import extract_audio
from .util import StepError, cache_home, log, read_json, write_json

TAG_RE = re.compile(r"<[^>]+>")
TS_RE = re.compile(
    r"(\d{1,2}):(\d{2}):(\d{2})[.,](\d{1,3})\s*-->\s*(\d{1,2}):(\d{2}):(\d{2})[.,](\d{1,3})"
)


def _ts(h: str, m: str, s: str, ms: str) -> float:
    return int(h) * 3600 + int(m) * 60 + int(s) + int(ms.ljust(3, "0")) / 1000.0


def _clean(text: str) -> str:
    text = TAG_RE.sub("", text)
    text = html.unescape(text)
    text = text.replace("\u200b", "").replace("\ufeff", "")
    return re.sub(r"[ \t]+", " ", text).strip()


def _join_lines(lines: list[str]) -> str:
    """中文不加空格，西文补空格。"""
    if not lines:
        return ""
    if any("\u4e00" <= ch <= "\u9fff" for ch in "".join(lines)):
        return "".join(lines)
    return " ".join(lines)


def _split_blocks(raw: str) -> list[list[str]]:
    blocks: list[list[str]] = []
    block: list[str] = []
    for line in raw.splitlines():
        if line.strip():
            block.append(line)
        elif block:
            blocks.append(block)
            block = []
    if block:
        blocks.append(block)
    return blocks


def parse_subtitle_file(path: Path) -> list[dict]:
    """解析 vtt/srt 为 [{start,end,text}]。

    YouTube 自动字幕是「滚动两行」：每条 cue 的第二行会成为下一条的第一行，
    所以必须按行去掉与上一条尾部重叠的部分，否则文字会成倍重复。
    """
    raw = path.read_text(encoding="utf-8", errors="replace")

    cues: list[dict] = []
    for block in _split_blocks(raw):
        timing_idx = next((i for i, line in enumerate(block) if "-->" in line), None)
        if timing_idx is None:
            continue
        m = TS_RE.search(block[timing_idx])
        if not m:
            continue
        start = _ts(*m.groups()[:4])
        end = _ts(*m.groups()[4:])
        lines = [_clean(line) for line in block[timing_idx + 1 :]]
        lines = [line for line in lines if line]
        if lines:
            cues.append({"start": start, "end": end, "lines": lines})

    out: list[dict] = []
    prev_lines: list[str] = []
    for cue in cues:
        lines = cue["lines"]
        overlap = 0
        for size in range(min(len(lines), len(prev_lines)), 0, -1):
            if lines[:size] == prev_lines[-size:]:
                overlap = size
                break
        kept = lines[overlap:]
        prev_lines = lines
        text = _join_lines(kept).strip()
        if not text:
            continue
        out.append({"start": cue["start"], "end": cue["end"], "text": text})
    return out


def _merge_into_segments(
    cues: list[dict],
    max_chars: int = 42,
    max_gap: float = 0.8,
    max_dur: float = 6.0,
) -> list[dict]:
    """把碎句合并成便于阅读与配图的段落。

    纯字幕文本通常没有标点，光靠字符数和停顿会把整段话粘成一块，
    所以再加一条时长上限：一个段落最多跨 max_dur 秒。
    """
    segments: list[dict] = []
    cur: dict | None = None
    for cue in cues:
        if cur is None:
            cur = dict(cue)
            continue
        gap = cue["start"] - cur["end"]
        joined_len = len(cur["text"]) + len(cue["text"])
        ends_sentence = bool(re.search(r"[。！？!?；;…]$", cur["text"]))
        too_long = (cur["end"] - cur["start"]) >= max_dur
        if gap > max_gap or joined_len > max_chars or ends_sentence or too_long:
            segments.append(cur)
            cur = dict(cue)
        else:
            cur["text"] = cur["text"] + cue["text"]
            cur["end"] = cue["end"]
    if cur:
        segments.append(cur)
    for i, seg in enumerate(segments):
        seg["i"] = i
    return segments


def _to_simplified(text: str) -> str:
    """whisper 的中文输出常常是繁体，转成简体；没装 zhconv 就原样返回。"""
    try:
        import zhconv

        return zhconv.convert(text, "zh-cn")
    except Exception:
        return text


def _looks_hallucinated(text: str, duration: float) -> bool:
    """过滤 whisper 在纯音乐/静音段常见的幻觉：孤零零的年份、超短词占很长时段。"""
    stripped = re.sub(r"[\s，。、,.!?！？~～\-—]", "", text)
    if not stripped:
        return True
    if len(stripped) <= 3 and duration > 5:
        return True
    if re.fullmatch(r"[\d零一二三四五六七八九十百千两]+年?", stripped) and duration > 4:
        return True
    return False


def _whisper_segments(
    audio: Path, model_size: str, language: str | None, title_hint: str | None = None
) -> list[dict]:
    # 国内直连 HuggingFace 通常不通，走镜像；模型缓存放工具目录下，
    # 避免 ~/.cache 不可写时直接崩掉。
    os.environ.setdefault("HF_ENDPOINT", "https://hf-mirror.com")
    if "HF_HOME" not in os.environ:
        hf_home = cache_home() / "huggingface"
        hf_home.mkdir(parents=True, exist_ok=True)
        os.environ["HF_HOME"] = str(hf_home)
        os.environ["HF_HUB_CACHE"] = str(hf_home / "hub")
    try:
        from faster_whisper import WhisperModel
    except ImportError as exc:
        raise StepError("缺少 faster-whisper：pip install faster-whisper") from exc

    log(f"  加载 whisper 模型 {model_size}（首次会从镜像下载，约 1-5 分钟）…")
    model = WhisperModel(model_size, device="cpu", compute_type="int8")
    log("  开始识别…")
    prompt = None
    if language in (None, "zh"):
        # 把标题里出现的专有名词写进提示词，能显著降低人名/道具名/地名的错字率
        hint = f"《{title_hint}》，" if title_hint else ""
        prompt = f"以下是关于{hint}游戏攻略的普通话讲解，请用简体中文输出，加上标点。"
    segments, info = model.transcribe(
        str(audio),
        language=language,
        beam_size=5,
        vad_filter=True,
        vad_parameters={"min_silence_duration_ms": 500},
        initial_prompt=prompt,
        condition_on_previous_text=False,
    )
    out = []
    dropped = 0
    for seg in segments:
        text = _to_simplified(seg.text.strip())
        if not text:
            continue
        duration = float(seg.end) - float(seg.start)
        if getattr(seg, "no_speech_prob", 0) > 0.8 and duration > 4:
            dropped += 1
            continue
        if _looks_hallucinated(text, duration):
            dropped += 1
            continue
        out.append(
            {"i": len(out), "start": float(seg.start), "end": float(seg.end), "text": text}
        )
    if dropped:
        log(f"  丢弃 {dropped} 段疑似幻觉（音乐/静音）")

    # whisper 的段落往往很碎（一两秒一条），先合并成便于阅读和配图的段落，
    # 既省 token 也让「步骤」不会细到没法写。
    merged = _merge_into_segments(out, max_chars=50, max_gap=1.2, max_dur=14.0)
    log(f"  识别到 {len(merged)} 段（原始 {len(out)} 段），语言={info.language}")
    return merged


def transcribe(
    meta: dict,
    work: Path,
    *,
    whisper_model: str = "small",
    language: str | None = None,
    force: bool = False,
) -> dict:
    cache = work / "transcript.json"
    if cache.exists() and not force:
        data = read_json(cache)
        if data and data.get("segments"):
            log(f"  复用已有转写：{len(data['segments'])} 段（来源 {data.get('source')}）")
            return data

    segments: list[dict] = []
    source = ""

    for sub in meta.get("subs") or []:
        path = Path(sub)
        if not path.exists():
            continue
        cues = parse_subtitle_file(path)
        if len(cues) >= 3:
            segments = _merge_into_segments(cues)
            source = f"subtitle:{path.name}"
            log(f"  使用字幕 {path.name}：{len(segments)} 段")
            break

    if not segments:
        if language is None:
            language = "zh"
        audio = extract_audio(Path(meta["video"]), work, force=force)
        segments = _whisper_segments(
            audio, whisper_model, language, title_hint=meta.get("title")
        )
        source = f"whisper:{whisper_model}"

    # 没有语音解说的攻略视频很常见（纯字幕/纯画面+BGM）。
    # 这里不当失败：返回空 segments，后面会退化成"按画面组织"。
    if not segments:
        log("  没有拿到语音内容。这类视频（纯字幕/纯画面）也支持，稍后用画面来组织攻略。")
        segments = []
        source = source or "none"

    data = {
        "source": source,
        "duration": meta.get("duration", 0),
        "segments": segments,
    }
    write_json(cache, data)
    return data
