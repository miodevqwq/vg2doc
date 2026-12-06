"""测解析服务的并发表现：并行拉流、并行小请求、以及同一 URL 的并发解析。"""
import concurrent.futures as cf
import json
import statistics
import sys
import time
import urllib.request

sys.stdout.reconfigure(encoding="utf-8")

BASE = "http://127.0.0.1:18800"
MEDIA = BASE + "/media/dccb1c675b5b"


def fetch_all(url, timeout=120):
    t0 = time.time()
    req = urllib.request.Request(url)
    with urllib.request.urlopen(req, timeout=timeout) as r:
        n = 0
        while True:
            b = r.read(262144)
            if not b:
                break
            n += len(b)
    return time.time() - t0, n


def fetch_range(url, a, b, timeout=30):
    t0 = time.time()
    req = urllib.request.Request(url, headers={"Range": f"bytes={a}-{b}"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        data = r.read()
        code = r.status
    return time.time() - t0, len(data), code


def burst(label, fn, n):
    t0 = time.time()
    ok = 0
    errs = []
    with cf.ThreadPoolExecutor(max_workers=n) as ex:
        futs = [ex.submit(fn) for _ in range(n)]
        for f in cf.as_completed(futs):
            try:
                f.result()
                ok += 1
            except Exception as e:
                errs.append(type(e).__name__ + ": " + str(e)[:70])
    dt = time.time() - t0
    print(f"{label}: {ok}/{n} 成功，用时 {dt:.2f}s")
    for e in errs[:3]:
        print("   错误:", e)
    return ok, dt


def main():
    # 预热
    try:
        fetch_range(MEDIA, 0, 1023)
    except Exception as e:
        print("预热失败:", e)
        return 1

    print("=== 1) 8 路并行完整拉流（每路 ~91MB）===")
    ok, dt = burst("并行完整 GET x8", lambda: fetch_all(MEDIA), 8)
    if ok:
        total = 95794393 * ok / 1048576
        print(f"   总吞吐 {total / dt:.0f} MB/s（本地回环，实际瓶颈是磁盘）")

    print("\n=== 2) 30 路并行小请求（Range 64KB）===")
    def small():
        return fetch_range(MEDIA, 0, 65535)
    ok2, dt2 = burst("并行 Range x30", small, 30)
    if ok2:
        print(f"   约 {ok2 / dt2:.0f} req/s")

    print("\n=== 3) 60 路并行小请求（压 backlog）===")
    ok3, dt3 = burst("并行 Range x60", small, 60)

    print("\n=== 4) 服务是否还活着 ===")
    try:
        with urllib.request.urlopen(BASE + "/health", timeout=10) as r:
            print("   /health", r.status, r.read().decode()[:60])
    except Exception as e:
        print("   /health 挂了:", e)

    print("\n=== 5) 同一 URL 并发解析（看是否重复下载 / 结果是否一致）===")
    url = "https://b23.tv/okfdhlb"
    def resolve():
        body = json.dumps({"url": url, "maxHeight": 720}).encode()
        req = urllib.request.Request(BASE + "/resolve", data=body,
                                     headers={"Content-Type": "application/json"})
        t0 = time.time()
        with urllib.request.urlopen(req, timeout=600) as r:
            d = json.loads(r.read())
        return time.time() - t0, d.get("id"), d.get("size")
    t0 = time.time()
    with cf.ThreadPoolExecutor(max_workers=5) as ex:
        res = list(ex.map(lambda _: resolve(), range(5)))
    print(f"   5 路并发，总用时 {time.time() - t0:.1f}s")
    ids = {r[1] for r in res}
    sizes = {r[2] for r in res}
    times = [round(r[0], 1) for r in res]
    print(f"   返回 id 集合: {ids}（应只有 1 个）")
    print(f"   返回 size 集合: {sizes}（应只有 1 个）")
    print(f"   各自耗时: {times}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
