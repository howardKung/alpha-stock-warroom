#!/usr/bin/env python3
"""
12-Theme Radar -> Candidate Queue Automated Pipeline (`scan_candidates.py`).
$0 pure Python (stdlib only, 0 AI quota).

Scans `boss_watchlist.json` (`themeWatchlists.themes`) and filters symbols passing 5 strict gates:
1. 3-MA Bullish Alignment: `lastPrice > ma20 > 0` AND `lastPrice > ma50 > 0` AND (`ma200 <= 0` OR `lastPrice > ma200`).
2. Strict Anti-FOMO 20MA Bias: `0.0% <= bias20 <= 12.0%`.
3. Independent Dual-Market Macro Gates (fetched via Yahoo Finance with `User-Agent: Mozilla/5.0`):
   - TW Market: `^TWII >= 40,200`
   - US Market: `^GSPC > spx_ma50` AND `^VIX < 20.0`
4. Standardized Risk/Reward >= 2.2:
   - `stop = round(min(ma20 * 0.97, px * 0.93), 2)`
   - Standardized swing target `+20%` (`round(px * 1.20, 2)`), verifying `rr = (target - px) / (px - stop) >= 2.2`.
5. Tags `corrGroup` and excludes already held (`positions`) or queued (`pendingOrders`) symbols.

Outputs `candidate_queue.json` containing macro gate status, approved candidates, and macro-blocked candidates.
"""

from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

try:
    from risk_guard import compute_portfolio_nav, fetch_price_and_mas_full, infer_corr_group
except ImportError:
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from risk_guard import compute_portfolio_nav, fetch_price_and_mas_full, infer_corr_group

ROOT = Path(__file__).resolve().parent.parent
BOSS_WATCH_PATH = ROOT / "boss_watchlist.json"
PORTFOLIO_PATH = ROOT / "portfolio.json"
OUT_PATH = ROOT / "candidate_queue.json"
TZ_TW = ZoneInfo("Asia/Taipei")

TWII_MIN_FILTER = 40200.0
VIX_MAX_US_FILTER = 20.0
MAX_BIAS20_PCT = 12.0
MIN_RR_RATIO = 2.2
STD_SWING_TARGET_MULT = 1.20


def load_json_safe(path: Path) -> dict:
    if not path.exists():
        return {}
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return {}


def is_tw_symbol(sym: str) -> bool:
    s = str(sym or "").strip().upper()
    return s.endswith(".TW") or s.endswith(".TWO")


def fetch_macro_gates(pf: dict) -> dict:
    """Fetch live ^TWII, ^GSPC (with 50MA), ^VIX, and TWD=X to evaluate independent TW & US macro gates."""
    twii_px, _, _, _ = fetch_price_and_mas_full("^TWII", range_str="3mo", timeout=10)
    spx_px, _, spx_ma50, _ = fetch_price_and_mas_full("^GSPC", range_str="6mo", timeout=10)
    vix_px, _, _, _ = fetch_price_and_mas_full("^VIX", range_str="3mo", timeout=10)
    fx_px, _, _, _ = fetch_price_and_mas_full("TWD=X", range_str="1mo", timeout=10)

    twii_val = float(twii_px or 0.0)
    spx_val = float(spx_px or 0.0)
    spx_ma50_val = float(spx_ma50 or 0.0)
    vix_val = float(vix_px or 0.0)
    fx_val = float(fx_px or pf.get("fxUsdTwd") or 32.94)

    tw_passed = bool(twii_val >= TWII_MIN_FILTER)
    us_passed = bool(spx_val > 0 and spx_ma50_val > 0 and spx_val > spx_ma50_val and 0 < vix_val < VIX_MAX_US_FILTER)

    tw_reasons = []
    if not tw_passed:
        tw_reasons.append(f"^TWII {twii_val:,.2f} < {TWII_MIN_FILTER:,.0f}")
    us_reasons = []
    if spx_val <= 0 or spx_ma50_val <= 0:
        us_reasons.append("^GSPC / MA50 報價缺失")
    elif spx_val <= spx_ma50_val:
        us_reasons.append(f"^GSPC {spx_val:,.2f} <= 50MA {spx_ma50_val:,.2f}")
    if vix_val <= 0:
        us_reasons.append("^VIX 報價缺失")
    elif vix_val >= VIX_MAX_US_FILTER:
        us_reasons.append(f"^VIX {vix_val:.2f} >= {VIX_MAX_US_FILTER:.1f}")

    return {
        "tw": {
            "passed": tw_passed,
            "rule": f"^TWII >= {TWII_MIN_FILTER:,.0f}",
            "twiiPrice": round(twii_val, 2),
            "reason": "PASS" if tw_passed else "; ".join(tw_reasons),
        },
        "us": {
            "passed": us_passed,
            "rule": f"^GSPC > 50MA AND ^VIX < {VIX_MAX_US_FILTER:.1f}",
            "spxPrice": round(spx_val, 2),
            "spxMa50": round(spx_ma50_val, 2),
            "vixPrice": round(vix_val, 2),
            "reason": "PASS" if us_passed else "; ".join(us_reasons),
        },
        "usdTwd": round(fx_val, 3),
    }


def scan_candidates(bw: dict, pf: dict, macro_gates: dict, now_tw: datetime) -> dict:
    held_or_pending = {
        str(p.get("symbol") or "").strip().upper()
        for p in (pf.get("positions") or []) + (pf.get("pendingOrders") or [])
        if p.get("symbol")
    }
    nav = compute_portfolio_nav(pf)
    max_risk_twd = nav * 0.01
    fx = float(macro_gates.get("usdTwd") or pf.get("fxUsdTwd") or 32.94)

    themes = (bw.get("themeWatchlists") or {}).get("themes") or []

    # Deduplicate tickers across the 12 themes while preserving all theme memberships
    unique_tickers: dict[str, dict] = {}
    for theme in themes:
        tid = str(theme.get("id") or "")
        tname = str(theme.get("name") or tid)
        for tk in theme.get("tickers") or []:
            sym = str(tk.get("symbol") or "").strip().upper()
            if not sym:
                continue
            if sym not in unique_tickers:
                unique_tickers[sym] = {
                    **tk,
                    "symbol": sym,
                    "themeId": tid,
                    "themeName": tname,
                    "themes": [tname],
                }
            else:
                if tname not in unique_tickers[sym]["themes"]:
                    unique_tickers[sym]["themes"].append(tname)

    approved: list[dict] = []
    macro_blocked: list[dict] = []
    excluded_held = 0
    tech_passed_count = 0

    for sym, tk in unique_tickers.items():
        if sym in held_or_pending:
            excluded_held += 1
            continue

        px = float(tk.get("lastPrice") or 0.0)
        ma20 = float(tk.get("ma20") or 0.0)
        ma50 = float(tk.get("ma50") or 0.0)
        ma200 = float(tk.get("ma200") or 0.0)

        # Fallback live fetch only if price/MA20/MA50 missing from boss_watchlist.json
        if px <= 0 or ma20 <= 0 or ma50 <= 0:
            l_px, l_m20, l_m50, l_m200 = fetch_price_and_mas_full(sym, range_str="1y", timeout=8)
            px = float(l_px or px)
            ma20 = float(l_m20 or ma20)
            ma50 = float(l_m50 or ma50)
            ma200 = float(l_m200 or ma200)

        # Gate 1: 3-MA Bullish Alignment
        if not (px > ma20 > 0 and px > ma50 > 0 and (ma200 <= 0 or px > ma200)):
            continue

        # Gate 2: Strict Anti-FOMO 20MA Bias (0.0% <= bias20 <= 12.0%)
        bias20_pct = round(((px - ma20) / ma20) * 100.0, 2)
        if not (0.0 <= bias20_pct <= MAX_BIAS20_PCT):
            continue

        # Gate 4: Standardized stop & R/R >= 2.2
        stop_px = round(min(ma20 * 0.97, px * 0.93), 2)
        if stop_px <= 0 or stop_px >= px:
            continue
        target_px = round(px * STD_SWING_TARGET_MULT, 2)
        rr = round((target_px - px) / max(0.01, px - stop_px), 2)
        if rr < MIN_RR_RATIO:
            continue

        tech_passed_count += 1

        market = "TW" if is_tw_symbol(sym) else "US"
        corr_group = infer_corr_group({**tk, "market": market})
        fx_mult = fx if market == "US" else 1.0
        risk_per_share_twd = (px - stop_px) * fx_mult
        suggested_shares = int(max_risk_twd // risk_per_share_twd) if risk_per_share_twd > 0 else 0

        macro_rules = {"minTwii": int(TWII_MIN_FILTER)} if market == "TW" else {"maxVix": VIX_MAX_US_FILTER}
        cand = {
            "symbol": sym,
            "name": tk.get("name", sym),
            "market": market,
            "corrGroup": corr_group,
            "themeId": tk.get("themeId", ""),
            "themes": tk.get("themes", []),
            "role": tk.get("role", ""),
            "lastPrice": round(px, 2),
            "ma20": round(ma20, 2),
            "ma50": round(ma50, 2),
            "ma200": round(ma200, 2),
            "bias20Pct": bias20_pct,
            "stopLoss": stop_px,
            "targetPrice": target_px,
            "riskRewardRatio": rr,
            "suggestedShares": suggested_shares,
            "macroRules": macro_rules,
            "watchTrigger": tk.get("watchTrigger", ""),
        }

        # Gate 3: Independent Dual-Market Macro Gate
        mkt_gate = macro_gates["tw"] if market == "TW" else macro_gates["us"]
        if mkt_gate["passed"]:
            cand["macroGateStatus"] = "PASSED"
            approved.append(cand)
        else:
            cand["macroGateStatus"] = "BLOCKED"
            cand["macroBlockReason"] = mkt_gate["reason"]
            macro_blocked.append(cand)

    # Sort best R/R descending, then tightest 20MA bias ascending
    approved.sort(key=lambda x: (-x["riskRewardRatio"], x["bias20Pct"]))
    macro_blocked.sort(key=lambda x: (-x["riskRewardRatio"], x["bias20Pct"]))

    return {
        "updatedAt": now_tw.strftime("%Y-%m-%d %H:%M:%S (台灣時間)"),
        "date": now_tw.strftime("%Y-%m-%d"),
        "source": "boss_watchlist.json (themeWatchlists 12 themes)",
        "criteria": {
            "threeMaBullish": "lastPrice > ma20 > 0 AND lastPrice > ma50 > 0 AND (ma200 <= 0 OR lastPrice > ma200)",
            "bias20RangePct": [0.0, MAX_BIAS20_PCT],
            "minRiskRewardRatio": MIN_RR_RATIO,
            "stopFormula": "round(min(ma20 * 0.97, px * 0.93), 2)",
            "targetFormula": f"round(px * {STD_SWING_TARGET_MULT}, 2)",
        },
        "macroGates": macro_gates,
        "summary": {
            "themesScanned": len(themes),
            "totalUniqueSymbols": len(unique_tickers),
            "excludedHeldOrPending": excluded_held,
            "technicalAndRrPassed": tech_passed_count,
            "approvedCount": len(approved),
            "macroBlockedCount": len(macro_blocked),
        },
        "approvedCandidates": approved,
        "macroBlockedCandidates": macro_blocked,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="12-Theme Radar Candidate Queue Scanner ($0 pure Python)")
    parser.add_argument("--dry-run", action="store_true", help="Print scan summary without writing candidate_queue.json")
    args = parser.parse_args()

    now_tw = datetime.now(TZ_TW)
    bw = load_json_safe(BOSS_WATCH_PATH)
    pf = load_json_safe(PORTFOLIO_PATH)
    macro_gates = fetch_macro_gates(pf)
    result = scan_candidates(bw, pf, macro_gates, now_tw)

    if not args.dry_run:
        OUT_PATH.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    s = result["summary"]
    mg = result["macroGates"]
    prefix = "[CANDIDATE-SCAN-DRY-RUN]" if args.dry_run else "[CANDIDATE-SCAN]"
    print(
        f"{prefix} {result['date']} | Scanned={s['totalUniqueSymbols']} (12 themes) | "
        f"TW_Gate={'PASS' if mg['tw']['passed'] else 'BLOCK'} (TWII={mg['tw']['twiiPrice']:,.0f}) | "
        f"US_Gate={'PASS' if mg['us']['passed'] else 'BLOCK'} (SPX={mg['us']['spxPrice']:,.0f}/MA50={mg['us']['spxMa50']:,.0f}/VIX={mg['us']['vixPrice']}) | "
        f"Approved={s['approvedCount']} | MacroBlocked={s['macroBlockedCount']}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
