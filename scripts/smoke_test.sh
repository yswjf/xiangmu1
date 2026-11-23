#!/usr/bin/env bash
# 接口冒烟测试：健康检查 -> 登录 -> 知识库 -> 问答 -> 检验批次 -> SPC -> 报告
#
# 注意：
#   1. 账号用 QC_USERNAME / QC_PASSWORD，避免与 Windows 系统变量 USERNAME 冲突；
#   2. 带中文的 JSON 请求体写入 UTF-8 临时文件后再用 --data-binary 提交，
#      避免 Windows 命令行按本地代码页（GBK）编码参数导致后端 JSON 解析失败。
set -uo pipefail

export PYTHONUTF8=1
export PYTHONIOENCODING=utf-8

BASE_URL="${BASE_URL:-http://localhost:8000}"
API="${BASE_URL}/api/v1"
QC_USERNAME="${QC_USERNAME:-admin}"
QC_PASSWORD="${QC_PASSWORD:-admin12345}"
PASS=0
FAIL=0
TMP_DIR="$(mktemp -d)"
trap 'rm -rf "$TMP_DIR"' EXIT

check() {
  local name="$1"
  local ok="$2"
  local detail="${3:-}"
  if [ "$ok" = "1" ]; then
    printf 'PASS  %s\n' "$name"
    PASS=$((PASS + 1))
  else
    printf 'FAIL  %s %s\n' "$name" "$detail"
    FAIL=$((FAIL + 1))
  fi
}

json_get() {
  python -X utf8 -c "import json,sys;d=json.load(sys.stdin);print(eval('d'+sys.argv[1]))" "$1" 2>/dev/null
}

printf '== 智能质检系统冒烟测试 (%s) ==\n' "$BASE_URL"

HEALTH=$(curl -s -m 10 "$API/health")
if echo "$HEALTH" | grep -q '"status"'; then
  check "健康检查" 1
else
  check "健康检查" 0 "$HEALTH"
fi

TOKEN=$(curl -s -m 10 -X POST "$API/auth/login" \
  -H 'Content-Type: application/json' \
  -d "{\"username\":\"$QC_USERNAME\",\"password\":\"$QC_PASSWORD\"}" \
  | json_get "['access_token']")
if [ -n "$TOKEN" ]; then
  check "登录并获取令牌" 1
else
  check "登录并获取令牌" 0
  printf '\n汇总：通过 %s，失败 %s\n' "$PASS" "$FAIL"
  exit 1
fi

AUTH=(-H "Authorization: Bearer $TOKEN")

KBS=$(curl -s -m 10 "${AUTH[@]}" "$API/knowledge-bases")
if echo "$KBS" | grep -q '"name"'; then
  check "知识库列表" 1
else
  check "知识库列表" 0 "$KBS"
fi

printf '%s' '{"question":"外径尺寸超差的判定依据是什么？"}' > "$TMP_DIR/chat.json"
CHAT=$(curl -s -m 180 -X POST "${AUTH[@]}" -H 'Content-Type: application/json' \
  --data-binary "@$TMP_DIR/chat.json" "$API/chat")
if echo "$CHAT" | grep -q '"answer"'; then
  check "质检问答" 1
else
  check "质检问答" 0 "$CHAT"
fi

SMOKE_CODE="SMOKE-$(date +%H%M%S)-$RANDOM"
printf '%s' "{\"code\":\"$SMOKE_CODE\",\"product\":\"传动轴\",\"product_no\":\"SH-2038\",\"line\":\"SMOKE-TEST-LINE\",\"batch_no\":\"B-SMOKE\",\"quantity\":10,\"operator\":\"QA\",\"items\":[{\"characteristic\":\"外径\",\"nominal\":50,\"tol_lower\":50,\"tol_upper\":50.025,\"measured\":50.026,\"unit\":\"mm\"},{\"characteristic\":\"总长\",\"nominal\":120,\"tol_lower\":119.9,\"tol_upper\":120.1,\"measured\":119.95,\"unit\":\"mm\"}]}" > "$TMP_DIR/inspection.json"
INSPECTION=$(curl -s -m 60 -X POST "${AUTH[@]}" -H 'Content-Type: application/json' \
  --data-binary "@$TMP_DIR/inspection.json" "$API/inspections")
INSPECTION_ID=$(echo "$INSPECTION" | json_get "['id']")
if [ -n "$INSPECTION_ID" ]; then
  check "创建检验批次" 1
else
  check "创建检验批次" 0 "$INSPECTION"
fi

SPC=$(curl -s -m 60 "${AUTH[@]}" "$API/inspections/$INSPECTION_ID/spc")
if echo "$SPC" | grep -q 'characteristics'; then
  check "SPC 过程能力分析" 1
else
  check "SPC 过程能力分析" 0 "$SPC"
fi

printf '%s' "{\"report_type\":\"8d\",\"inspection_id\":\"$INSPECTION_ID\",\"title\":\"冒烟测试报告\"}" > "$TMP_DIR/report.json"
REPORT=$(curl -s -m 180 -X POST "${AUTH[@]}" -H 'Content-Type: application/json' \
  --data-binary "@$TMP_DIR/report.json" "$API/reports")
if echo "$REPORT" | grep -q '"markdown"'; then
  check "生成质量报告" 1
else
  check "生成质量报告" 0 "$REPORT"
fi

# 清理：删除冒烟用例创建的检验批次，避免污染演示数据与过程能力统计
if [ -n "$INSPECTION_ID" ]; then
  curl -s -m 15 -X DELETE "${AUTH[@]}" "$API/inspections/$INSPECTION_ID" > /dev/null 2>&1 || true
fi

printf '\n汇总：通过 %s，失败 %s\n' "$PASS" "$FAIL"
[ "$FAIL" -eq 0 ] || exit 1
