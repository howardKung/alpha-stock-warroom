#!/usr/bin/env bash
# ==============================================================================
# Antigravity Division 2 — Contabo VPS Automated AI Deep Re-Audit Runner
# Supports BOTH:
#   1. Scheduled Semi-Weekly AI Re-Audit (Wed & Sun 20:05 TWT)
#   2. Event-Driven Storm Trigger (`auto-check`, $0 / 0 AI quota unless storm hits!
#      24-hour cooldown prevents AI quota burn during choppy markets)
#   3. Manual On-Demand Trigger (`run "optional reason"`)
#
# Usage:
#   ./vps_agy_reaudit.sh run ["reason"]   # Execute AI deep re-audit immediately
#   ./vps_agy_reaudit.sh auto-check       # 0-quota storm check; auto-runs AI if breached (24h cooldown)
#   ./vps_agy_reaudit.sh check            # Verify agy & gh CLI readiness (0 quota)
# ==============================================================================
set -euo pipefail

export PATH="$HOME/.local/bin:$HOME/.gemini/bin:/usr/local/bin:/usr/bin:/bin:${PATH:-}"

BASE_DIR="${HOME}/alpha-cron"
WORK_DIR="${BASE_DIR}/workspace"
LOG_DIR="${BASE_DIR}/logs"
LOCK_FILE="/tmp/antigravity_agy_reaudit.lock"
COOLDOWN_FILE="${BASE_DIR}/.emergency_audit_last_epoch"
COOLDOWN_SECONDS="${EMERGENCY_COOLDOWN_SECONDS:-86400}" # 24 hours max 1 auto emergency AI audit
ENV_FILE="${ALPHA_CRON_ENV:-$HOME/.alpha_cron.env}"

mkdir -p "$LOG_DIR" "$WORK_DIR"

if [[ -f "$ENV_FILE" ]]; then
  # shellcheck disable=SC1090
  source "$ENV_FILE"
fi

AGY_BIN="${AGY_BIN:-$(command -v agy || true)}"
AGY_TIMEOUT="${AGY_TIMEOUT:-25m}"
AGY_EFFORT="${AGY_EFFORT:-medium}"

build_prompt() {
  local reason="${1:-每週例行深度 AI 財報／籌碼／選股重審}"
  cat <<EOF
你是 Antigravity 集團第二事業部（Alpha 股市投資戰情部）總管與 PRO 毒舌風控官。本次觸發原因：【${reason}】。
請於本機工作目錄執行深度 AI 重審（嚴守 \$0 零成本原則，禁止任何付費操作）：
【最高紀律——冷靜反 FOMO 鐵律（必守）】：
- 嚴禁看到單日或單週大漲就興奮追高！凡遇短期急漲（尤其正乖離 20MA > 15% 或逼近季／年線反壓），必須先冷靜檢視歷史 K 線位置（52 週區間、過去籌碼套牢區），優先評估是否為軋空或情緒過熱，以「逢高分批鎖利／等回測支撐」為主，絕不盲目追價。
- 必須強制交叉比對：alpha-stock-warroom/news_feed.json（全球財經新聞、PTT 股版散戶情緒、Reddit 熱度）、daily-reports/ 歷史報告、以及過去 1 年均線結構（20/50/200MA），區分「真基本面趨勢」與「短線社群炒作雜訊」。
- 每項重點操作建議皆須先評估下檔風險（Bear Case）與盈虧比，寧可錯過不可接刀。

執行步驟：
1. 確保本目錄下有最新的兩個倉庫（若無則用 gh repo clone，有則 git pull --ff-only）：
   - howardKung/alpha-stock-warroom
   - howardKung/project-lifeblood-rpg-office
2. 完整讀取 alpha-stock-warroom/boss_watchlist.json（台股 10 檔＋美股 15 檔＋主題追蹤雷達 themeWatchlists：量子電腦 ＆ 物理機器人核心零件）、portfolio.json（百萬模擬倉）、news_feed.json（新聞與 PTT/Reddit 社群輿情）及近期 daily-reports/ 歷史紀錄。
3. 針對本次觸發原因與本週劇烈變動、跌破防守死線、觸及反彈減碼區或強勢突破月季線之標的，結合過去走勢、基本面與新聞社群情緒進行冷靜重審；並同步檢視【量子電腦】與【物理機器人／核心零件】主題雷達，必要時更新 boss_watchlist.json。
4. 將本次深度重審重點報告寫入 alpha-stock-warroom/daily-reports/ai-reaudit-YYYY-MM-DD.md（須包含觸發原因、新聞／社群情緒交叉判讀與 Bear Case 風險提醒），並更新 project-lifeblood-rpg-office/state.json 的 reports 置頂打卡回報（以台灣時間記錄）。
5. Commit 並 Push 兩個倉庫至 origin main。
6. 若環境變數 DISCORD_WEBHOOK_DIV2 已設定，請呼叫 alpha-stock-warroom/scripts/notify_discord.py 的 send_discord_message("div2", ..., is_html=False, persona="cro_guard")，將本次重審精簡結論推播到 Discord 二部頻道！
7. 最後輸出一段精簡中文總結（含台股 10 檔、美股 15 檔與模擬倉重點動作）。
EOF
}

check_env() {
  echo "[CHECK] Taiwan Time: $(TZ='Asia/Taipei' date '+%Y-%m-%d %H:%M:%S %a TWT')"
  if [[ -z "$AGY_BIN" || ! -x "$AGY_BIN" ]]; then
    echo "[ERROR] 'agy' CLI not found in PATH ($PATH). Set AGY_BIN=/full/path/to/agy in $ENV_FILE" >&2
    exit 1
  fi
  echo "[OK] Found agy CLI: $AGY_BIN"
  "$AGY_BIN" models >/dev/null 2>&1 && echo "[OK] agy CLI auth & models reachable" || echo "[WARN] 'agy models' returned non-zero; verify agy login on this VPS."
  if command -v gh >/dev/null 2>&1 && gh auth status >/dev/null 2>&1; then
    echo "[OK] gh CLI authenticated"
  else
    echo "[WARN] gh CLI not authenticated — git push may fail."
  fi
  echo "[INFO] Emergency Cooldown: ${COOLDOWN_SECONDS}s | Discord DIV2 set: $([[ -n "${DISCORD_WEBHOOK_DIV2:-}" ]] && echo 'yes' || echo 'no')"
}

detect_storm_triggers() {
  python3 - <<'PY'
import json, urllib.request, urllib.parse

def q(sym):
    url = f"https://query1.finance.yahoo.com/v8/finance/chart/{urllib.parse.quote(sym)}?range=5d&interval=1d"
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    try:
        with urllib.request.urlopen(req, timeout=8) as r:
            d = json.loads(r.read().decode("utf-8"))
        m = d["chart"]["result"][0]["meta"]
        px = float(m.get("regularMarketPrice") or 0)
        prev = float(m.get("chartPreviousClose") or m.get("previousClose") or px)
        chg = ((px - prev) / prev * 100.0) if prev else 0.0
        return round(px, 2), round(chg, 2)
    except Exception:
        return None, None

triggers = []
tnx_px, tnx_chg = q("^TNX")
if tnx_px is not None and tnx_px >= 5.00:
    triggers.append(f"美債10Y殖利率破5%警戒({tnx_px}%)")

vix_px, vix_chg = q("^VIX")
if vix_px is not None and (vix_px >= 25.0 or (vix_chg is not None and vix_chg >= 15.0)):
    triggers.append(f"VIX恐慌飆升({vix_px}, {vix_chg:+.1f}%)")

spx_px, spx_chg = q("^GSPC")
if spx_chg is not None and spx_chg <= -2.2:
    triggers.append(f"S&P500重挫({spx_chg:+.1f}%)")

sox_px, sox_chg = q("^SOX")
if sox_chg is not None and sox_chg <= -4.0:
    triggers.append(f"費半暴跌({sox_chg:+.1f}%)")

twii_px, twii_chg = q("^TWII")
if twii_chg is not None and twii_chg <= -2.5:
    triggers.append(f"台股加權急殺({twii_chg:+.1f}%)")

# Core bellwether single-day shock check
for sym, label in [("NVDA", "NVDA"), ("2449.TW", "2449京元電"), ("8112.TW", "8112至上")]:
    px, chg = q(sym)
    if chg is not None and chg <= -6.0:
        triggers.append(f"核心股{label}急殺({px}, {chg:+.1f}%)")

if triggers:
    print(" | ".join(triggers))
PY
}

auto_check() {
  local now_epoch last_epoch=0
  now_epoch="$(date +%s)"
  if [[ -f "$COOLDOWN_FILE" ]]; then
    last_epoch="$(cat "$COOLDOWN_FILE" 2>/dev/null || echo 0)"
  fi
  if (( now_epoch - last_epoch < COOLDOWN_SECONDS )); then
    return 0
  fi

  local reason
  reason="$(detect_storm_triggers || true)"
  if [[ -z "$reason" ]]; then
    return 0
  fi

  echo "[$(TZ='Asia/Taipei' date '+%Y-%m-%d %H:%M:%S TWT')] [STORM TRIGGERED] ${reason}"
  echo "$now_epoch" > "$COOLDOWN_FILE"
  run_audit "🚨 事件觸發緊急風控重審：${reason}"
}

run_audit() {
  local reason="${1:-每週例行深度 AI 財報／籌碼／選股重審}"
  if [[ -z "$AGY_BIN" || ! -x "$AGY_BIN" ]]; then
    echo "[ERROR] 'agy' CLI not found in PATH." >&2
    exit 1
  fi

  exec 9>"$LOCK_FILE"
  if ! flock -n 9; then
    echo "[SKIP] Another agy re-audit is already running (lock: $LOCK_FILE)."
    exit 0
  fi

  cd "$WORK_DIR"

  local date_tag run_log prompt_text
  date_tag="$(TZ='Asia/Taipei' date '+%Y-%m-%d_%H%M')"
  run_log="${LOG_DIR}/agy_reaudit_${date_tag}.log"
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

  local attempt=1
  local max_attempts=2
  local exit_code=1

  while [[ $attempt -le $max_attempts ]]; do
    echo "=== [$(TZ='Asia/Taipei' date '+%Y-%m-%d %H:%M:%S TWT')] Starting agy Deep Re-Audit (${reason}) [attempt ${attempt}/${max_attempts}] ===" | tee -a "$run_log"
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

  ls -1t "${LOG_DIR}"/agy_reaudit_*.log 2>/dev/null | tail -n +15 | xargs -r rm -f
  return "$exit_code"
}

case "${1:-check}" in
  run)
    run_audit "${2:-每週例行深度 AI 財報／籌碼／選股重審}"
    ;;
  auto-check)
    auto_check
    ;;
  test-storm)
    out="$(detect_storm_triggers || true)"
    echo "[TEST-STORM] ${out:-NO_STORM_DETECTED}"
    ;;
  check)
    check_env
    ;;
  *)
    echo "Usage: $0 {check|run [reason]|auto-check|test-storm}" >&2
    exit 2
    ;;
esac
