#!/usr/bin/env bash
# ==============================================================================
# Antigravity Group — Old VPS Export / Backup Packager
# Packages all group cron scripts, secrets (.env), cooldown state files, logs,
# and crontab entries into ~/antigravity-vps-bundle.tar.gz (mode 600).
#
# Excludes ~/alpha-cron/workspace (git clones) to keep the archive small.
# Does NOT contain or upload any secrets anywhere — everything stays local.
#
# Usage:
#   bash export_vps.sh                     # Export bundle (safe, read-only)
#   bash export_vps.sh --output /path.tgz  # Custom output path
#   bash export_vps.sh --disable-old-cron  # ONLY after new VPS is verified!
# ==============================================================================
set -euo pipefail

OUTPUT="${HOME}/antigravity-vps-bundle.tar.gz"
DISABLE_OLD_CRON=0

while [[ $# -gt 0 ]]; do
  case "$1" in
    --output|-o)
      OUTPUT="${2:-}"
      if [[ -z "$OUTPUT" ]]; then
        echo "[ERROR] --output requires a file path." >&2
        exit 2
      fi
      shift 2
      ;;
    --disable-old-cron)
      DISABLE_OLD_CRON=1
      shift
      ;;
    -h|--help)
      sed -n '2,15p' "$0" | sed 's/^# \{0,1\}//'
      exit 0
      ;;
    *)
      echo "[ERROR] Unknown option: $1" >&2
      exit 2
      ;;
  esac
done

if [[ "$DISABLE_OLD_CRON" -eq 1 ]]; then
  echo "[INFO] Disabling Antigravity cron entries on this old VPS..."
  existing="$(crontab -l 2>/dev/null || true)"
  if [[ -z "$existing" ]]; then
    echo "[OK] No crontab found; nothing to remove."
    exit 0
  fi
  mkdir -p "${HOME}/vps-migration-backup"
  printf '%s\n' "$existing" > "${HOME}/vps-migration-backup/crontab.disabled.$(date +%Y%m%d_%H%M%S).txt"
  filtered="$(printf '%s\n' "$existing" | grep -Ev 'alpha_cron\.sh|vps_quant_cron\.sh' || true)"
  if [[ -n "$filtered" ]]; then
    printf '%s\n' "$filtered" | crontab -
  else
    crontab -r 2>/dev/null || true
  fi
  echo "[OK] Removed alpha_cron.sh / vps_quant_cron.sh from crontab."
  echo "[INFO] Backup saved in ~/vps-migration-backup/"
  echo "[INFO] Current remaining crontab:"
  crontab -l 2>/dev/null || echo "  (empty)"
  exit 0
fi

echo "============================================================"
echo " Antigravity Group — Old VPS Export"
echo " Time (TWT): $(TZ='Asia/Taipei' date '+%Y-%m-%d %H:%M:%S %a TWT')"
echo "============================================================"

BACKUP_DIR="${HOME}/vps-migration-backup"
mkdir -p "$BACKUP_DIR"

# 1. Save current crontab
crontab -l > "${BACKUP_DIR}/crontab.txt" 2>/dev/null || : > "${BACKUP_DIR}/crontab.txt"
echo "[OK] Saved crontab to ${BACKUP_DIR}/crontab.txt ($(wc -l < "${BACKUP_DIR}/crontab.txt") lines)"

# 2. Collect existing targets only (avoid noisy warnings)
TARGETS=()
add_if_exists() {
  local rel="$1"
  if [[ -e "${HOME}/${rel}" ]]; then
    TARGETS+=("$rel")
    echo "  + ~/${rel}"
  fi
}

echo "[INFO] Items to include in bundle:"
add_if_exists "alpha-cron"
add_if_exists "quant-cron"
add_if_exists ".alpha_cron.env"
add_if_exists ".quant_cron.env"
add_if_exists ".gemini/antigravity-cli/rpg_office_env.json"
add_if_exists ".gemini/antigravity-cli/agy_quota_sync.py"
add_if_exists "vps-migration-backup/crontab.txt"

if [[ ${#TARGETS[@]} -eq 0 ]]; then
  echo "[ERROR] No Antigravity VPS files found under \$HOME (${HOME})." >&2
  exit 1
fi

# 3. Create compressed tarball excluding git workspace cache
tar -czf "$OUTPUT" \
  --exclude='alpha-cron/workspace' \
  --ignore-failed-read \
  -C "$HOME" \
  "${TARGETS[@]}"
chmod 600 "$OUTPUT"

echo ""
echo "[OK] Bundle created: ${OUTPUT}"
ls -lh "$OUTPUT"
if command -v sha256sum >/dev/null 2>&1; then
  echo "[SHA256] $(sha256sum "$OUTPUT" | awk '{print $1}')"
fi

# 4. Gentle heads-up for any extra services not covered by this script
echo ""
echo "[CHECK] Non-group items reminder:"
other_cron="$(grep -Ev '^[[:space:]]*($|#)|alpha_cron\.sh|vps_quant_cron\.sh' "${BACKUP_DIR}/crontab.txt" || true)"
if [[ -n "$other_cron" ]]; then
  echo "  - Found extra crontab entries (already backed up in crontab.txt):"
  printf '%s\n' "$other_cron" | sed 's/^/      /'
fi
if command -v docker >/dev/null 2>&1; then
  running_c="$(docker ps --format '{{.Names}}' 2>/dev/null || true)"
  if [[ -n "$running_c" ]]; then
    echo "  - Running Docker containers detected (not bundled): $(echo "$running_c" | tr '\n' ' ')"
  fi
fi
if command -v pm2 >/dev/null 2>&1; then
  echo "  - pm2 detected (run 'pm2 list' if you have Node services to migrate)"
fi

echo ""
echo "============================================================"
echo " Next Steps:"
echo "  1. Copy bundle to new VPS:"
echo "       scp ${OUTPUT} user@NEW_VPS_IP:~/"
echo "  2. On the new VPS, run:"
echo "       curl -fsSL https://raw.githubusercontent.com/howardKung/alpha-stock-warroom/main/external-cron/vps-cron/import_vps.sh | bash"
echo "  3. After verifying the new VPS works, disable old cron here:"
echo "       bash $0 --disable-old-cron"
echo "       rm -f ${OUTPUT}"
echo "============================================================"
