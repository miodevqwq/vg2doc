#!/bin/bash
# vg2doc 健康自检 / 自动重启
#
# 背景：这个服务曾被外网扫描器打到 443 "假死"——进程活着、http 正常，
# 但 https 新连接全部超时。systemd 看不出来（进程没退出），所以需要主动探测。
#
# 逻辑：
#   - 探测 127.0.0.1 的健康检查（有 443 就测 https，否则测 http）
#   - 连续 FAIL_TIMES 次失败才重启，避免偶发抖动误伤
#   - 重启后有 COOLDOWN_SEC 秒冷却，防止"起不来→无限重启"把系统拖垮
#
# 由 vg2doc-healthcheck.timer 定时触发。

set -u

UNIT="${VG2DOC_UNIT:-vg2doc}"
STATE_DIR="${VG2DOC_STATE_DIR:-/run}"
FAIL_FILE="$STATE_DIR/vg2doc-health.fail"
LAST_FILE="$STATE_DIR/vg2doc-health.last-restart"
FAIL_TIMES="${VG2DOC_FAIL_TIMES:-2}"
COOLDOWN_SEC="${VG2DOC_COOLDOWN:-300}"
TIMEOUT="${VG2DOC_TIMEOUT:-5}"

mkdir -p "$STATE_DIR" 2>/dev/null || true

log() { echo "[healthcheck $(date '+%F %T')] $*"; }

# 服务没在跑，直接拉起（systemd 自己也会拉，这里兜一层）
if ! systemctl is-active --quiet "$UNIT"; then
    log "unit $UNIT 不在运行，尝试 start"
    systemctl start "$UNIT"
    date +%s > "$LAST_FILE"
    echo 0 > "$FAIL_FILE"
    exit 0
fi

# 选探测目标：可用 VG2DOC_TARGET 覆盖（测试/自定义监控用）；
# 否则有 TLS 监听就测 https（假死主要发生在 https），没有就测 http。
if [ -n "${VG2DOC_TARGET:-}" ]; then
    TARGET="$VG2DOC_TARGET"
elif ss -lnt 2>/dev/null | grep -q ':443 '; then
    TARGET="https://127.0.0.1/health"
else
    TARGET="http://127.0.0.1/health"
fi

CODE=$(curl -sk -o /dev/null -w '%{http_code}' --max-time "$TIMEOUT" "$TARGET" 2>/dev/null || true)
[ -z "$CODE" ] && CODE=000

if [ "$CODE" = "200" ]; then
    echo 0 > "$FAIL_FILE"
    exit 0
fi

FAIL=0
[ -f "$FAIL_FILE" ] && FAIL=$(cat "$FAIL_FILE" 2>/dev/null || echo 0)
case "$FAIL" in ''|*[!0-9]*) FAIL=0 ;; esac
FAIL=$((FAIL + 1))
echo "$FAIL" > "$FAIL_FILE"
log "探测失败：$TARGET → $CODE（连续第 $FAIL 次，阈值 $FAIL_TIMES）"

[ "$FAIL" -lt "$FAIL_TIMES" ] && exit 0

# 冷却检查
NOW=$(date +%s)
if [ -f "$LAST_FILE" ]; then
    LAST=$(cat "$LAST_FILE" 2>/dev/null || echo 0)
    case "$LAST" in ''|*[!0-9]*) LAST=0 ;; esac
    if [ $((NOW - LAST)) -lt "$COOLDOWN_SEC" ]; then
        log "冷却中（距上次重启 $((NOW - LAST))s < ${COOLDOWN_SEC}s），暂不重启"
        exit 0
    fi
fi

log "连续失败达到阈值，重启 $UNIT"
systemctl restart "$UNIT"
echo "$NOW" > "$LAST_FILE"
echo 0 > "$FAIL_FILE"

# 重启后再确认一次
sleep 3
CODE2=$(curl -sk -o /dev/null -w '%{http_code}' --max-time "$TIMEOUT" "$TARGET" 2>/dev/null || true)
[ -z "$CODE2" ] && CODE2=000
if [ "$CODE2" = "200" ]; then
    log "重启后恢复正常（$TARGET → 200）"
else
    log "重启后仍异常（$TARGET → $CODE2），请人工介入"
fi
