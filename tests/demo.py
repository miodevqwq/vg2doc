"""生成一份视觉样例：合成截图 + 手写 storyboard → 渲染 HTML → headless 截图。

仅用于开发期检查排版，不参与正式流程。
"""

from __future__ import annotations

import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from vg2doc import render  # noqa: E402

EDGE = r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe"

CHAPTERS = [
    {
        "title": "进入遗迹",
        "summary": "从篝火出发，沿左侧通道抵达遗迹正门。",
        "steps": [
            {
                "text": "离开篝火后不要直走，先转向左侧的断墙。",
                "bullets": ["断墙后有两只巡逻的守卫，等它们走远再动"],
                "caption": "从篝火左转，贴着断墙走",
            },
            {
                "text": "贴着墙根前进，避开正门的弩炮射界。",
                "bullets": [],
                "caption": "弩炮的红色扇形是射界范围",
            },
            {
                "text": "在正门右侧的凹槽处翻滚进去，里面是第一个存档点。",
                "bullets": ["存档点旁有 2 个回复道具"],
                "caption": "凹槽很窄，需要翻滚进入",
            },
        ],
    },
    {
        "title": "第一个 Boss：石像守卫",
        "summary": "绕后打腿，二阶段躲开地面震波。",
        "steps": [
            {
                "text": "开局先绕到它右后方，砍右腿的关节。",
                "bullets": ["正面硬拼会被盾击打飞", "每次砍两刀就后撤"],
                "caption": "右腿关节是它的弱点",
            },
            {
                "text": "血量过半后会站起来砸地，看到抬手立刻远离。",
                "bullets": ["震波有三圈，间隔约 0.8 秒"],
                "caption": "抬手动作持续约 1 秒",
            },
            {
                "text": "震波结束后有 3 秒硬直，这是主要输出窗口。",
                "bullets": [],
                "caption": "硬直期间打腿，别打躯干",
            },
        ],
    },
    {
        "title": "通往下一区域",
        "summary": "从 Boss 场地后方的升降机下去。",
        "steps": [
            {
                "text": "打完后先别急着走，场地左侧有个隐藏宝箱。",
                "bullets": ["宝箱里是强化石，前期很关键"],
                "caption": "宝箱藏在左墙的碎石堆后",
            },
            {
                "text": "回到场地中央踩下升降机开关，进入下一区域。",
                "bullets": [],
                "caption": "开关在中央地砖上",
            },
        ],
    },
]


def synth_image(path: Path, idx: int, label: str) -> None:
    from PIL import Image, ImageDraw

    w, h = 960, 540
    img = Image.new("RGB", (w, h))
    d = ImageDraw.Draw(img)
    for y in range(h):
        t = y / h
        d.line(
            [(0, y), (w, y)],
            fill=(int(28 + 40 * t), int(30 + 34 * t), int(38 + 30 * t)),
        )
    # 地面与墙体
    d.polygon([(0, 380), (w, 330), (w, h), (0, h)], fill=(52, 48, 44))
    d.rectangle([80, 150, 380, 380], fill=(74, 68, 60))
    d.rectangle([520, 200, 880, 400], fill=(64, 60, 55))
    # 角色
    d.ellipse([430, 300, 500, 370], fill=(196, 176, 120))
    # HUD
    d.rectangle([0, 0, w, 34], fill=(18, 18, 20))
    d.text((16, 10), "HP  ████████████░░░░", fill=(180, 60, 50))
    d.text((760, 10), f"FRAME {idx:02d}", fill=(150, 150, 150))
    d.text((30, h - 40), label, fill=(210, 205, 190))
    img.save(path, quality=88)


def main() -> int:
    tmp = Path(tempfile.mkdtemp(prefix="vg2doc-demo-"))
    work = tmp / "work"
    (work / "frames").mkdir(parents=True)

    chapters = []
    fig_no = 0
    for ci, ch in enumerate(CHAPTERS, 1):
        steps = []
        for si, st in enumerate(ch["steps"], 1):
            fig_no += 1
            fid = f"{fig_no:04d}"
            synth_image(work / "frames" / f"{fid}.jpg", fig_no, st["caption"])
            steps.append(
                {
                    "id": f"c{ci}-s{si}",
                    "text": st["text"],
                    "bullets": st["bullets"],
                    "caption": st["caption"],
                    "start": 0.0,
                    "end": 0.0,
                    "figures": [{"id": fid, "t": 0.0, "file": f"frames/{fid}.jpg"}],
                }
            )
        chapters.append(
            {"id": f"c{ci}", "title": ch["title"], "summary": ch["summary"], "steps": steps}
        )

    storyboard = {"chapters": chapters}
    meta = {
        "title": "遗迹入口到升降机：全程图文攻略",
        "uploader": "示例 UP 主",
        "duration": 642,
        "url": "",
        "description": "这条路线能在 11 分钟内跑完，全程只打一个 Boss。",
    }

    target = render.render(
        meta,
        storyboard,
        work,
        tmp,
        lede="从篝火到升降机的最短路线，含第一个 Boss 的绕后打法。",
    )
    print(f"HTML: {target}")

    png = tmp / "preview.png"
    subprocess.run(
        [
            EDGE,
            "--headless=new",
            "--disable-gpu",
            "--hide-scrollbars",
            f"--screenshot={png}",
            "--window-size=900,3200",
            target.as_uri(),
        ],
        check=False,
        capture_output=True,
    )
    print(f"PNG : {png}  exists={png.exists()}")
    print(f"DIR : {tmp}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
