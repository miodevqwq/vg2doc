"""LLM 路径的单元测试：用本地 mock 服务，验证对脏输出的容错。"""

from __future__ import annotations

import json
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass

from vg2doc import outline  # noqa: E402

# 故意做脏：seg 99 不存在、seg 2 出现在 seg 4 之后（时间倒退）、缺 caption
CANNED = {
    "chapters": [
        {
            "title": "第一章",
            "summary": "测试",
            "steps": [
                {"seg": 0, "text": "先往前走", "bullets": ["注意落石"], "caption": "前方通道"},
                {"seg": 99, "text": "这一条应该被丢掉", "bullets": [], "caption": ""},
                {"seg": 4, "text": "然后翻滚", "bullets": [], "caption": "翻滚时机"},
                {"seg": 2, "text": "时间倒退的步骤", "bullets": [], "caption": ""},
                {"seg": 5, "text": "最后存档", "bullets": [], "caption": ""},
            ],
        },
        {"title": "空章节", "summary": "", "steps": []},
    ]
}


class Handler(BaseHTTPRequestHandler):
    def do_POST(self):  # noqa: N802
        length = int(self.headers.get("Content-Length", 0))
        body = json.loads(self.rfile.read(length))
        assert body["response_format"]["type"] == "json_object"
        assert self.headers["Authorization"].startswith("Bearer ")
        payload = {
            "choices": [
                {"message": {"content": "```json\n" + json.dumps(CANNED, ensure_ascii=False) + "\n```"}}
            ]
        }
        raw = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def log_message(self, *args):
        pass


def main() -> int:
    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    port = server.server_address[1]
    threading.Thread(target=server.serve_forever, daemon=True).start()

    segments = [
        {"i": 0, "start": 0.0, "end": 5.0, "text": "我们从篝火出发"},
        {"i": 1, "start": 5.0, "end": 10.0, "text": "前面有两只守卫"},
        {"i": 2, "start": 10.0, "end": 15.0, "text": "贴着左边墙走过去"},
        {"i": 3, "start": 15.0, "end": 20.0, "text": "不要跑，会引怪"},
        {"i": 4, "start": 20.0, "end": 25.0, "text": "到门口向右翻滚"},
        {"i": 5, "start": 25.0, "end": 30.0, "text": "里面有存档点"},
    ]
    frames = {
        "frames": [
            {"id": "0000", "t": 2.0, "file": "frames/0000.jpg", "score": 10.0},
            {"id": "0001", "t": 7.0, "file": "frames/0001.jpg", "score": 30.0},
            {"id": "0002", "t": 12.0, "file": "frames/0002.jpg", "score": 20.0},
            {"id": "0003", "t": 22.0, "file": "frames/0003.jpg", "score": 25.0},
            {"id": "0004", "t": 27.0, "file": "frames/0004.jpg", "score": 15.0},
        ]
    }
    meta = {"title": "t", "duration": 30.0}

    sb = outline.build_storyboard(
        meta,
        {"segments": segments, "duration": 30.0},
        frames,
        llm_base=f"http://127.0.0.1:{port}/v1",
        llm_key="test-key",
        llm_model="mock",
        use_llm=True,
    )
    server.shutdown()

    chapters = sb["chapters"]
    print(f"章节数：{len(chapters)}（空章节应被丢弃）")
    assert len(chapters) == 1, chapters

    steps = chapters[0]["steps"]
    segs = [s["seg"] for s in steps]
    print(f"步骤 seg 序列：{segs}")
    assert 99 not in segs, "不存在的 seg 未被过滤"
    assert segs == sorted(segs), "步骤没有按时间排序"
    assert len(set(segs)) == len(segs), "步骤重复"

    for step in steps:
        figs = step.get("figures") or []
        assert figs, f"步骤 {step['seg']} 没有配图"
        for fig in figs:
            assert step["start"] - 1.0 <= fig["t"] <= step["end"] + 0.5, (
                f"配图时间 {fig['t']} 不在步骤窗口 [{step['start']}, {step['end']}] 内"
            )
        # 图注允许为空：模型没写就留空，渲染时只显示「图 N · 时间」。
        # 但绝不允许把步骤正文当图注——那是"怎么做"，不是"画面里有什么"。
        assert step["caption"] != step["text"], "图注被步骤正文顶替了"

    windows = [(s["start"], s["end"]) for s in steps]
    for (a, b), (c, d) in zip(windows, windows[1:]):
        assert b <= c + 1e-6, f"步骤时间窗重叠：{windows}"
    print(f"时间窗：{[(round(a,1), round(b,1)) for a, b in windows]}")

    print("\nOK  LLM 路径容错正常")
    return 0


if __name__ == "__main__":
    sys.exit(main())
