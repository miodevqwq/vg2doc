#!/bin/bash
# 安装 vg2doc 健康自检（systemd timer）
#
# 用法（服务器上，需 root）：
#   sudo bash server/setup-healthcheck.sh
#
# 做的事：
#   1. 拷自检脚本到 /opt/vg2doc/server/ 并加可执行位
#   2. 装 vg2doc-healthcheck.service + .timer
#   3. 启用并启动 timer
#   4. 立刻跑一次自检，确认能正常探测

set -eu

APP_DIR="${VG2DOC_DIR:-/opt/vg2doc}"
SRC_DIR="$(cd "$(dirname "$0")" && pwd)"

echo "==> 安装自检脚本到 $APP_DIR/server"
install -m 0755 "$SRC_DIR/vg2doc-healthcheck.sh" "$APP_DIR/server/vg2doc-healthcheck.sh"

echo "==> 安装 systemd 单元"
install -m 0644 "$SRC_DIR/vg2doc-healthcheck.service" /etc/systemd/system/vg2doc-healthcheck.service
install -m 0644 "$SRC_DIR/vg2doc-healthcheck.timer"   /etc/systemd/system/vg2doc-healthcheck.timer

echo "==> 重新加载 systemd"
systemctl daemon-reload

echo "==> 启用并启动 timer"
systemctl enable --now vg2doc-healthcheck.timer

echo "==> 立刻跑一次自检"
systemctl start vg2doc-healthcheck.service || true

echo
echo "==> 状态"
systemctl is-active vg2doc-healthcheck.timer
systemctl list-timers vg2doc-healthcheck.timer --no-pager || true
echo
echo "完成。查看自检日志： sudo journalctl -u vg2doc-healthcheck -n 20 --no-pager"
echo "手动触发一次：        sudo systemctl start vg2doc-healthcheck.service"
