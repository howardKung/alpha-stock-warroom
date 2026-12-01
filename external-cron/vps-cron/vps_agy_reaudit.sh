#!/usr/bin/env bash
# ==============================================================================
# Antigravity Division 2 — Contabo VPS Automated AI Deep Re-Audit Runner
# Runs twice a week (Wed & Sun 20:05 TWT, right after 20:00 MA/RS data refresh).
#
# Production Stability Features:
# 1. `flock` lockfile prevents overlapping runs.
# 2. Runs in local non-interactive `--print` mode inside ~/alpha-cron/workspace
#    using the VPS's authenticated `gh` CLI (since --remote-agent does not support --print).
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
WORK_DIR="${BASE_DIR}/workspace"
LOG_DIR="${BASE_DIR}/logs"
LOCK_FILE="/tmp/antigravity_agy_reaudit.lock"
ENV_FILE="${ALPHA_CRON_ENV:-$HOME/.alpha_cron.env}"

mkdir -p "$LOG_DIR" "$WORK_DIR"

if [[ -f "$ENV_FILE" ]]; then
  # shellcheck disable=SC1090
  source "$ENV_FILE"
fi

AGY_BIN="${AGY_BIN:-$(command -v agy || true)}"
AGY_TIMEOUT="${AGY_TIMEOUT:-25m}"
AGY_EFFORT="${AGY_EFFORT:-medium}"

PROMPT='你是 Antigravity 集團第二事業部（Alpha 股市投資戰情部）總管與 PRO 毒舌風控官。請於本機工作目錄執行【每週例行深度 AI 財報／籌碼／選股重審】（嚴守 $0 零成本原則，禁止任何付費操作）：
1. 確保本目錄下有最新的兩個倉庫（若無則用 gh repo clone，有則 git pull --ff-only）：
   - howardKung/alpha-stock-warroom
   - howardKung/project-lifeblood-rpg-office
2. 讀取 alpha-stock-warroom/boss_watchlist.json（大 Boss 台股 10 檔＋美股 15 檔）與 portfolio.json（百萬模擬倉）及最新 daily-reports/ 報告。
3. 針對本週劇烈變動、跌破防守死線、觸及反彈減碼區或強勢突破月季線之標的，進行深度基本面、新聞催化與均線結構重審，必要時更新 boss_watchlist.json 的防守死線／反彈減碼區／croOneLiner 與模擬倉檢討摘要。
4. 將本次深度重審重點報告寫入 alpha-stock-warroom/daily-reports/ai-reaudit-YYYY-MM-DD.md，並更新 project-lifeblood-rpg-office/state.json 的 reports 置頂打卡回報（以台灣時間記錄）。
5. Commit 並 Push 兩個倉庫至 origin main（若本機無 gdrive CLI 則略過 Drive 同步，下次雲端視窗交接會自動從 GitHub main 同步回 Drive）。
6. 最後輸出一段精簡中文總結（含台股 10 檔、美股 15 檔與模擬倉重點動作）。'

check_env() {
  echo "[CHECK] Taiwan Time: $(TZ='Asia/Taipei' date '+%Y-%m-%d %H:%M:%S %a TWT')"
  if [[ -z "$AGY_BIN" || ! -x "$AGY_BIN" ]]; then
    echo "[ERROR] 'agy' CLI not found in PATH ($PATH). Set AGY_BIN=/full/path/to/agy in $ENV_FILE" >&2
    exit 1
  fi
  echo "[OK] Found agy CLI: $AGY_BIN"
  "$AGY_BIN" models >/dev/null 2>&1 && echo "[OK] agy CLI auth & models reachable" || echo "[WARN] 'agy models' returned non-zero; verify agy login on this VPS."
  if command -v gh >/dev/null 2>&1 && gh auth status >/dev/null 2>&1; then
    echo "[OK] gh CLI authenticated (can clone/push alpha-stock-warroom & project-lifeblood-rpg-office)"
  else
    echo "[WARN] gh CLI not authenticated — git push may fail."
  fi
  echo "[INFO] Mode: Local VPS Print Mode (--print, workspace: $WORK_DIR)"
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

  cd "$WORK_DIR"

  local date_tag run_log
  date_tag="$(TZ='Asia/Taipei' date '+%Y-%m-%d_%H%M')"
  run_log="${LOG_DIR}/agy_reaudit_${date_tag}.log"

  local cmd=(
    "$AGY_BIN"
    "--print-timeout" "$AGY_TIMEOUT"
    "--mode" "auto"
    "--dangerously-skip-permissions"
    "--effort" "$AGY_EFFORT"
    "--add-dir" "$WORK_DIR"
    "--print=${PROMPT}"
  )

  local attempt=1
  local max_attempts=2
  local exit_code=1

  while [[ $attempt -le $max_attempts ]]; do
    echo "=== [$(TZ='Asia/Taipei' date '+%Y-%m-%d %H:%M:%S TWT')] Starting agy Deep Re-Audit (attempt ${attempt}/${max_attempts}) ===" | tee -a "$run_log"
    if "${cmd[@]}" </dev/null >> "$run_log" 2>&1; then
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
