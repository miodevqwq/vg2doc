import re
import sys

sys.stdout.reconfigure(encoding="utf-8")

def dump(path, label, limit=None):
    s = open(path, encoding="utf-8", errors="replace").read()
    body = re.search(r"<body[^>]*>([\s\S]*)</body>", s).group(1)
    # 顺序遍历 h2 / p.lead / figcaption
    toks = re.findall(
        r'<h2[^>]*>([\s\S]*?)</h2>|<p class="lead"[^>]*>([\s\S]*?)</p>|<figcaption[^>]*>([\s\S]*?)</figcaption>',
        body,
    )
    print("=" * 78)
    print(label, "  —", path)
    n = 0
    for h2, p, cap in toks:
        clean = lambda x: re.sub(r"\s+", " ", re.sub(r"<[^>]+>", "", x)).strip()
        if h2:
            print("\n## " + clean(h2))
        elif cap:
            c = clean(cap)
            print("   [图] " + c[:100])
        elif p:
            n += 1
            if limit and n > limit:
                print("   …")
                break
            print(f"   {n:02d}. " + clean(p)[:100])

dump(r"C:\Users\1\Downloads\艾尔登法环：指纹石盾的获取详解图文攻略 (1).html", "新版(DeepSeek)")
dump(r"C:\Users\1\Documents\deepseek-harness\default-workspace\vg2doc\out\erdtree-shield\guide.html", "旧版(Qwen3VL)")
