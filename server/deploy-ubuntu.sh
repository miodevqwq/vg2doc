#!/bin/bash
# 把「只取直链」的解析服务 + 网页版装到 /opt/vg2doc 并注册 systemd。
# 纯标准库，不装任何第三方包；不带任何视频转发能力。
set -e

echo "=== 1) 准备目录 ==="
sudo mkdir -p /opt/vg2doc/server /opt/vg2doc/web
sudo chown -R ubuntu:ubuntu /opt/vg2doc

echo "=== 2) 拷贝文件（只需要两个）==="
cp ~/deploy/server/resolve.py /opt/vg2doc/server/resolve.py
cp ~/deploy/web/vg2doc.html  /opt/vg2doc/web/vg2doc.html

echo "=== 3) 语法检查 ==="
python3 -m py_compile /opt/vg2doc/server/resolve.py && echo "py_compile OK"

echo "=== 4) 依赖检查（应当零第三方依赖）==="
python3 - <<'PY'
import ast, sys
src = open('/opt/vg2doc/server/resolve.py', encoding='utf-8').read()
mods = set()
for n in ast.walk(ast.parse(src)):
    if isinstance(n, ast.Import):
        mods.update(a.name.split('.')[0] for a in n.names)
    elif isinstance(n, ast.ImportFrom) and n.module:
        mods.add(n.module.split('.')[0])
third = sorted(m for m in mods if m not in sys.stdlib_module_names and m != '__future__')
print("  第三方依赖:", third or "（无）")
assert not third, "不该有第三方依赖"
PY

echo "=== 5) 写 systemd 单元 ==="
sudo tee /etc/systemd/system/vg2doc.service >/dev/null <<'UNIT'
[Unit]
Description=vg2doc bilibili direct-link resolver + web app
After=network-online.target
Wants=network-online.target

[Service]
Type=simple
User=ubuntu
WorkingDirectory=/opt/vg2doc
ExecStart=/usr/bin/python3 /opt/vg2doc/server/resolve.py --host 0.0.0.0 --port 80 --static-dir /opt/vg2doc/web
Restart=always
RestartSec=3
AmbientCapabilities=CAP_NET_BIND_SERVICE
CapabilityBoundingSet=CAP_NET_BIND_SERVICE
NoNewPrivileges=true

[Install]
WantedBy=multi-user.target
UNIT

echo "=== 6) 启动 ==="
sudo systemctl daemon-reload
sudo systemctl enable vg2doc >/dev/null 2>&1
sudo systemctl restart vg2doc
sleep 2
systemctl is-active vg2doc

echo "=== 7) 自检 ==="
for p in / /health; do
  printf "  %-24s -> " "$p"
  curl -s -o /dev/null -w "%{http_code}\n" --max-time 10 "http://127.0.0.1$p"
done
printf "  %-24s -> " "/bili 无令牌"
curl -s -o /dev/null -w "%{http_code}（应 401）\n" --max-time 20 "http://127.0.0.1/bili?url=https://b23.tv/okfdhlb"
for p in /stream/BV1Hb42177qc /media/x; do
  printf "  %-24s -> " "$p"
  curl -s -o /dev/null -w "%{http_code}（应 404）\n" --max-time 10 "http://127.0.0.1$p"
done
printf "  %-24s -> " "POST /resolve"
curl -s -o /dev/null -w "%{http_code}（应 404）\n" --max-time 10 -X POST -d '{}' http://127.0.0.1/resolve

echo "=== 8) 人机验证 + 取直链 ==="
CH=$(curl -s --max-time 20 http://127.0.0.1/challenge)
ID=$(echo "$CH" | python3 -c "import sys,json;print(json.load(sys.stdin)['id'])")
ANS=$(echo "$CH" | python3 -c "import sys,json,re;q=json.load(sys.stdin)['question'];m=re.search(r'(\d+)\s*\+\s*(\d+)',q);print(int(m.group(1))+int(m.group(2)))")
TOK=$(curl -s --max-time 20 -X POST -H 'Content-Type: application/json' \
      -d "{\"id\":\"$ID\",\"answer\":\"$ANS\"}" http://127.0.0.1/token \
      | python3 -c "import sys,json;print(json.load(sys.stdin).get('token',''))")
if [ -z "$TOK" ]; then echo "  ✗ 没换到令牌"; exit 1; fi
echo "  ✓ 换到令牌（${#TOK} 字符）"
curl -s --max-time 40 -H "Authorization: Bearer $TOK" \
     "http://127.0.0.1/bili?url=https://b23.tv/okfdhlb" | head -c 110; echo
