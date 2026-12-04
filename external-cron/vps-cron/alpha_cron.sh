#!/usr/bin/env bash
# Antigravity Alpha Stock Warroom & RPG Office — Contabo VPS Precision Cron Dispatcher
# Zero dependencies (bash + curl), immune to VPS system timezone (always evaluates Asia/Taipei).
#
# Usage:
#   ./alpha_cron.sh tick      # Called every 5 mins by crontab (*/5 * * * *)
#   ./alpha_cron.sh check     # Verify GH_PAT & GitHub API connectivity (no TG spam)
#   ./alpha_cron.sh dry-run   # Print what would fire for a given TWT time:
#                             #   MOCK_TWT="Mon 08:15" ./alpha_cron.sh dry-run

set -euo pipefail

GH_OWNER="howardKung"
WARROOM_REPO="alpha-stock-warroom"
OFFICE_REPO="project-lifeblood-rpg-office"
CRYPTO_REPO="crypto-alpha-warroom"
ENV_FILE="${ALPHA_CRON_ENV:-$HOME/.alpha_cron.env}"

if [[ -f "$ENV_FILE" ]]; then
  # shellcheck disable=SC1090
  source "$ENV_FILE"
fi

DRY_RUN="${DRY_RUN:-0}"

dispatch() {
  local label="$1"
  local repo="$2"
  local workflow="$3"
  local inputs_json="$4"
  local now_log
  now_log="$(TZ='Asia/Taipei' date '+%Y-%m-%d %H:%M:%S TWT')"

  if [[ "$DRY_RUN" == "1" ]]; then
    echo "[$now_log] [DRY-RUN] $label -> $repo/$workflow inputs=$inputs_json"
    return 0
  fi

  if [[ -z "${GH_PAT:-}" ]]; then
    echo "[$now_log] [ERROR] GH_PAT is not set. Create $ENV_FILE with: GH_PAT=github_pat_xxx" >&2
    return 1
  fi

  local url="https://api.github.com/repos/${GH_OWNER}/${repo}/actions/workflows/${workflow}/dispatches"
  local body="{\"ref\":\"main\",\"inputs\":${inputs_json}}"
  local http_code
  http_code="$(curl -sS -o /tmp/alpha_cron_resp.txt -w '%{http_code}' -X POST "$url" \
    -H "Authorization: Bearer ${GH_PAT}" \
    -H "Accept: application/vnd.github+json" \
    -H "X-GitHub-Api-Version: 2022-11-28" \
    -H "User-Agent: Antigravity-VPS-Cron/1.0" \
    -H "Content-Type: application/json" \
    -d "$body")"

  if [[ "$http_code" == "204" ]]; then
    echo "[$now_log] [OK] Dispatched $label ($repo/$workflow)"
  else
    echo "[$now_log] [FAIL] $label -> HTTP $http_code: $(cat /tmp/alpha_cron_resp.txt 2>/dev/null || true)" >&2
    return 1
  fi
}

run_tick() {
  local dow hh mm hhmm
  if [[ -n "${MOCK_TWT:-}" ]]; then
    dow="${MOCK_TWT%% *}"
    hhmm="${MOCK_TWT##* }"
    hh="${hhmm%%:*}"
    mm="${hhmm##*:}"
  else
    dow="$(TZ='Asia/Taipei' date '+%a')"
    hh="$(TZ='Asia/Taipei' date '+%H')"
    mm="$(TZ='Asia/Taipei' date '+%M')"
    hhmm="${hh}:${mm}"
  fi

  local h=$((10#$hh))
  local m=$((10#$mm))
  local is_mon_fri=0
  local is_tue_sat=0

  case "$dow" in
    Mon|Tue|Wed|Thu|Fri) is_mon_fri=1 ;;
  esac
  case "$dow" in
    Tue|Wed|Thu|Fri|Sat) is_tue_sat=1 ;;
  esac

  # 1. 台股盤前 / 盤後 ＆ 美股盤前 / 盤後（daily_nav_settlement.yml）
  if [[ $is_mon_fri -eq 1 && "$hhmm" == "08:15" ]]; then
    dispatch "TW Pre-Market Brief (08:15 TWT)" "$WARROOM_REPO" "daily_nav_settlement.yml" '{"mode":"pre_tw","trigger_source":"external_cron"}'
  fi
  if [[ $is_mon_fri -eq 1 && "$hhmm" == "13:50" ]]; then
    dispatch "TW Post-Market Settlement (13:50 TWT)" "$WARROOM_REPO" "daily_nav_settlement.yml" '{"mode":"post_tw","trigger_source":"external_cron"}'
  fi
  if [[ $is_mon_fri -eq 1 && "$hhmm" == "21:00" ]]; then
    dispatch "US Pre-Market Brief (21:00 TWT)" "$WARROOM_REPO" "daily_nav_settlement.yml" '{"mode":"pre_us","trigger_source":"external_cron"}'
  fi
  if [[ $is_tue_sat -eq 1 && "$hhmm" == "05:30" ]]; then
    dispatch "US Post-Market Full Settlement (05:30 TWT)" "$WARROOM_REPO" "daily_nav_settlement.yml" '{"mode":"post_us","trigger_source":"external_cron"}'
  fi

  # 2. 台股盤中每 20 分鐘盯盤（Mon-Fri 09:00 ~ 13:20 TWT）
  if [[ $is_mon_fri -eq 1 && $((m % 20)) -eq 0 ]] && { [[ $h -ge 9 && $h -le 12 ]] || [[ $h -eq 13 && $m -le 20 ]]; }; then
    dispatch "TW Intraday 20m Radar (${hhmm} TWT)" "$WARROOM_REPO" "intraday_sniper_radar.yml" '{"trigger_source":"auto_20m"}'
  fi

  # 3. 美股冬令盤中每 20 分鐘盯盤（22:30~05:00 -> 22:40..23:40 Mon-Fri; 00:00..05:00 Tue-Sat）
  if [[ $is_mon_fri -eq 1 && $((m % 20)) -eq 0 ]] && { [[ $h -eq 22 && $m -eq 40 ]] || [[ $h -eq 23 ]]; }; then
    dispatch "US Intraday 20m Radar (${hhmm} TWT)" "$WARROOM_REPO" "intraday_sniper_radar.yml" '{"trigger_source":"auto_20m"}'
  fi
  if [[ $is_tue_sat -eq 1 && $((m % 20)) -eq 0 ]] && { [[ $h -ge 0 && $h -le 4 ]] || [[ $h -eq 5 && $m -eq 0 ]]; }; then
    dispatch "US Intraday 20m Radar (${hhmm} TWT)" "$WARROOM_REPO" "intraday_sniper_radar.yml" '{"trigger_source":"auto_20m"}'
  fi

  # 4. 24/7 RPG 辦公室同步打卡（緊接 08:15 / 13:50 / 05:30 結算後 5 分鐘）
  if [[ $is_mon_fri -eq 1 && "$hhmm" == "08:20" ]]; then
    dispatch "RPG Office Morning Sync (08:20 TWT)" "$OFFICE_REPO" "daily_office_sync.yml" '{"slot":"am","trigger_source":"external_cron"}'
  fi
  if [[ $is_mon_fri -eq 1 && "$hhmm" == "13:55" ]]; then
    dispatch "RPG Office TW Close Sync (13:55 TWT)" "$OFFICE_REPO" "daily_office_sync.yml" '{"slot":"tw","trigger_source":"external_cron"}'
  fi
  if [[ $is_tue_sat -eq 1 && "$hhmm" == "05:35" ]]; then
    dispatch "RPG Office US Close Sync (05:35 TWT)" "$OFFICE_REPO" "daily_office_sync.yml" '{"slot":"us","trigger_source":"external_cron"}'
  fi

  # 5. 二部每週兩次（週三、週日 20:00 TWT）台美股 25 檔均線重算（0 AI 額度）
  if [[ ("$dow" == "Wed" || "$dow" == "Sun") && "$hhmm" == "20:00" ]]; then
    dispatch "Semi-Weekly Boss 25-Stock Re-Audit (${dow} 20:00 TWT)" "$WARROOM_REPO" "boss_semiweekly_reaudit.yml" '{"trigger_source":"external_cron"}'
  fi

  # 6. 二部每週兩次（週三、週日 20:05 TWT）喚醒 agy CLI 執行深度 AI 財報／籌碼／選股重審（背景非阻塞執行）
  if [[ ("$dow" == "Wed" || "$dow" == "Sun") && "$hhmm" == "20:05" ]]; then
    local agy_runner="${HOME}/alpha-cron/vps_agy_reaudit.sh"
    if [[ "$DRY_RUN" == "1" ]]; then
      echo "[$(TZ='Asia/Taipei' date '+%Y-%m-%d %H:%M:%S TWT')] [DRY-RUN] agy AI Deep Re-Audit (${dow} 20:05 TWT) -> ${agy_runner} run"
    elif [[ -x "$agy_runner" ]]; then
      nohup "$agy_runner" run >> "${HOME}/alpha-cron/cron.log" 2>&1 &
      echo "[$(TZ='Asia/Taipei' date '+%Y-%m-%d %H:%M:%S TWT')] [OK] Launched background agy AI Deep Re-Audit (${dow} 20:05 TWT)"
    else
      echo "[$(TZ='Asia/Taipei' date '+%Y-%m-%d %H:%M:%S TWT')] [WARN] ${agy_runner} not found or not executable; skipped agy AI re-audit."
    fi
  fi
  # 7. 三部加密貨幣 24/7 每 20 分鐘自動撮合與淨值結算（:00 / :20 / :40 TWT，0 AI 額度）
  if [[ $((m % 20)) -eq 0 ]]; then
    dispatch "Crypto 24/7 20m Auto-Settle (${hhmm} TWT)" "$CRYPTO_REPO" "crypto_auto_settle.yml" '{}'
  fi

  # 8. 二部盤中＋週末事件型風暴／突破偵測（0 額度檢查；達標才喚醒 agy 深度重審，24h全域冷卻+72h同類防重複）
  local is_tw_storm_check=0
  local is_us_storm_check=0
  local is_wknd_storm_check=0
  if [[ $is_mon_fri -eq 1 && $m -eq 15 && $h -ge 9 && $h -le 13 ]]; then is_tw_storm_check=1; fi
  if [[ $m -eq 15 ]] && { [[ $is_mon_fri -eq 1 && $h -eq 23 ]] || [[ $is_tue_sat -eq 1 && $h -ge 0 && $h -le 4 ]]; }; then is_us_storm_check=1; fi
  if [[ ("$dow" == "Sat" || "$dow" == "Sun") && ("$hhmm" == "10:15" || "$hhmm" == "20:15") ]]; then is_wknd_storm_check=1; fi
  if [[ $is_tw_storm_check -eq 1 || $is_us_storm_check -eq 1 || $is_wknd_storm_check -eq 1 ]]; then
    local storm_runner="${HOME}/alpha-cron/vps_agy_reaudit.sh"
    if [[ "$DRY_RUN" == "1" ]]; then
      echo "[$(TZ='Asia/Taipei' date '+%Y-%m-%d %H:%M:%S TWT')] [DRY-RUN] Storm Auto-Check (${dow} ${hhmm} TWT) -> ${storm_runner} auto-check"
    elif [[ -x "$storm_runner" ]]; then
      nohup "$storm_runner" auto-check >> "${HOME}/alpha-cron/cron.log" 2>&1 &
    fi
  fi

  # 9. 三部加密貨幣 24/7 每 2 小時（偶數小時 :35 TWT）0-額度風暴／突破偵測（達標才喚醒 agy，24h全域/72h同類冷卻）
  if [[ $m -eq 35 && $((h % 2)) -eq 0 ]]; then
    local crypto_runner="${HOME}/alpha-cron/vps_crypto_reaudit.sh"
    if [[ "$DRY_RUN" == "1" ]]; then
      echo "[$(TZ='Asia/Taipei' date '+%Y-%m-%d %H:%M:%S TWT')] [DRY-RUN] Crypto Div3 Sensor (${dow} ${hhmm} TWT) -> ${crypto_runner} auto-check"
    elif [[ -x "$crypto_runner" ]]; then
      nohup "$crypto_runner" auto-check >> "${HOME}/alpha-cron/cron.log" 2>&1 &
    fi
  fi
}

check_pat() {
  if [[ -z "${GH_PAT:-}" ]]; then
    echo "[ERROR] GH_PAT not found in $ENV_FILE" >&2
    exit 1
  fi
  for repo in "$WARROOM_REPO" "$OFFICE_REPO" "$CRYPTO_REPO"; do
    local code
    code="$(curl -sS -o /dev/null -w '%{http_code}' \
      -H "Authorization: Bearer ${GH_PAT}" \
      -H "Accept: application/vnd.github+json" \
      -H "X-GitHub-Api-Version: 2022-11-28" \
      "https://api.github.com/repos/${GH_OWNER}/${repo}/actions/workflows")"
    if [[ "$code" == "200" ]]; then
      echo "[OK] GitHub Actions API reachable for ${GH_OWNER}/${repo} (HTTP 200)"
    else
      echo "[FAIL] ${GH_OWNER}/${repo} returned HTTP ${code} (check GH_PAT permissions!)" >&2
      exit 1
    fi
  done
  echo "[READY] Current Taiwan Time: $(TZ='Asia/Taipei' date '+%Y-%m-%d %H:%M:%S %a TWT')"
}

cmd="${1:-tick}"
case "$cmd" in
  tick)
    run_tick
    ;;
  dry-run)
    DRY_RUN=1 run_tick
    ;;
  check)
    check_pat
    ;;
  *)
    echo "Usage: $0 {tick|check|dry-run}" >&2
    exit 2
    ;;
esac
