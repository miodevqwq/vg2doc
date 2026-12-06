"""渲染阶段：把 storyboard 渲染成一张老派风格的 HTML 图文攻略。"""

from __future__ import annotations

import html
import re
import shutil
from datetime import datetime
from pathlib import Path
from urllib.parse import urlsplit

from .util import hhmmss, log, write_json

TEMPLATE = r"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>%%TITLE%% · 图文攻略</title>
<style>
  :root{
    --ink:#1c1a17; --ink-2:#4a453d; --ink-3:#7a7368;
    --paper:#fdfcf8; --rule:#d8d2c4; --accent:#8b2f1d; --mark:#f2e9d8;
  }
  *{box-sizing:border-box}
  body{
    margin:0; background:#efece3; color:var(--ink);
    font-family:"Songti SC","SimSun","Noto Serif CJK SC",Georgia,serif;
    font-size:16px; line-height:1.85; text-align:justify;
  }
  .sheet{
    max-width:780px; margin:0 auto; background:var(--paper);
    padding:56px 64px 72px; box-shadow:0 1px 0 var(--rule),0 18px 48px rgba(0,0,0,.08);
  }
  header.masthead{border-bottom:3px double var(--ink); padding-bottom:22px; margin-bottom:30px}
  .kicker{
    font-family:ui-monospace,Consolas,monospace; font-size:11px; letter-spacing:.22em;
    text-transform:uppercase; color:var(--accent); margin-bottom:14px;
  }
  h1{font-size:31px; line-height:1.35; margin:0 0 12px; font-weight:700; letter-spacing:.01em}
  .byline{font-size:13px; color:var(--ink-3); font-family:ui-monospace,Consolas,monospace}
  .byline span+span::before{content:" / "; color:var(--rule)}
  .lede{
    margin:22px 0 0; padding:14px 18px; background:var(--mark);
    border-left:4px solid var(--accent); font-size:15px; color:var(--ink-2);
  }
  nav.toc{border:1px solid var(--rule); padding:18px 24px; margin:0 0 42px; background:#fff}
  nav.toc h2{
    font-size:12px; letter-spacing:.18em; margin:0 0 12px; color:var(--ink-3);
    font-family:ui-monospace,Consolas,monospace; font-weight:600; text-transform:uppercase;
  }
  nav.toc ol{margin:0; padding-left:1.4em; font-size:14.5px}
  nav.toc li{margin:5px 0}
  nav.toc a{color:var(--ink); text-decoration:none; border-bottom:1px dotted var(--rule)}
  nav.toc a:hover{color:var(--accent); border-bottom-color:var(--accent)}
  nav.toc .cnt{color:var(--ink-3); font-size:12px; margin-left:6px}
  section.chapter{margin:0 0 54px; counter-reset:step}
  section.chapter>h2{
    font-size:22px; margin:0 0 6px; padding-bottom:10px; border-bottom:1px solid var(--rule);
  }
  section.chapter>h2 .no{
    color:var(--accent); font-family:ui-monospace,Consolas,monospace;
    font-size:15px; margin-right:10px; letter-spacing:.05em;
  }
  .chapter-sum{color:var(--ink-3); font-size:14px; margin:10px 0 26px; font-style:italic}
  .step{margin:0 0 30px; counter-increment:step}
  .step .lead{position:relative; padding-left:2.4em; font-size:16.5px; font-weight:700}
  .step .lead::before{
    content:counter(step); position:absolute; left:0; top:.05em;
    width:1.7em; height:1.7em; line-height:1.7em; text-align:center;
    background:var(--ink); color:var(--paper); border-radius:50%;
    font-family:ui-monospace,Consolas,monospace; font-size:12px; font-weight:600;
  }
  .step ul{margin:10px 0 0 2.4em; padding:0; list-style:none}
  .step ul li{position:relative; padding-left:1.1em; color:var(--ink-2); font-size:15px; margin:4px 0}
  .step ul li::before{content:"▪"; position:absolute; left:0; color:var(--accent); font-size:11px; top:.35em}
  figure{margin:16px 0 0 2.4em}
  figure img{
    display:block; width:auto; max-width:100%; max-height:72vh;
    margin:0 auto; border:1px solid var(--rule); background:#000;
  }
  figcaption{
    font-size:12.5px; color:var(--ink-3); margin-top:8px; text-align:center;
    font-family:ui-monospace,Consolas,monospace; line-height:1.6;
  }
  figcaption .fno{color:var(--ink-2); font-weight:600}
  figcaption .ts{color:var(--rule); margin:0 .45em}
  figcaption .ts::before{content:"▸ "}
  .back{font-size:12px; text-align:right; margin-top:14px}
  .back a{color:var(--ink-3); text-decoration:none; font-family:ui-monospace,Consolas,monospace}
  .back a:hover{color:var(--accent)}
  footer.colophon{
    border-top:3px double var(--ink); margin-top:20px; padding-top:18px;
    font-size:12px; color:var(--ink-3); font-family:ui-monospace,Consolas,monospace;
    text-align:left; line-height:1.8;
  }
  footer.colophon .row{margin:3px 0}
  footer.colophon a{
    color:var(--ink-3); text-decoration:none;
    word-break:break-all; overflow-wrap:anywhere;
  }
  footer.colophon a:hover{color:var(--accent); text-decoration:underline;}
  @media (max-width:640px){
    .sheet{padding:32px 22px 48px}
    h1{font-size:24px}
    figure,.step ul{margin-left:0}
  }
  @media print{
    body{background:#fff}
    .sheet{box-shadow:none; max-width:none; padding:0}
    nav.toc .back{display:none}
    .step,figure{break-inside:avoid}
  }
</style>
</head>
<body>
<div class="sheet">
  <header class="masthead" id="top">
    <div class="kicker">图文攻略 · 由视频整理</div>
    <h1>%%TITLE%%</h1>
    <div class="byline">%%BYLINE%%</div>
    %%LEDE%%
  </header>

  <nav class="toc">
    <h2>目录</h2>
    <ol>
%%TOC%%
    </ol>
  </nav>

%%BODY%%

  <footer class="colophon">
%%SOURCE%%
    <div class="row">整理于 %%DATE%%</div>
  </footer>
</div>
</body>
</html>
"""


def _esc(text: str) -> str:
    return html.escape(text or "", quote=False)


def _short_url(url: str) -> str:
    """B 站分享链接带一大串追踪参数，页脚只显示干净的主地址。"""
    try:
        parts = urlsplit(url)
    except ValueError:
        return url
    if not parts.netloc:
        return url
    return f"{parts.scheme}://{parts.netloc}{parts.path}"


def _usable_lede(text: str | None, title: str = "") -> str:
    """视频简介常以「-」、空行、标题复读或推广语开头，这些都不能当导语。"""
    if not text:
        return ""
    norm_title = re.sub(r"\s+", "", title or "")
    for line in text.strip().splitlines():
        line = line.strip().strip("-—·•*　 ")
        if len(line) < 8:
            continue
        if line.startswith(("http", "关注", "点赞", "投币", "B站", "b站")):
            continue
        # 简介第一行经常就是把标题又抄了一遍，跳过
        norm_line = re.sub(r"\s+", "", line)
        if norm_title and (norm_line in norm_title or norm_title in norm_line):
            continue
        return line[:120]
    return ""


def render(
    meta: dict,
    storyboard: dict,
    work: Path,
    out: Path,
    *,
    title: str | None = None,
    lede: str | None = None,
) -> Path:
    out.mkdir(parents=True, exist_ok=True)
    assets = out / "assets"
    assets.mkdir(exist_ok=True)

    # 清掉上一次渲染留下的、这次不再引用的截图
    needed = {
        f"{fig['id']}.jpg"
        for chapter in (storyboard.get("chapters") or [])
        for step in chapter["steps"]
        for fig in (step.get("figures") or [])
    }
    for stale in assets.glob("*.jpg"):
        if stale.name not in needed:
            stale.unlink()

    title = title or meta.get("title") or "视频图文攻略"
    chapters = storyboard.get("chapters") or []

    byline = []
    if meta.get("uploader"):
        byline.append(f"原视频 UP 主：{_esc(meta['uploader'])}")
    if meta.get("duration"):
        d = int(meta["duration"])
        byline.append(f"时长 {d // 60} 分 {d % 60} 秒")
    byline.append(f"共 {len(chapters)} 章")
    byline.append(f"{sum(len(c['steps']) for c in chapters)} 步")

    lede_html = ""
    if lede:
        lede_html = f'<p class="lede">{_esc(lede)}</p>'
    else:
        desc_lede = _usable_lede(meta.get("description"), title)
        if desc_lede:
            lede_html = f'<p class="lede">{_esc(desc_lede)}</p>'

    toc = []
    for chapter in chapters:
        cnt = len(chapter["steps"])
        toc.append(
            f'      <li><a href="#{chapter["id"]}">{_esc(chapter["title"])}</a>'
            f'<span class="cnt">{cnt} 步</span></li>'
        )

    body = []
    fig_no = 0
    for ci, chapter in enumerate(chapters, 1):
        body.append(f'  <section class="chapter" id="{chapter["id"]}">')
        body.append(
            f'    <h2><span class="no">{ci:02d}</span>{_esc(chapter["title"])}</h2>'
        )
        if chapter.get("summary"):
            body.append(f'    <p class="chapter-sum">{_esc(chapter["summary"])}</p>')
        for step in chapter["steps"]:
            body.append('    <div class="step">')
            body.append(f'      <p class="lead">{_esc(step["text"])}</p>')
            if step.get("bullets"):
                body.append("      <ul>")
                for b in step["bullets"]:
                    body.append(f"        <li>{_esc(b)}</li>")
                body.append("      </ul>")
            for fig in step.get("figures") or []:
                src = work / fig["file"]
                if not src.exists():
                    continue
                dst_name = f"{fig['id']}.jpg"
                dst = assets / dst_name
                if not dst.exists():
                    shutil.copyfile(src, dst)
                fig_no += 1
                caption = step.get("caption") or step["text"][:22]
                stamp = hhmmss(float(fig.get("t") or 0))
                body.append("      <figure>")
                body.append(
                    f'        <img src="assets/{dst_name}" alt="{_esc(caption)}" loading="lazy">'
                )
                body.append(
                    f'        <figcaption><span class="fno">图 {fig_no}</span>'
                    f'<span class="ts">{stamp}</span>{_esc(caption)}</figcaption>'
                )
                body.append("      </figure>")
            body.append("    </div>")
        body.append(f'    <p class="back"><a href="#top">↑ 回到目录</a></p>')
        body.append("  </section>")

    source = ""
    if meta.get("url"):
        full = meta["url"]
        short = _short_url(full)
        source = (
            f'<div class="row">原视频：'
            f'<a href="{html.escape(full)}">{html.escape(short)}</a></div>'
        )

    page = (
        TEMPLATE.replace("%%TITLE%%", _esc(title))
        .replace("%%BYLINE%%", "".join(f"<span>{b}</span>" for b in byline))
        .replace("%%LEDE%%", lede_html)
        .replace("%%TOC%%", "\n".join(toc))
        .replace("%%BODY%%", "\n".join(body))
        .replace("%%SOURCE%%", source or '<div class="row">来源：视频整理</div>')
        .replace("%%DATE%%", datetime.now().strftime("%Y-%m-%d"))
    )

    target = out / "guide.html"
    target.write_text(page, encoding="utf-8")
    write_json(out / "storyboard.json", storyboard)
    log(f"  已生成 {target}（{fig_no} 张图）")
    return target
