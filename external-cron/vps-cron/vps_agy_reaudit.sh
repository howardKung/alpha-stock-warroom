#!/usr/bin/env bash
# ==============================================================================
# Antigravity Division 2 — Contabo VPS Automated AI Deep Re-Audit Runner
# Runs twice a week (Wed & Sun 20:05 TWT, right after 20:00 MA/RS data refresh).
#
# Production Stability Features:
# 1. `flock` lockfile prevents overlapping runs.
# 2. Explicit PATH resolution for cron environments.
# 3. `--print-timeout 25m` prevents hung sessions.
# 4. 1 automatic retry with 60s backoff on transient failure.
# 5. Per-run logs stored in ~/alpha-cron/logs/ (auto-pruned to last 14 runs).
#
# Usage:
#   ./vps_agy_reaudit.sh run      # Execute the AI deep re-audit now
#   ./vps_agy_reaudit.sh check    # Verify agy binary & login status without spending quota
# ==============================================================================
set -euo pipefail

export PATH="$HOME/.local/bin:$HOME/.gemini/bin:/usr/local/bin:/usr/bin:/bin:${PATH:-}"

BASE_DIR="${HOME}/alpha-cron"
LOG_DIR="${BASE_DIR}/logs"
LOCK_FILE="/tmp/antigravity_agy_reaudit.lock"
ENV_FILE="${ALPHA_CRON_ENV:-$HOME/.alpha_cron.env}"

mkdir -p "$LOG_DIR"

if [[ -f "$ENV_FILE" ]]; then
  # shellcheck disable=SC1090
  source "$ENV_FILE"
fi

AGY_BIN="${AGY_BIN:-$(command -v agy || true)}"
AGY_TIMEOUT="${AGY_TIMEOUT:-25m}"
AGY_EFFORT="${AGY_EFFORT:-medium}"
# Default to --remote-agent so the cloud VM with gdrive/github/skills is used cleanly.
# Set AGY_USE_LOCAL=1 in ~/.alpha_cron.env to run locally on VPS instead.
AGY_USE_LOCAL="${AGY_USE_LOCAL:-0}"
AGY_PROJECT="${AGY_PROJECT:-}"

PROMPT='請載入 antigravity-group-hq 技能完成雲端無縫交接，並執行二部【每週例行深度 AI 財報／籌碼／選股重審】：
1. 檢查剛由 20:00 排程更新的 alpha-stock-warroom/boss_watchlist.json（台股 10 檔＋美股 15 檔）與 portfolio.json（百萬模擬倉）。
2. 針對本週劇烈變動、跌破防守線、觸及減碼區或強勢突破月季線之標的，喚醒二部 PRO 風控官（或直接進行深度基本面、新聞催化與均線風險重審），必要時更新 boss_watchlist.json 的防守死線／反彈減碼區／croOneLiner 與模擬倉條件單。
3. 將本次重審結論同步更新至 alpha-stock-warroom（commit & push）、24/7 RPG 辦公室 state.json（打卡回報）與 Google Drive（sync_to_drive.py）。
4. 若有重大換股建議或風控調整，直接透過 send_telegram_alert.py 或 Telegram API 推播精簡結論給大 Boss。嚴守 $0 零成本原則，禁止任何付費操作。'

check_env() {
  echo "[CHECK] Taiwan Time: $(TZ='Asia/Taipei' date '+%Y-%m-%d %H:%M:%S %a TWT')"
  if [[ -z "$AGY_BIN" || ! -x "$AGY_BIN" ]]; then
    echo "[ERROR] 'agy' CLI not found in PATH ($PATH). Set AGY_BIN=/full/path/to/agy in $ENV_FILE" >&2
    exit 1
  fi
  echo "[OK] Found agy CLI: $AGY_BIN"
  "$AGY_BIN" models >/dev/null 2>&1 && echo "[OK] agy CLI auth & models reachable" || echo "[WARN] 'agy models' returned non-zero; verify agy login on this VPS."
  echo "[INFO] Mode: $([[ "$AGY_USE_LOCAL" == "1" ]] && echo 'Local VPS' || echo 'Remote Cloud Agent (--remote-agent)')"
  [[ -n "$AGY_PROJECT" ]] && echo "[INFO] Project: $AGY_PROJECT" || echo "[INFO] Project: (default remote project)"
}

run_audit() {
  if [[ -z "$AGY_BIN" || ! -x "$AGY_BIN" ]]; then
    echo "[ERROR] 'agy' CLI not found in PATH." >&2
    exit 1
  fi

  # Acquire non-blocking exclusive lock
  exec 9>"$LOCK_FILE"
  if ! flock -n 9; then
    echo "[SKIP] Another agy re-audit is already running (lock: $LOCK_FILE)."
    exit 0
  fi

  local date_tag run_log
  date_tag="$(TZ='Asia/Taipei' date '+%Y-%m-%d_%H%M')"
  run_log="${LOG_DIR}/agy_reaudit_${date_tag}.log"

  local cmd=("$AGY_BIN" "--print" "--print-timeout" "$AGY_TIMEOUT" "--mode" "auto" "--dangerously-skip-permissions" "--effort" "$AGY_EFFORT")
  if [[ "$AGY_USE_LOCAL" != "1" ]]; then
    cmd+=("--remote-agent")
  fi
  if [[ -n "$AGY_PROJECT" ]]; then
    cmd+=("--project" "$AGY_PROJECT")
  fi
  cmd+=("$PROMPT")

  local attempt=1
  local max_attempts=2
  local exit_code=1

  while [[ $attempt -le $max_attempts ]]; do
    echo "=== [$(TZ='Asia/Taipei' date '+%Y-%m-%d %H:%M:%S TWT')] Starting agy Deep Re-Audit (attempt ${attempt}/${max_attempts}) ===" | tee -a "$run_log"
    if "${cmd[@]}" >> "$run_log" 2>&1; then
      exit_code=0
      echo "=== [$(TZ='Asia/Taipei' date '+%Y-%m-%d %H:%M:%S TWT')] SUCCESS ===" | tee -a "$run_log"
      break
    else
      exit_code=$?
      echo "=== [$(TZ='Asia/Taipei' date '+%Y-%m-%d %H:%M:%S TWT')] FAILED (exit=${exit_code}) ===" | tee -a "$run_log"
      if [[ $attempt -lt $max_attempts ]]; then
        echo "[RETRY] Waiting 60s before retry..." | tee -a "$run_log"
        sleep 60
      fi
    fi
    attempt=$((attempt + 1))
  done

  # Prune old logs (keep latest 14)
  ls -1t "${LOG_DIR}"/agy_reaudit_*.log 2>/dev/null | tail -n +15 | xargs -r rm -f

  return "$exit_code"
}

case "${1:-check}" in
  run)
    run_audit
    ;;
  check)
    check_env
    ;;
  *)
    echo "Usage: $0 {check|run}" >&2
    exit 2
    ;;
esac
