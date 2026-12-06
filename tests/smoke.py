"""不依赖外部组件的冒烟测试：字幕解析 + 结构化 + 渲染。"""

from __future__ import annotations

import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass

from vg2doc import outline, render, transcribe  # noqa: E402
from vg2doc.util import read_json, write_json  # noqa: E402

VTT = """WEBVTT
Kind: captions
Language: zh

00:00:00.000 --> 00:00:03.000 align:start position:0%
大家好<00:00:00.500><c>今天</c><00:00:01.000><c>做</c>

00:00:03.000 --> 00:00:06.000 align:start position:0%
大家好今天做
这期讲第一个 Boss

00:00:06.000 --> 00:00:09.000 align:start position:0%
这期讲第一个 Boss
先贴着左边墙走

00:00:09.000 --> 00:00:12.000 align:start position:0%
先贴着左边墙走
躲开落石再翻滚

00:00:12.000 --> 00:00:15.000 align:start position:0%
躲开落石再翻滚
到门口记得存档
"""


def make_frame(work: Path, fid: str, t: float, score: float) -> dict:
    path = work / "frames" / f"{fid}.jpg"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"\xff\xd8\xff\xe0" + b"\x00" * 64 + b"\xff\xd9")
    return {"id": fid, "t": t, "file": f"frames/{fid}.jpg", "score": score, "hash": 0}


def main() -> int:
    # 固定落在仓库内的 .tmp/（已 gitignore）。不用系统临时目录，
    # 因为某些受限环境下 tempfile 会退化到当前目录，把产物撒进仓库根目录。
    tmp_root = Path(__file__).resolve().parents[1] / ".tmp"
    tmp_root.mkdir(exist_ok=True)
    tmp = Path(tempfile.mkdtemp(prefix="vg2doc-smoke-", dir=tmp_root))
    work = tmp / "work"
    work.mkdir(parents=True)

    vtt = work / "video.zh.vtt"
    vtt.write_text(VTT, encoding="utf-8")

    cues = transcribe.parse_subtitle_file(vtt)
    segments = transcribe._merge_into_segments(cues)
    print(f"[1] 解析字幕：{len(cues)} 条 cue → {len(segments)} 段")
    for seg in segments:
        print(f"    {seg['i']} {seg['start']:6.2f}-{seg['end']:6.2f}  {seg['text']}")
    assert len(segments) >= 3, "字幕合并结果太少"
    joined = "".join(s["text"] for s in segments)
    assert joined.count("大家好今天做") <= 1, "滚动字幕未去重"
    assert len(joined) < 80, f"字幕疑似重复膨胀：{len(joined)} 字"

    transcript = {"source": "test", "duration": 15.0, "segments": segments}
    write_json(work / "transcript.json", transcript)

    frames = {
        "width": 960,
        "duration": 15.0,
        "frames": [
            make_frame(work, "0000", 1.0, 10.0),
            make_frame(work, "0001", 4.5, 30.0),
            make_frame(work, "0002", 7.5, 20.0),
            make_frame(work, "0003", 10.5, 25.0),
            make_frame(work, "0004", 13.5, 15.0),
        ],
    }

    meta = {"title": "测试攻略", "duration": 15.0, "uploader": "测试 UP", "url": ""}
    sb = outline.build_storyboard(
        meta, transcript, frames, llm_base="", llm_key="", llm_model="", use_llm=False
    )
    print(f"[2] 结构化（无 LLM）：{len(sb['chapters'])} 章")
    total_figs = sum(len(s.get("figures") or []) for c in sb["chapters"] for s in c["steps"])
    print(f"    配图 {total_figs} 张")
    assert total_figs > 0, "没有配上图"

    target = render.render(meta, sb, work, tmp)
    html = target.read_text(encoding="utf-8")
    print(f"[3] 渲染：{target}  {len(html)} 字符")
    for token in ("%%TITLE%%", "%%BODY%%", "%%TOC%%"):
        assert token not in html, f"模板占位符未替换：{token}"
    assert "图 1" in html, "没有图注编号"
    assert "<figure>" in html, "没有 figure"

    saved = read_json(tmp / "storyboard.json")
    assert saved and saved["chapters"], "storyboard.json 未写出"

    print(f"\nOK  产物在 {tmp}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
