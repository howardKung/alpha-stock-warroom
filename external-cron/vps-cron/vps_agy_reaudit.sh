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
【最高紀律——冷靜反 FOMO 鐵律（必守）】：
- 嚴禁看到單日或單週大漲就興奮追高！凡遇短期急漲（尤其正乖離 20MA > 15% 或逼近季／年線反壓），必須先冷靜檢視歷史 K 線位置（52 週區間、過去籌碼套牢區），優先評估是否為軋空或情緒過熱，以「逢高分批鎖利／等回測支撐」為主，絕不盲目追價。
- 必須強制交叉比對：alpha-stock-warroom/news_feed.json（全球財經新聞、PTT 股版散戶情緒、Reddit 熱度）、daily-reports/ 歷史報告、以及過去 1 年均線結構（20/50/200MA），區分「真基本面趨勢」與「短線社群炒作雜訊」。
- 每項重點操作建議皆須先評估下檔風險（Bear Case）與盈虧比，寧可錯過不可接刀。

執行步驟：
1. 確保本目錄下有最新的兩個倉庫（若無則用 gh repo clone，有則 git pull --ff-only）：
   - howardKung/alpha-stock-warroom
   - howardKung/project-lifeblood-rpg-office
2. 完整讀取 alpha-stock-warroom/boss_watchlist.json（台股 10 檔＋美股 15 檔＋主題追蹤雷達 themeWatchlists：量子電腦 ＆ 物理機器人核心零件）、portfolio.json（百萬模擬倉）、news_feed.json（新聞與 PTT/Reddit 社群輿情）及近期 daily-reports/ 歷史紀錄。
3. 針對本週劇烈變動、跌破防守死線、觸及反彈減碼區或強勢突破月季線之標的，結合過去走勢、基本面與新聞社群情緒進行冷靜重審；並同步檢視【量子電腦】與【物理機器人／核心零件】主題雷達，挑出乖離健康（<12%）且具突破或回測買點之標的，必要時更新 boss_watchlist.json。
4. 將本次深度重審重點報告寫入 alpha-stock-warroom/daily-reports/ai-reaudit-YYYY-MM-DD.md（須包含新聞／社群情緒交叉判讀與 Bear Case 風險提醒），並更新 project-lifeblood-rpg-office/state.json 的 reports 置頂打卡回報（以台灣時間記錄）。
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
