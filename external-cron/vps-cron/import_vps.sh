#!/usr/bin/env bash
# ==============================================================================
# Antigravity Group — New VPS Import / Restore Installer
# Restores ~/antigravity-vps-bundle.tar.gz into $HOME, locks secret permissions,
# verifies CLI tools & GitHub API connectivity, and safely merges crontab
# entries WITHOUT wiping unrelated cron jobs on the new VPS.
#
# Also supports --fresh to install clean latest scripts directly from GitHub
# (you will then fill ~/.alpha_cron.env manually).
#
# Usage:
#   bash import_vps.sh                         # Restore ~/antigravity-vps-bundle.tar.gz
#   bash import_vps.sh /path/to/bundle.tar.gz  # Restore custom bundle path
#   bash import_vps.sh --fresh                 # Fresh install scripts from GitHub
#   bash import_vps.sh --update-scripts        # Also pull latest scripts after restore
#   bash import_vps.sh --no-cron               # Skip updating crontab
# ==============================================================================
set -euo pipefail

BUNDLE="${HOME}/antigravity-vps-bundle.tar.gz"
FRESH=0
UPDATE_SCRIPTS=0
INSTALL_CRON=1

while [[ $# -gt 0 ]]; do
  case "$1" in
    --fresh)
      FRESH=1
      shift
      ;;
    --update-scripts)
      UPDATE_SCRIPTS=1
      shift
      ;;
    --no-cron)
      INSTALL_CRON=0
      shift
      ;;
    -h|--help)
      sed -n '2,18p' "$0" | sed 's/^# \{0,1\}//'
      exit 0
      ;;
    -*)
      echo "[ERROR] Unknown option: $1" >&2
      exit 2
      ;;
    *)
      BUNDLE="$1"
      shift
      ;;
  esac
done

RAW_BASE="https://raw.githubusercontent.com/howardKung"

download_latest_scripts() {
  echo "[INFO] Downloading latest scripts from GitHub main..."
  mkdir -p "${HOME}/alpha-cron" "${HOME}/quant-cron"
  curl -fsSL "${RAW_BASE}/alpha-stock-warroom/main/external-cron/vps-cron/alpha_cron.sh" -o "${HOME}/alpha-cron/alpha_cron.sh"
  curl -fsSL "${RAW_BASE}/alpha-stock-warroom/main/external-cron/vps-cron/vps_agy_reaudit.sh" -o "${HOME}/alpha-cron/vps_agy_reaudit.sh"
  curl -fsSL "${RAW_BASE}/alpha-stock-warroom/main/external-cron/vps-cron/vps_crypto_reaudit.sh" -o "${HOME}/alpha-cron/vps_crypto_reaudit.sh"
  curl -fsSL "${RAW_BASE}/quant-strategy-lab/main/scripts/vps_quant_cron.sh" -o "${HOME}/quant-cron/vps_quant_cron.sh"
  chmod +x "${HOME}/alpha-cron/"*.sh "${HOME}/quant-cron/"*.sh
  echo "[OK] Scripts downloaded and marked executable."
}

echo "============================================================"
echo " Antigravity Group — New VPS Import / Setup"
echo " Time (TWT): $(TZ='Asia/Taipei' date '+%Y-%m-%d %H:%M:%S %a TWT')"
echo "============================================================"

# 1. Restore bundle or fresh download
if [[ "$FRESH" -eq 1 ]]; then
  download_latest_scripts
else
  if [[ ! -f "$BUNDLE" ]]; then
    echo "[ERROR] Bundle not found: ${BUNDLE}" >&2
    echo "        Copy it from your old VPS first:" >&2
    echo "          scp user@OLD_VPS_IP:~/antigravity-vps-bundle.tar.gz ~/" >&2
    echo "        Or do a fresh install without the old bundle:" >&2
    echo "          bash $0 --fresh" >&2
    exit 1
  fi
  echo "[INFO] Extracting ${BUNDLE} -> ${HOME} ..."
  tar -xzf "$BUNDLE" -C "$HOME"
  echo "[OK] Extracted bundle."
  if [[ "$UPDATE_SCRIPTS" -eq 1 ]]; then
    download_latest_scripts
  fi
fi

# 2. Enforce safe permissions
chmod 600 "${HOME}/.alpha_cron.env" "${HOME}/.quant_cron.env" "${HOME}/.gemini/antigravity-cli/rpg_office_env.json" 2>/dev/null || true
chmod +x "${HOME}/alpha-cron/"*.sh "${HOME}/quant-cron/"*.sh 2>/dev/null || true
echo "[OK] Applied permissions (600 on env secrets, +x on scripts)."

# 3. Check system dependencies
echo ""
echo "[CHECK] System commands:"
MISSING=()
for cmd in bash curl python3 git flock crontab; do
  if command -v "$cmd" >/dev/null 2>&1; then
    echo "  [OK] $cmd"
  else
    echo "  [MISSING] $cmd"
    MISSING+=("$cmd")
  fi
done
if [[ ${#MISSING[@]} -gt 0 ]]; then
  echo "[WARN] Missing commands: ${MISSING[*]}"
  echo "       On Ubuntu/Debian, install with:"
  echo "         sudo apt-get update && sudo apt-get install -y curl python3 git util-linux cron"
fi

echo ""
echo "[CHECK] Optional AI re-audit tools (only needed for vps_agy_reaudit.sh / vps_crypto_reaudit.sh):"
if command -v gh >/dev/null 2>&1; then
  if gh auth status >/dev/null 2>&1; then
    echo "  [OK] gh CLI authenticated"
  else
    echo "  [WARN] gh CLI installed but not logged in -> run: gh auth login"
  fi
else
  echo "  [WARN] gh CLI not installed (needed to clone/push repos during AI re-audits)"
fi

if command -v agy >/dev/null 2>&1; then
  echo "  [OK] agy CLI found at $(command -v agy)"
else
  echo "  [WARN] agy CLI not installed (optional; 0-quota API dispatchers still work without it)"
fi

# 4. Verify GitHub Actions API connectivity
echo ""
echo "[CHECK] Verifying GitHub API connectivity..."
if [[ -f "${HOME}/.alpha_cron.env" && -x "${HOME}/alpha-cron/alpha_cron.sh" ]]; then
  "${HOME}/alpha-cron/alpha_cron.sh" check || echo "[WARN] alpha_cron.sh check failed — verify GH_PAT in ~/.alpha_cron.env"
else
  echo "[WARN] ~/.alpha_cron.env not found. Create it with:"
  echo "       printf 'GH_PAT=%s\n' '<YOUR_GITHUB_PAT>' > ~/.alpha_cron.env && chmod 600 ~/.alpha_cron.env"
fi

if [[ -x "${HOME}/quant-cron/vps_quant_cron.sh" && ( -f "${HOME}/.quant_cron.env" || -f "${HOME}/.alpha_cron.env" ) ]]; then
  "${HOME}/quant-cron/vps_quant_cron.sh" check || echo "[WARN] vps_quant_cron.sh check failed — verify GH_PAT permissions on quant-strategy-lab"
fi

# 5. Safely merge Antigravity crontab entries
if [[ "$INSTALL_CRON" -eq 1 ]]; then
  echo ""
  echo "[INFO] Updating crontab (preserving unrelated existing entries)..."
  existing="$(crontab -l 2>/dev/null || true)"
  cleaned="$(printf '%s\n' "$existing" | grep -Ev 'alpha_cron\.sh|vps_quant_cron\.sh' || true)"

  new_entries=""
  if [[ -f "${HOME}/vps-migration-backup/crontab.txt" && "$FRESH" -eq 0 ]]; then
    new_entries="$(grep -E 'alpha_cron\.sh|vps_quant_cron\.sh' "${HOME}/vps-migration-backup/crontab.txt" || true)"
  fi

  if [[ -z "$new_entries" ]]; then
    new_entries="$(cat <<'EOF'
*/5 * * * * $HOME/alpha-cron/alpha_cron.sh tick >> $HOME/alpha-cron/cron.log 2>&1
30 6,14,22 * * * TZ=Asia/Taipei $HOME/quant-cron/vps_quant_cron.sh dispatch >> $HOME/quant-cron/cron.log 2>&1
5 0,4,8,12,16,20 * * * TZ=Asia/Taipei $HOME/quant-cron/vps_quant_cron.sh crypto >> $HOME/quant-cron/cron.log 2>&1
EOF
)"
  fi

  {
    if [[ -n "$cleaned" ]]; then
      printf '%s\n' "$cleaned"
    fi
    printf '%s\n' "$new_entries"
  } | crontab -

  echo "[OK] Installed crontab entries:"
  crontab -l | grep -E 'alpha_cron\.sh|vps_quant_cron\.sh' | sed 's/^/  /'
fi

echo ""
echo "============================================================"
echo " Done! Recommended verification:"
echo "  1. Watch logs after 5-20 mins:"
echo "       tail -n 20 ~/alpha-cron/cron.log ~/quant-cron/cron.log"
echo "  2. Once confirmed, disable cron on the OLD VPS so jobs do not double-fire!"
echo "  3. Delete the bundle on BOTH VPSes (it contains secrets):"
echo "       rm -f ${BUNDLE}"
echo "============================================================"
