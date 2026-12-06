#!/bin/bash
# 为 vg2doc 开启 HTTPS：
#   1. 用 Let's Encrypt（HTTP-01 / webroot）签发证书
#   2. 把 --tls-cert/--tls-key 写进 systemd 单元并重启
#   3. 装一个续期钩子，证书更新后自动重启服务
#
# 前置条件：
#   - 域名已解析到本机
#   - 80 端口可从公网访问（HTTP-01 校验要用）
#   - 443 端口在云厂商安全组里已放行（否则证书签下来也访问不到）
#   - 服务已带 --acme-dir /var/www/certbot 运行
#
# 用法：
#   sudo bash server/setup-https.sh miodev.dns.army admin@example.com
set -euo pipefail

DOMAIN="${1:?用法: setup-https.sh <域名> [邮箱]}"
EMAIL="${2:-admin@$DOMAIN}"
ACME_WEBROOT="/var/www/certbot"
UNIT="/etc/systemd/system/vg2doc.service"
LIVE="/etc/letsencrypt/live/$DOMAIN"

echo "=== 0) 前置检查 ==="
mkdir -p "$ACME_WEBROOT"
if ! systemctl is-active --quiet vg2doc; then
  echo "  ✗ vg2doc 服务没在运行"; exit 1
fi
if ! grep -q -- '--acme-dir' "$UNIT"; then
  echo "  ! systemd 单元没有 --acme-dir，补上"
  sed -i "s#--static-dir \([^ ]*\)#--static-dir \1 --acme-dir $ACME_WEBROOT#" "$UNIT"
  systemctl daemon-reload && systemctl restart vg2doc && sleep 2
fi
echo "  服务运行中，ACME 目录就绪"

echo "=== 1) 签发证书 ==="
if [ -f "$LIVE/fullchain.pem" ]; then
  echo "  证书已存在，跳过签发"
else
  certbot certonly --webroot -w "$ACME_WEBROOT" -d "$DOMAIN" \
    --non-interactive --agree-tos --email "$EMAIL" \
    --keep-until-expiring || {
      echo
      echo "  ✗ 签发失败。常见原因："
      echo "    - Let's Encrypt 对该域名的速率限制（dns.army 这类共享域名容易撞到）"
      echo "    - 80 端口不可达，HTTP-01 校验过不去"
      echo "  稍后重跑本脚本即可。"
      exit 1
    }
fi

echo "=== 2) 写入 TLS 参数并重启 ==="
if grep -q -- '--tls-cert' "$UNIT"; then
  echo "  单元里已有 TLS 参数，跳过"
else
  sed -i "s#--acme-dir \([^ ]*\)#--acme-dir \1 --tls-cert $LIVE/fullchain.pem --tls-key $LIVE/privkey.pem --tls-port 443#" "$UNIT"
  systemctl daemon-reload
  systemctl restart vg2doc
  sleep 2
fi

echo "=== 3) 续期钩子 ==="
HOOK="/etc/letsencrypt/renewal-hooks/deploy/restart-vg2doc.sh"
mkdir -p "$(dirname "$HOOK")"
printf '#!/bin/sh\nsystemctl restart vg2doc\n' > "$HOOK"
chmod +x "$HOOK"
echo "  已装：$HOOK"

echo "=== 4) 自检 ==="
systemctl is-active vg2doc
curl -sk --max-time 10 -o /dev/null -w "  本地 HTTPS: %{http_code}\n" "https://127.0.0.1/health" || true
curl -s  --max-time 10 -o /dev/null -w "  本地 HTTP : %{http_code}\n" "http://127.0.0.1/health" || true

echo
echo "完成。对外访问：https://$DOMAIN/"
echo "注意：如果 443 端口在安全组里没放行，外网仍然连不上。"
