"""命令行入口：一条命令把视频变成图文攻略。"""

from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

from . import acquire as acquire_mod
from . import frames as frames_mod
from . import outline as outline_mod
from . import render as render_mod
from . import transcribe as transcribe_mod
from . import vision as vision_mod
from . import __version__
from .util import StepError, ensure_utf8_stdio, log, read_json, slugify, warn

STAGES = ["acquire", "transcribe", "frames", "vision", "outline", "render"]


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="vg2doc",
        description="把任意视频攻略转成旧式图文攻略（HTML 单页）。",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=(
            "例子：\n"
            "  python -m vg2doc https://www.bilibili.com/video/BV1xx411c7mD -o out/demo\n"
            "  python -m vg2doc .\\录屏.mp4 -o out/local --whisper-model small\n"
            "  python -m vg2doc <url> -o out/x --no-llm      # 只出时间轴，不调用模型\n"
        ),
    )
    p.add_argument("-V", "--version", action="version", version=f"vg2doc {__version__}")
    p.add_argument("src", help="视频 URL（B 站 / YouTube 等）或本地视频文件路径")
    p.add_argument("-o", "--out", help="输出目录（默认 out/<标题>）")

    g = p.add_argument_group("获取")
    g.add_argument("--max-height", type=int, default=1080, help="下载分辨率上限")
    g.add_argument("--cookies-from-browser", help="从浏览器读 cookie，如 chrome / edge")
    g.add_argument("--cookies", help="cookies.txt 路径（B 站会员/字幕常用）")
    g.add_argument("--ipv6", action="store_true", help="允许走 IPv6（默认强制 IPv4，避开无路由的 IPv6）")
    g.add_argument("--prefer-avc", action="store_true",
                   help="优先下 H.264（浏览器只能解这个；B 站同分辨率常同时有 HEVC）")

    g2 = p.add_argument_group("转写")
    g2.add_argument("--whisper-model", default="small", help="faster-whisper 模型：tiny/base/small/medium/large-v3")
    g2.add_argument("--lang", default=None, help="语言代码，默认自动（中文用 zh）")

    g3 = p.add_argument_group("取帧")
    g3.add_argument("--scene-threshold", type=float, default=0.28, help="场景切换阈值，越小越敏感")
    g3.add_argument("--sample-every", type=float, default=4.0, help="均匀采样间隔（秒）")
    g3.add_argument("--max-frames", type=int, default=90, help="最多保留多少张候选帧")
    g3.add_argument("--width", type=int, default=960, help="导出图片宽度")

    g4 = p.add_argument_group("视觉标注（本地 Qwen3-VL）")
    g4.add_argument("--vision-url", default=os.environ.get("VG2DOC_VISION_URL", vision_mod.DEFAULT_URL),
                    help="OpenAI 兼容的视觉接口地址")
    g4.add_argument("--vision-model", default=os.environ.get("VG2DOC_VISION_MODEL", vision_mod.DEFAULT_MODEL))
    g4.add_argument("--vision-key", default=os.environ.get("VG2DOC_VISION_KEY"),
                    help="视觉接口的 key，留空则复用 --api-key")
    g4.add_argument("--vision-max-side", type=int, default=640, help="送进模型的图片最长边")
    g4.add_argument("--vision-limit", type=int, default=None, help="只标注前 N 帧（调试用）")
    g4.add_argument("--no-vision", action="store_true", help="跳过视觉标注，图注退回按解说词生成")

    g5 = p.add_argument_group("成文")
    g5.add_argument("--api-base", default=os.environ.get("VG2DOC_API_BASE", outline_mod.DEFAULT_BASE))
    g5.add_argument("--api-key", default=os.environ.get("VG2DOC_API_KEY") or os.environ.get("DEEPSEEK_API_KEY"))
    g5.add_argument("--model", default=os.environ.get("VG2DOC_MODEL", outline_mod.DEFAULT_MODEL))
    g5.add_argument("--no-llm", action="store_true", help="不调用大模型，只做时间轴整理")
    g5.add_argument("--no-think", action="store_true",
                    help="成文时关闭思考模式（更快更省，配图/图注可能略糙）")
    g5.add_argument("--no-one-pass", action="store_true",
                    help="关闭「一次成文」（图文同模型时默认开启：直接看图写，省 token 且细节不丢）")
    g5.add_argument("--title", help="覆盖攻略标题")
    g5.add_argument("--lede", help="覆盖导语")

    g6 = p.add_argument_group("其他")
    g6.add_argument("--force", action="store_true", help="忽略缓存，全部重跑")
    g6.add_argument("--stop-after", choices=STAGES, help="只跑到某个阶段")
    g6.add_argument("--clean", action="store_true", help="成功后删掉视频和音轨，只留攻略与截图")
    return p


def main(argv: list[str] | None = None) -> int:
    ensure_utf8_stdio()
    args = build_parser().parse_args(argv)

    try:
        work_root = Path(args.out) if args.out else None

        # 获取阶段需要先有目录名，用 URL 尾部或文件名兜底
        if work_root is None:
            guess = Path(args.src).stem if not acquire_mod.is_url(args.src) else args.src
            work_root = Path("out") / slugify(guess)
        work_root = work_root.resolve()
        work = work_root / "work"
        work.mkdir(parents=True, exist_ok=True)

        log(f"== 工作目录 {work_root}")

        log("[1/6] 获取视频")
        meta = acquire_mod.acquire(
            args.src,
            work,
            max_height=args.max_height,
            cookies_from_browser=args.cookies_from_browser,
            cookies_file=args.cookies,
            ipv6=args.ipv6,
            prefer_avc=args.prefer_avc,
            force=args.force,
        )
        if args.stop_after == "acquire":
            return 0

        log("[2/6] 转写")
        transcript = transcribe_mod.transcribe(
            meta,
            work,
            whisper_model=args.whisper_model,
            language=args.lang,
            force=args.force,
        )
        if args.stop_after == "transcribe":
            return 0

        log("[3/6] 抽取关键帧")
        frame_data = frames_mod.frames(
            meta,
            work,
            threshold=args.scene_threshold,
            sample_every=args.sample_every,
            max_frames=args.max_frames,
            width=args.width,
            force=args.force,
        )
        if args.stop_after == "frames":
            return 0

        # 图文同模型时跳过逐帧标注：成文那一步直接把原图发给模型。
        same_model = (args.vision_model or "") == (args.model or "")
        if same_model and not args.no_vision and not args.no_one_pass:
            log("[4/6] 视觉标注 —— 跳过（图文同模型，成文时直接看图）")
        elif not args.no_vision:
            log("[4/6] 视觉标注")
            try:
                frame_data = vision_mod.annotate(
                    frame_data,
                    work,
                    url=args.vision_url,
                    model=args.vision_model,
                    key=args.vision_key or args.api_key or "",
                    max_side=args.vision_max_side,
                    limit=args.vision_limit,
                    force=args.force,
                )
            except StepError as exc:
                warn(f"{exc}  图注将退回按解说词生成。")
        else:
            log("[4/6] 视觉标注（已跳过）")
        if args.stop_after == "vision":
            return 0

        log("[5/6] 结构化")
        storyboard_path = work / "storyboard.json"
        if storyboard_path.exists() and not args.force:
            storyboard = read_json(storyboard_path)
            log("  复用已有 storyboard")
        else:
            # 视觉模型和成文模型是同一个时，可以跳过「逐帧转文字」，
            # 直接把原图和讲解一起发给它，省 token 且细节不丢。
            same_model = (args.vision_model or "") == (args.model or "") and not args.no_vision
            one_pass = same_model and not args.no_one_pass
            if one_pass:
                log("  一次成文：图文同模型，跳过逐帧标注，成文时直接看图")
            storyboard = outline_mod.build_storyboard(
                meta,
                transcript,
                frame_data,
                llm_base=args.api_base,
                llm_key=args.api_key or "",
                llm_model=args.model,
                use_llm=not args.no_llm,
                thinking=not args.no_think,
                one_pass=one_pass,
                image_max_side=args.vision_max_side,
            )
            from .util import write_json

            write_json(storyboard_path, storyboard)
        if args.stop_after == "outline":
            return 0

        log("[6/6] 渲染")
        target = render_mod.render(
            meta,
            storyboard,
            work,
            work_root,
            title=args.title,
            lede=args.lede,
        )
        log(f"完成：{target}")

        # 默认保留视频：改完 storyboard.json 再渲染时不必重新下载。
        if args.clean:
            for name in ("video.mp4", "video.mkv", "video.webm", "audio.wav"):
                victim = work / name
                if victim.exists():
                    victim.unlink()
            log("  已清理视频与音轨")
        return 0
    except StepError as exc:
        warn(str(exc))
        return 2
    except KeyboardInterrupt:
        warn("已中断")
        return 130
