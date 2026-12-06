import json
import re
import sys
import urllib.error
import urllib.request

sys.stdout.reconfigure(encoding="utf-8")
BASE = "http://127.0.0.1:18802"


def get(path, headers=None):
    req = urllib.request.Request(BASE + path, headers=headers or {})
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            return r.status, json.loads(r.read())
    except urllib.error.HTTPError as e:
        body = e.read().decode("utf-8", "replace")
        try:
            return e.code, json.loads(body)
        except Exception:
            return e.code, body[:200]


def post(path, obj, headers=None):
    data = json.dumps(obj).encode()
    h = {"Content-Type": "application/json"}
    h.update(headers or {})
    req = urllib.request.Request(BASE + path, data=data, headers=h, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            return r.status, json.loads(r.read())
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read().decode("utf-8", "replace") or "{}")


passed = failed = 0


def ck(name, cond, extra=""):
    global passed, failed
    if cond:
        passed += 1
        print("  ✓ " + name)
    else:
        failed += 1
        print("  ✗ " + name + ("  → " + str(extra) if extra else ""))


print("\n[1] /health 显示鉴权开启")
st, d = get("/health")
ck("auth=True", d.get("auth") is True, d)

print("\n[2] 无令牌直接调 /bili 应被拒")
st, d = get("/bili?url=https://b23.tv/okfdhlb")
ck("返回 401", st == 401, [st, d])
ck("提示需要人机验证", "人机验证" in str(d.get("error")), d.get("error"))

print("\n[3] 答错题拿不到令牌")
st, ch = get("/challenge")
ck("拿到图片验证码", st == 200 and str(ch.get("image","")).startswith("data:image/png;base64,"), str(ch)[:80])
print("     图片字节数：约 " + str(len(ch.get("image",""))*3//4))
st, d = post("/token", {"id": ch["id"], "answer": "999999"})
ck("答错被拒 400", st == 400, [st, d])

print("\n[4] 答对换令牌（用 --captcha-debug 带出的 answer）")
st, ch = get("/challenge")
answer = str(ch["answer"])
st, tok = post("/token", {"id": ch["id"], "answer": answer})
ck("拿到令牌", st == 200 and tok.get("token"), [st, tok])
ck("有效期 3600 秒", tok.get("expires_in") == 3600, tok.get("expires_in"))

print("\n[5] 带令牌调 /bili")
st, d = get("/bili?url=https://b23.tv/okfdhlb",
            {"Authorization": "Bearer " + tok["token"]})
ck("返回 200", st == 200, [st, str(d)[:120]])
ck("拿到直链", bool(d.get("url")), str(d)[:100])

print("\n[6] 挑战是一次性的（同一 id 不能复用）")
st, ch2 = get("/challenge")
a2 = str(ch2["answer"])
st1, _ = post("/token", {"id": ch2["id"], "answer": a2})
st2, _ = post("/token", {"id": ch2["id"], "answer": a2})
ck("首次成功", st1 == 200, st1)
ck("复用被拒", st2 == 400, st2)

print("\n[7] 伪造令牌无效")
st, d = get("/bili?url=https://b23.tv/okfdhlb", {"Authorization": "Bearer faketoken123"})
ck("401", st == 401, st)

print("\n[8] 不存在的 POST 路径仍 404（确认没有 /resolve）")
st, _ = post("/resolve", {})
ck("404", st == 404, st)
st, _ = post("/stream/BV1Hb42177qc", {})
ck("404", st == 404, st)

print("\n结果：%d 通过 / %d 失败" % (passed, failed))
sys.exit(1 if failed else 0)
