#!/usr/bin/env bash
# ==============================================================================
# Antigravity Division 3 (Crypto Alpha) — Contabo VPS Event-Driven AI Re-Audit
# 0 AI quota to monitor via check_crypto_storm_trigger.py (24h global / 72h per-category cooldown).
# Only wakes `agy` CLI when a genuine crypto storm, funding squeeze, liquidity shift,
# stop-loss proximity, or healthy anti-FOMO breakout occurs!
#
# Usage:
#   ./vps_crypto_reaudit.sh auto-check       # 0-quota check; runs AI if triggered
#   ./vps_crypto_reaudit.sh test-storm       # Dry-run telemetry & matched rules (0 quota)
#   ./vps_crypto_reaudit.sh run ["reason"]   # Manual on-demand Crypto CRO deep audit
# ==============================================================================
set -euo pipefail

export PATH="$HOME/.local/bin:$HOME/.gemini/bin:/usr/local/bin:/usr/bin:/bin:${PATH:-}"

BASE_DIR="${HOME}/alpha-cron"
WORK_DIR="${BASE_DIR}/workspace"
LOG_DIR="${BASE_DIR}/logs"
LOCK_FILE="/tmp/antigravity_crypto_reaudit.lock"
ENV_FILE="${ALPHA_CRON_ENV:-$HOME/.alpha_cron.env}"

mkdir -p "$LOG_DIR" "$WORK_DIR"

if [[ -f "$ENV_FILE" ]]; then
  set -a
  # shellcheck disable=SC1090
  source "$ENV_FILE"
  set +a
fi

AGY_BIN="${AGY_BIN:-$(command -v agy || true)}"
AGY_TIMEOUT="${AGY_TIMEOUT:-25m}"
AGY_EFFORT="${AGY_EFFORT:-medium}"

sync_repos() {
  for r in crypto-alpha-warroom alpha-stock-warroom project-lifeblood-rpg-office; do
    if [[ -d "${WORK_DIR}/${r}/.git" ]]; then
      git -C "${WORK_DIR}/${r}" pull --ff-only -q 2>/dev/null || true
    elif command -v gh >/dev/null 2>&1; then
      gh repo clone "howardKung/${r}" "${WORK_DIR}/${r}" >/dev/null 2>&1 || true
    fi
  done
}

build_prompt() {
  local reason="${1:-三部加密貨幣例行／事件深度重審}"
  cat <<EOF
你是 Antigravity 集團第三事業部（Crypto Alpha 加密貨幣戰情部）總管與 PRO 毒舌風控官。本次觸發原因：【${reason}】。
請於本機工作目錄執行深度加密風控與右側突破重審（嚴守 \$0 零成本原則，禁止任何真實下單或付費操作）：
【最高紀律——加密反 FOMO ＆ 防爆倉鐵律】：
- 嚴禁追高正乖離 20MA > 15% 之爆衝山寨幣；極度恐慌（F&G <= 10）或穩定幣 30d 失血時嚴守現金水位與寬停損防插針。
- 【大 Boss 2026-12-23 核定鐵律】：F&G <= 10 或穩定幣 30d < 0 期間禁止未站穩 20MA 左側開新倉；右側突破單強制帶量（volRatio20d >= 0.85）且排除永續資費 >= +10% APR 擁擠標的；原加密停損鐵律不放寬，黃金避險（PAXG）與高波動山寨幣停損分級列為長期觀察。
- 必須交叉比對：crypto-alpha-warroom/crypto_market.json（價格/均線/RSI/資金費率/OI/穩定幣/恐慌指數）、crypto_portfolio.json（百萬模擬倉與待命條件單）、以及 alpha-stock-warroom/news_feed.json 的 sections.cryptoIntel（最新加密新聞）。
- 嚴禁使用槓桿合約，維持 100% 現貨模擬紀律與盈虧比 R/R >= 2.2。

執行步驟：
1. 確保本目錄下 crypto-alpha-warroom、alpha-stock-warroom、project-lifeblood-rpg-office 皆為最新 main。
2. 同步讀取 crypto-alpha-warroom/crypto_calibration_log.json（策略復盤校準官近 7~14 天記錄的誤差與 ruleProposals，僅反思並紀錄建議觀察方向，未經大 Boss 指示不得擅自修改基礎風控鐵律）。
3. 完整評估本次觸發訊號對現有持倉（PAXG/ETH/NEAR/BTC 等）與待命條件單的影響，必要時調整 crypto_portfolio.json 的條件單觸發價、停損或 croVerdict。
4. 將本次重審報告寫入 crypto-alpha-warroom/daily-reports/crypto-ai-reaudit-YYYY-MM-DD.md（須含「🧭 復盤校準反思」章節），並更新 project-lifeblood-rpg-office/state.json 置頂打卡回報。
5. Commit 並 Push 至 origin main。
6. 若環境變數 DISCORD_WEBHOOK_DIV3 已設定，請透過 alpha-stock-warroom/scripts/notify_discord.py 推播精簡結論至 Discord「三部」頻道（channel="div3", persona="cro_guard"）；若有重要復盤校準反思且 DISCORD_WEBHOOK_CALIBRATOR 已設定，亦可同步傳送至 channel="calibrator", persona="calibrator"。
EOF
}

run_audit() {
  local reason="${1:-三部加密貨幣深度重審}"
  if [[ -z "$AGY_BIN" || ! -x "$AGY_BIN" ]]; then
    echo "[ERROR] 'agy' CLI not found." >&2
    exit 1
  fi

  exec 9>"$LOCK_FILE"
  if ! flock -n 9; then
    echo "[SKIP] Another crypto agy re-audit is already running."
    exit 0
  fi

  sync_repos
  cd "$WORK_DIR"

  local date_tag run_log prompt_text
  date_tag="$(TZ='Asia/Taipei' date '+%Y-%m-%d_%H%M')"
  run_log="${LOG_DIR}/crypto_reaudit_${date_tag}.log"
  prompt_text="$(build_prompt "$reason")"

  local cmd=(
    "$AGY_BIN"
    "--print-timeout" "$AGY_TIMEOUT"
    "--mode" "auto"
    "--dangerously-skip-permissions"
    "--effort" "$AGY_EFFORT"
    "--add-dir" "$WORK_DIR"
    "--print=${prompt_text}"
  )

  echo "=== [$(TZ='Asia/Taipei' date '+%Y-%m-%d %H:%M:%S TWT')] Starting Crypto Div3 Deep Re-Audit (${reason}) ===" | tee -a "$run_log"
  if "${cmd[@]}" </dev/null >> "$run_log" 2>&1; then
    echo "=== [$(TZ='Asia/Taipei' date '+%Y-%m-%d %H:%M:%S TWT')] SUCCESS ===" | tee -a "$run_log"
  else
    local ec=$?
    echo "=== [$(TZ='Asia/Taipei' date '+%Y-%m-%d %H:%M:%S TWT')] FAILED (exit=${ec}) ===" | tee -a "$run_log"
    return "$ec"
  fi
  ls -1t "${LOG_DIR}"/crypto_reaudit_*.log 2>/dev/null | tail -n +15 | xargs -r rm -f
}

auto_check() {
  sync_repos
  local detector="${WORK_DIR}/crypto-alpha-warroom/scripts/check_crypto_storm_trigger.py"
  if [[ ! -f "$detector" ]]; then
    echo "[WARN] Crypto detector not found at $detector" >&2
    return 0
  fi

  local reason
  reason="$(python3 "$detector" --state-file "${BASE_DIR}/.crypto_storm_state.json" || true)"
  if [[ -z "$reason" ]]; then
    return 0
  fi

  echo "[$(TZ='Asia/Taipei' date '+%Y-%m-%d %H:%M:%S TWT')] [CRYPTO EVENT TRIGGERED] ${reason}"
  run_audit "🪙 三部事件觸發深度風控／突破重審：${reason}"
}

case "${1:-test-storm}" in
  run)
    run_audit "${2:-三部加密貨幣手動深度重審}"
    ;;
  auto-check)
    auto_check
    ;;
  test-storm)
    sync_repos
    python3 "${WORK_DIR}/crypto-alpha-warroom/scripts/check_crypto_storm_trigger.py" --dry-run
    ;;
  *)
    echo "Usage: $0 {auto-check|test-storm|run [reason]}" >&2
    exit 2
    ;;
esac
