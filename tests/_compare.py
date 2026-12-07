import re
import sys
import base64
import struct
import os

sys.stdout.reconfigure(encoding="utf-8")

FILES = {
    "新版(网页/DeepSeek)": r"C:\Users\1\Downloads\艾尔登法环：指纹石盾的获取详解图文攻略 (1).html",
    "旧版(CLI/Qwen3VL)": r"C:\Users\1\Documents\deepseek-harness\default-workspace\vg2doc\out\erdtree-shield\guide.html",
}


def jpeg_size(raw: bytes):
    i = 2
    while i < len(raw) - 9:
        if raw[i] != 0xFF:
            i += 1
            continue
        m = raw[i + 1]
        if m in (0xC0, 0xC1, 0xC2, 0xC3, 0xC5, 0xC6, 0xC7, 0xC9, 0xCA, 0xCB, 0xCD, 0xCE, 0xCF):
            h, w = struct.unpack(">HH", raw[i + 5 : i + 9])
            return w, h
        if m in (0xD8, 0xD9) or 0xD0 <= m <= 0xD7:
            i += 2
            continue
        ln = struct.unpack(">H", raw[i + 2 : i + 4])[0]
        i += 2 + ln
    return None


def png_size(raw: bytes):
    if raw[:8] == b"\x89PNG\r\n\x1a\n":
        w, h = struct.unpack(">II", raw[16:24])
        return w, h
    return None


for label, path in FILES.items():
    print("=" * 70)
    print(label)
    print("  路径:", path)
    if not os.path.exists(path):
        print("  ✗ 文件不存在")
        continue
    size_mb = os.path.getsize(path) / 1048576
    s = open(path, encoding="utf-8", errors="replace").read()

    imgs = re.findall(r'data:image/([a-z]+);base64,([A-Za-z0-9+/=]+)', s)
    print(f"  文件大小: {size_mb:.2f} MB   图片数: {len(imgs)}")

    dims = []
    bytes_ = []
    for ext, b64 in imgs:
        raw = base64.b64decode(b64)
        bytes_.append(len(raw))
        d = jpeg_size(raw) if ext == "jpeg" else png_size(raw)
        dims.append((ext, d))
    if dims:
        from collections import Counter
        c = Counter(str(d) for _, d in dims)
        print("  图片尺寸分布:", dict(c))
        print(f"  单张字节: 最小 {min(bytes_)} / 中位 {sorted(bytes_)[len(bytes_)//2]} / 最大 {max(bytes_)}")

    # 章节与步骤
    h2 = re.findall(r'<h2[^>]*>([\s\S]*?)</h2>', s)
    h2c = [re.sub(r"\s+", " ", re.sub(r"<[^>]+>", "", x)).strip() for x in h2]
    print(f"  h2 数量: {len(h2c)}")
    for t in h2c[:12]:
        print("    ##", t[:40])

    caps = re.findall(r'<figcaption[^>]*>([\s\S]*?)</figcaption>', s)
    caps = [re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", x)).strip() for x in caps]
    print(f"  图注数: {len(caps)}")
    caps_txt = [re.sub(r"^图\s*\d+\s*\S*\s*", "", c) for c in caps]
    lens = [len(c) for c in caps_txt if c]
    if lens:
        print(f"  图注字数: 平均 {sum(lens)/len(lens):.1f} 字，最短 {min(lens)}，最长 {max(lens)}")
    print("  前 8 条图注:")
    for c in caps_txt[:8]:
        print("    -", c[:70])

    # 步骤正文
    leads = re.findall(r'<p class="lead"[^>]*>([\s\S]*?)</p>', s)
    if not leads:
        leads = re.findall(r'<p[^>]*>([\s\S]*?)</p>', s)
    leads = [re.sub(r"\s+", " ", re.sub(r"<[^>]+>", "", x)).strip() for x in leads]
    leads = [x for x in leads if x]
    ll = [len(x) for x in leads]
    if ll:
        print(f"  段落数: {len(leads)}  平均字数 {sum(ll)/len(ll):.1f}")
