#!/usr/bin/env python3
"""
Shared Strict Risk Guard & Trailing Stop Engine (`risk_guard.py`) for Alpha Stock Division.
Zero-cost, pure Python stdlib module shared across:
- `scripts/daily_settle.py`
- `scripts/intraday_advisor.py`
- `scripts/scan_candidates.py`
- `scripts/daily_calibration.py`

Implements Boss-approved strict risk controls without loosening any SL / R/R / cash rules:
1. Stepped trailing stop-loss (Stage 1 breakeven lock + Stage 2 50% partial take-profit & trailing stop, ratchet up only).
2. Pre-fill live R/R >= 2.0 gate + anti-FOMO 20MA bias <= 15% gate + declarative `macroRules`.
3. 3-tier concentration x correlation group x 1.0% NAV risk-based position sizing.
"""

from __future__ import annotations

import json
import urllib.parse
import urllib.request
from typing import Callable

TW_FEE_RATE = 0.001425
TW_STOCK_TAX_RATE = 0.003
TW_ETF_TAX_RATE = 0.001
US_FRICTION_RATE = 0.001

# Explicit correlation-group mapping for common TW/US watchlist & theme symbols
SYMBOL_CORR_GROUP_MAP: dict[str, str] = {
    # Broad market / index ETFs
    "0050.TW": "BROAD_ETF",
    "006208.TW": "BROAD_ETF",
    "SPY": "BROAD_ETF",
    "QQQ": "BROAD_ETF",
    "VOO": "BROAD_ETF",
    "00991A.TW": "SEMICONDUCTOR_AI",
    # Semiconductors / Foundry / OSAT / ASIC
    "2330.TW": "SEMICONDUCTOR_AI",
    "TSM": "SEMICONDUCTOR_AI",
    "NVDA": "SEMICONDUCTOR_AI",
    "AVGO": "SEMICONDUCTOR_AI",
    "AMD": "SEMICONDUCTOR_AI",
    "MRVL": "SEMICONDUCTOR_AI",
    "ARM": "SEMICONDUCTOR_AI",
    "3711.TW": "SEMICONDUCTOR_AI",
    "2449.TW": "SEMICONDUCTOR_AI",
    "1560.TW": "SEMICONDUCTOR_AI",
    "6223.TWO": "SEMICONDUCTOR_AI",
    "3661.TW": "SEMICONDUCTOR_AI",
    "3443.TW": "SEMICONDUCTOR_AI",
    "2454.TW": "SEMICONDUCTOR_AI",
    "3037.TW": "SEMICONDUCTOR_AI",
    "2383.TW": "SEMICONDUCTOR_AI",
    "6488.TWO": "SEMICONDUCTOR_AI",
    "3532.TW": "SEMICONDUCTOR_AI",
    # Memory / Storage / HBM
    "MU": "MEMORY_STORAGE",
    "WDC": "MEMORY_STORAGE",
    "STX": "MEMORY_STORAGE",
    "SNDK": "MEMORY_STORAGE",
    "DRAM": "MEMORY_STORAGE",
    "8299.TWO": "MEMORY_STORAGE",
    "8112.TW": "MEMORY_STORAGE",
    "8110.TW": "MEMORY_STORAGE",
    "2329.TW": "MEMORY_STORAGE",
    "2408.TW": "MEMORY_STORAGE",
    "2344.TW": "MEMORY_STORAGE",
    "2337.TW": "MEMORY_STORAGE",
    # Networking / Optical / CPO / Cloud Infra
    "ANET": "NETWORKING_OPTICAL",
    "COHR": "NETWORKING_OPTICAL",
    "LITE": "NETWORKING_OPTICAL",
    "FN": "NETWORKING_OPTICAL",
    "AAOI": "NETWORKING_OPTICAL",
    "3363.TWO": "NETWORKING_OPTICAL",
    "3163.TWO": "NETWORKING_OPTICAL",
    "4979.TWO": "NETWORKING_OPTICAL",
    "6442.TW": "NETWORKING_OPTICAL",
    "3450.TW": "NETWORKING_OPTICAL",
    # AI Software / Cybersecurity / Quantum
    "PLTR": "AI_SOFTWARE_CYBER",
    "META": "AI_SOFTWARE_CYBER",
    "MSFT": "AI_SOFTWARE_CYBER",
    "GOOGL": "AI_SOFTWARE_CYBER",
    "AMZN": "AI_SOFTWARE_CYBER",
    "CRWD": "AI_SOFTWARE_CYBER",
    "PANW": "AI_SOFTWARE_CYBER",
    "ZS": "AI_SOFTWARE_CYBER",
    "FTNT": "AI_SOFTWARE_CYBER",
    "IONQ": "QUANTUM_TECH",
    "RGTI": "QUANTUM_TECH",
    "QBTS": "QUANTUM_TECH",
    "QTUM": "QUANTUM_TECH",
    "IBM": "QUANTUM_TECH",
    # Physical AI / Robotics / Auto
    "TSLA": "ROBOTICS_AUTO",
    "ISRG": "ROBOTICS_AUTO",
    "SYK": "ROBOTICS_AUTO",
    "TER": "ROBOTICS_AUTO",
    "2049.TW": "ROBOTICS_AUTO",
    "2359.TW": "ROBOTICS_AUTO",
    "4576.TW": "ROBOTICS_AUTO",
    "1590.TW": "ROBOTICS_AUTO",
    # Power / Cooling / Nuclear / Grid
    "VRT": "POWER_COOLING",
    "VST": "POWER_COOLING",
    "CEG": "POWER_COOLING",
    "GEV": "POWER_COOLING",
    "OKLO": "POWER_COOLING",
    "SMR": "POWER_COOLING",
    "CCJ": "POWER_COOLING",
    "ETN": "POWER_COOLING",
    "3017.TW": "POWER_COOLING",
    "3324.TWO": "POWER_COOLING",
    "2308.TW": "POWER_COOLING",
    "1519.TW": "POWER_COOLING",
    "1513.TW": "POWER_COOLING",
    # Defense / Aerospace / LEO Satellite / Drone
    "LMT": "DEFENSE_SPACE",
    "RTX": "DEFENSE_SPACE",
    "NOC": "DEFENSE_SPACE",
    "KTOS": "DEFENSE_SPACE",
    "AVAV": "DEFENSE_SPACE",
    "RKLB": "DEFENSE_SPACE",
    "ASTS": "DEFENSE_SPACE",
    "PL": "DEFENSE_SPACE",
    "2634.TW": "DEFENSE_SPACE",
    "8033.TW": "DEFENSE_SPACE",
    "2313.TW": "DEFENSE_SPACE",
    "3491.TWO": "DEFENSE_SPACE",
    "6285.TW": "DEFENSE_SPACE",
    # Passive / Defensive / Dividend / Biotech
    "2420.TW": "DEFENSIVE_DIVIDEND",
    "8422.TW": "DEFENSIVE_DIVIDEND",
    "2428.TW": "PASSIVE_COMPONENTS",
    "2327.TW": "PASSIVE_COMPONENTS",
    "LLY": "BIOTECH_PHARMA",
    "NVO": "BIOTECH_PHARMA",
    "RXRX": "BIOTECH_PHARMA",
    "TEM": "BIOTECH_PHARMA",
    "6446.TW": "BIOTECH_PHARMA",
    "1795.TW": "BIOTECH_PHARMA",
}

THEME_TO_CORR_GROUP: dict[str, str] = {
    "quantum_computing": "QUANTUM_TECH",
    "physical_ai_robotics": "ROBOTICS_AUTO",
    "pqc_ai_cybersecurity": "AI_SOFTWARE_CYBER",
    "leo_satellite_space_ai": "DEFENSE_SPACE",
    "drone_defense_supply_chain": "DEFENSE_SPACE",
    "memory_dram_price_hike": "MEMORY_STORAGE",
    "silicon_photonics_cpo": "NETWORKING_OPTICAL",
    "passive_wafer_price_hike": "PASSIVE_COMPONENTS",
    "custom_asic_ip": "SEMICONDUCTOR_AI",
    "liquid_cooling_power": "POWER_COOLING",
    "nuclear_ai_power_grid": "POWER_COOLING",
    "biotech_pharma": "BIOTECH_PHARMA",
}


def infer_corr_group(item: dict) -> str:
    """Infer correlation group from explicit `corrGroup`, symbol map, themeId, or sector/name keywords."""
    explicit = str(item.get("corrGroup") or "").strip()
    if explicit:
        return explicit

    sym = str(item.get("symbol") or "").strip().upper()
    if sym in SYMBOL_CORR_GROUP_MAP:
        return SYMBOL_CORR_GROUP_MAP[sym]

    theme_id = str(item.get("themeId") or "").strip()
    if theme_id in THEME_TO_CORR_GROUP:
        return THEME_TO_CORR_GROUP[theme_id]

    blob = " ".join(
        str(item.get(k) or "")
        for k in ("sector", "category", "thesis", "note", "name", "role")
    ).lower()

    if any(k in blob for k in ("記憶體", "dram", "nand", "hbm", "storage", "flash")):
        return "MEMORY_STORAGE"
    if any(k in blob for k in ("矽光子", "cpo", "光通訊", "交換器", "optical", "network")):
        return "NETWORKING_OPTICAL"
    if any(k in blob for k in ("量子", "quantum")):
        return "QUANTUM_TECH"
    if any(k in blob for k in ("資安", "cyber", "pqc", "軟體", "software", "cloud")):
        return "AI_SOFTWARE_CYBER"
    if any(k in blob for k in ("機器人", "robot", "自駕", "自動駕駛", "optimus")):
        return "ROBOTICS_AUTO"
    if any(k in blob for k in ("液冷", "散熱", "核能", "smr", "電力", "重電", "電源", "cooling", "power", "nuclear")):
        return "POWER_COOLING"
    if any(k in blob for k in ("衛星", "太空", "無人機", "軍工", "國防", "space", "drone", "defense")):
        return "DEFENSE_SPACE"
    if any(k in blob for k in ("生技", "新藥", "醫療", "biotech", "pharma")):
        return "BIOTECH_PHARMA"
    if any(k in blob for k in ("被動元件", "電容", "電阻", "載板", "矽晶圓")):
        return "PASSIVE_COMPONENTS"
    if any(k in blob for k in ("半導體", "台積", "晶圓", "封測", "asic", "gpu", "測試", "ai晶片", "semiconductor")):
        return "SEMICONDUCTOR_AI"
    if any(k in blob for k in ("etf", "台灣50", "權值")):
        return "BROAD_ETF"

    mkt = str(item.get("market") or "").upper()
    if mkt.startswith("TW") or sym.endswith(".TW") or sym.endswith(".TWO"):
        return "OTHER_TW"
    return "OTHER_US"


def fetch_price_and_mas_full(symbol: str, range_str: str = "1y", timeout: int = 10) -> tuple[float | None, float | None, float | None, float | None]:
    """Fetch regularMarketPrice (or latest close) along with MA20, MA50, MA200 using Yahoo Finance chart API."""
    url = f"https://query1.finance.yahoo.com/v8/finance/chart/{urllib.parse.quote(symbol)}?range={range_str}&interval=1d"
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            d = json.loads(r.read().decode("utf-8"))
        res = d["chart"]["result"][0]
        meta = res.get("meta", {})
        closes = [float(c) for c in (res["indicators"]["quote"][0].get("close") or []) if c is not None]

        reg_px = meta.get("regularMarketPrice")
        if reg_px is not None and float(reg_px) > 0:
            px = round(float(reg_px), 2)
        elif closes:
            px = round(float(closes[-1]), 2)
        else:
            return None, None, None, None

        ma20 = round(sum(closes[-20:]) / min(20, len(closes)), 2) if closes else px
        ma50 = round(sum(closes[-50:]) / min(50, len(closes)), 2) if len(closes) >= 20 else None
        ma200 = round(sum(closes[-200:]) / 200, 2) if len(closes) >= 200 else None
        return px, ma20, ma50, ma200
    except Exception:
        return None, None, None, None


def check_macro_rules(
    po: dict,
    fx: float,
    vix: float,
    twii_px: float,
    px: float,
    ma50: float | None,
    is_breakout_only: bool,
) -> tuple[bool, str]:
    """
    Evaluate both legacy CRO macro filters and optional declarative `macroRules` (`maxFx`, `maxVix`, `minTwii`).
    Returns (macro_ok, reject_reason).
    """
    sym = str(po.get("symbol") or "")
    is_tw = str(po.get("market") or "").upper().startswith("TW")

    # Legacy symbol-specific & systemic CRO filters (preserved for full backward compatibility)
    if sym == "3711.TW" and fx >= 32.90:
        return False, f"CRO匯率濾網：USD/TWD {fx} >= 32.90"
    if sym == "ANET" and vix > 0 and vix >= 25.0:
        return False, f"CRO波動濾網：VIX {vix} >= 25.0"
    if sym == "6223.TWO" and twii_px > 0 and twii_px < 40200:
        return False, f"CRO大盤濾網：TWII {twii_px:,.0f} < 40,200"
    if is_tw and is_breakout_only and twii_px > 0 and twii_px < 40200 and not po.get("allowBelowTwiiFilter"):
        return False, f"系統性台股濾網：TWII {twii_px:,.0f} < 40,200"
    if is_breakout_only and vix > 20.0 and fx > 32.90 and ma50 and px < float(ma50):
        return False, f"逆風季線濾網：VIX {vix}>20 且 USD/TWD {fx}>32.90，禁季線({ma50})下突破單"

    # Optional declarative `macroRules` (`maxFx`, `maxVix`, `minTwii`)
    rules = po.get("macroRules")
    if isinstance(rules, dict):
        max_fx = rules.get("maxFx")
        if max_fx is not None and fx > 0 and fx > float(max_fx):
            return False, f"macroRules.maxFx 擋單：USD/TWD {fx} > {max_fx}"
        max_vix = rules.get("maxVix")
        if max_vix is not None and vix > 0 and vix > float(max_vix):
            return False, f"macroRules.maxVix 擋單：VIX {vix} > {max_vix}"
        min_twii = rules.get("minTwii")
        if min_twii is not None and twii_px > 0 and twii_px < float(min_twii):
            return False, f"macroRules.minTwii 擋單：TWII {twii_px:,.0f} < {float(min_twii):,.0f}"

    return True, ""


def compute_portfolio_nav(pf: dict) -> float:
    cash = float((pf.get("summary") or {}).get("cashTwd") or 0.0)
    mkt_val = sum(float(p.get("marketValueTwd") or 0.0) for p in pf.get("positions", []))
    nav = cash + mkt_val
    if nav <= 0:
        nav = float((pf.get("summary") or {}).get("navTwd") or pf.get("initialCapitalTwd") or 1000000.0)
    return nav


def evaluate_buy_risk_gates(
    pf: dict,
    po: dict,
    fill_px: float,
    fx: float,
    cash_floor: float,
    calc_buy_cost_fn: Callable[[str, int, float, float], tuple[int, int]],
    ma20: float | None = None,
    is_breakout_only: bool = False,
) -> dict:
    """
    Strict pre-fill risk validation & Risk-Based Position Sizing:
    1. Anti-FOMO 20MA bias <= 15.0% (for breakout entries).
    2. Live R/R >= 2.0 & stopLoss < fill_px.
    3. Single-trade max stop-loss risk <= 1.0% NAV (auto-reduces shares; rejects if < 1 share).
    4. 3-tier concentration & correlation limits:
       - TW market total cost <= 45% NAV AND TW position count <= 4
       - US market total cost <= 60% NAV
       - Same `corrGroup` total cost <= 30% NAV AND count <= 2
       - Post-trade cash >= cash_floor
    Returns dict: {ok, reason, shares, costTwd, fee, liveRr, corrGroup, resized, origShares}
    """
    market = str(po.get("market") or "")
    is_tw = market.upper().startswith("TW")
    is_us = market.upper().startswith("US")
    stop_px = float(po.get("stopLoss") or 0.0)
    target_px = float(po.get("targetPrice") or 0.0)
    orig_shares = int(po.get("shares") or 0)
    corr_group = infer_corr_group(po)

    # 1. Anti-FOMO 20MA bias gate
    if is_breakout_only and ma20 is not None and float(ma20) > 0:
        bias20_pct = ((fill_px - float(ma20)) / float(ma20)) * 100.0
        if bias20_pct > 15.0:
            return {
                "ok": False,
                "reason": f"反FOMO擋單：20MA乖離 {bias20_pct:+.2f}% > +15.0%（MA20={ma20}）",
                "corrGroup": corr_group,
            }

    # 2. Live R/R >= 2.0 gate
    if stop_px <= 0 or stop_px >= fill_px:
        return {
            "ok": False,
            "reason": f"停損無效擋單：stopLoss({stop_px}) >= fill_px({fill_px})",
            "corrGroup": corr_group,
        }
    live_rr = (target_px - fill_px) / max(0.01, fill_px - stop_px)
    if live_rr < 2.0:
        return {
            "ok": False,
            "reason": f"即時風報比不足擋單：live_rr={live_rr:.2f} < 2.00（fill={fill_px}, stop={stop_px}, target={target_px}）",
            "liveRr": round(live_rr, 2),
            "corrGroup": corr_group,
        }

    if orig_shares < 1:
        return {
            "ok": False,
            "reason": f"下單股數無效：{orig_shares}",
            "liveRr": round(live_rr, 2),
            "corrGroup": corr_group,
        }

    # 3. Risk-Based Position Sizing: single-trade stop-loss risk <= 1.0% NAV
    nav = compute_portfolio_nav(pf)
    max_risk_twd = nav * 0.01
    fx_mult = fx if is_us else 1.0
    risk_per_share_twd = (fill_px - stop_px) * fx_mult

    shares = orig_shares
    resized = False
    if risk_per_share_twd * shares > max_risk_twd:
        sized = int(max_risk_twd // risk_per_share_twd)
        if sized < 1:
            return {
                "ok": False,
                "reason": f"單筆風險超限擋單：1股停損風險 NT${risk_per_share_twd:,.0f} > 1.0% NAV上限 NT${max_risk_twd:,.0f}",
                "liveRr": round(live_rr, 2),
                "corrGroup": corr_group,
            }
        shares = sized
        resized = True

    cost_twd, fee = calc_buy_cost_fn(market, shares, fill_px, fx)

    # 4. 3-tier concentration & correlation checks
    positions = pf.get("positions", [])
    if is_tw:
        tw_positions = [p for p in positions if str(p.get("market") or "").upper().startswith("TW")]
        tw_count = len(tw_positions)
        tw_cost = sum(int(p.get("costBasisTwd") or 0) for p in tw_positions)
        if tw_count >= 4:
            return {
                "ok": False,
                "reason": f"台股檔數上限擋單：現有 {tw_count} 檔 >= 上限 4 檔",
                "liveRr": round(live_rr, 2),
                "corrGroup": corr_group,
            }
        if (tw_cost + cost_twd) > nav * 0.45:
            return {
                "ok": False,
                "reason": f"台股曝險上限擋單：買後總成本 NT${tw_cost + cost_twd:,} ({(tw_cost + cost_twd)/nav*100:.1f}%) > 45% NAV",
                "liveRr": round(live_rr, 2),
                "corrGroup": corr_group,
            }
    elif is_us:
        us_positions = [p for p in positions if str(p.get("market") or "").upper().startswith("US")]
        us_cost = sum(int(p.get("costBasisTwd") or 0) for p in us_positions)
        if (us_cost + cost_twd) > nav * 0.60:
            return {
                "ok": False,
                "reason": f"美股曝險上限擋單：買後總成本 NT${us_cost + cost_twd:,} ({(us_cost + cost_twd)/nav*100:.1f}%) > 60% NAV",
                "liveRr": round(live_rr, 2),
                "corrGroup": corr_group,
            }

    grp_positions = [p for p in positions if infer_corr_group(p) == corr_group]
    grp_count = len(grp_positions)
    grp_cost = sum(int(p.get("costBasisTwd") or 0) for p in grp_positions)
    if grp_count >= 2:
        return {
            "ok": False,
            "reason": f"相關性群組檔數擋單：{corr_group} 已有 {grp_count} 檔 >= 上限 2 檔",
            "liveRr": round(live_rr, 2),
            "corrGroup": corr_group,
        }
    if (grp_cost + cost_twd) > nav * 0.30:
        return {
            "ok": False,
            "reason": f"相關性群組曝險擋單：{corr_group} 買後成本 NT${grp_cost + cost_twd:,} ({(grp_cost + cost_twd)/nav*100:.1f}%) > 30% NAV",
            "liveRr": round(live_rr, 2),
            "corrGroup": corr_group,
        }

    # 5. Cash reserve floor
    cash_twd = float((pf.get("summary") or {}).get("cashTwd") or 0.0)
    if (cash_twd - cost_twd) < cash_floor:
        return {
            "ok": False,
            "reason": f"現金底線擋單：買後餘額 NT${cash_twd - cost_twd:,.0f} < 保底 NT${cash_floor:,.0f}",
            "liveRr": round(live_rr, 2),
            "corrGroup": corr_group,
        }

    return {
        "ok": True,
        "reason": "",
        "shares": shares,
        "origShares": orig_shares,
        "resized": resized,
        "costTwd": cost_twd,
        "fee": fee,
        "liveRr": round(live_rr, 2),
        "corrGroup": corr_group,
    }


def apply_trailing_stop_and_partial_tp(
    pf: dict,
    pos: dict,
    px: float,
    ma20: float | None,
    fx: float,
    event_date: str,
    calc_sell_proceeds_fn: Callable[[dict, float, float], tuple[int, int]],
) -> list[str]:
    """
    Apply stepped trailing stop & 50% partial take-profit to an open position (ratchet up ONLY):
    - Stage 1 (Breakeven Lock): unrealized >= +8.0% OR >= 1.0R and trailingStage < 1
      -> stopLoss = max(stopLoss, round(entryPrice * 1.006, 2)), trailingStage = 1
    - Stage 2 (50% Partial TP + Trailing Stop): unrealized >= +12.0% OR >= 1.5R and trailingStage < 2 and shares >= 2
      -> sell 50% shares, book cash/fees/closedTrades(PARTIAL_TAKE_PROFIT_50PCT), update remaining shares & costBasisTwd,
         stopLoss = max(stopLoss, round(entryPrice * 1.04, 2), round(ma20, 2) if ma20 > 0 else 0), trailingStage = 2
    - Stage 2 maintenance: if already trailingStage >= 2 and ma20 > 0, ratchet stopLoss up if round(ma20, 2) > stopLoss
      (and round(ma20, 2) < px).
    Returns list of human-readable event log strings.
    """
    events: list[str] = []
    entry_px = float(pos.get("entryPrice") or 0.0)
    if entry_px <= 0 or px <= 0:
        return events

    stage = int(pos.get("trailingStage") or 0)
    cur_stop = float(pos.get("stopLoss") or 0.0)

    # Preserve initial 1R distance before any stop-loss ratchet
    init_risk = float(pos.get("initialRiskPerShare") or 0.0)
    if init_risk <= 0 and stage == 0 and entry_px > cur_stop > 0:
        init_risk = round(entry_px - cur_stop, 4)
        pos["initialRiskPerShare"] = init_risk

    pnl_pct = ((px - entry_px) / entry_px) * 100.0
    r_mult = ((px - entry_px) / init_risk) if init_risk > 0 else 0.0

    # Stage 1: Breakeven lock
    if stage < 1 and (pnl_pct >= 8.0 or r_mult >= 1.0):
        be_stop = round(entry_px * 1.006, 2)
        new_stop = max(cur_stop, be_stop)
        pos["stopLoss"] = new_stop
        pos["trailingStage"] = 1
        stage = 1
        cur_stop = new_stop
        msg = (
            f"🔒【Stage 1 保本鎖啟動】{pos['symbol']} {pos['name']} 現價 {px}（+{pnl_pct:.2f}% / {r_mult:.2f}R），"
            f"停損線上移至 {new_stop}（覆蓋雙邊摩擦成本）"
        )
        events.append(msg)
        pos.setdefault("trailingEvents", []).append({"date": event_date, "stage": 1, "price": px, "newStop": new_stop})

    # Stage 2: 50% partial take-profit + trailing stop
    shares = int(pos.get("shares") or 0)
    if stage < 2 and shares >= 2 and (pnl_pct >= 12.0 or r_mult >= 1.5):
        sell_shares = shares // 2
        rem_shares = shares - sell_shares
        orig_cost = int(pos.get("costBasisTwd") or 0)
        sold_cost = round(orig_cost * (sell_shares / shares))
        rem_cost = orig_cost - sold_cost

        partial_pos = {**pos, "shares": sell_shares}
        proceeds, fee = calc_sell_proceeds_fn(partial_pos, px, fx)
        pnl = proceeds - sold_cost

        pf["summary"]["cashTwd"] += proceeds
        pf["summary"]["realizedPnlTwd"] += pnl
        pf["summary"]["totalFeesPaidTwd"] += fee
        if pnl >= 0:
            pf["summary"]["winCount"] += 1
        else:
            pf["summary"]["lossCount"] += 1

        closed_partial = {
            **pos,
            "shares": sell_shares,
            "costBasisTwd": sold_cost,
            "exitDate": event_date,
            "exitPrice": px,
            "realizedPnlTwd": pnl,
            "exitReason": "PARTIAL_TAKE_PROFIT_50PCT",
        }
        pf.setdefault("closedTrades", []).insert(0, closed_partial)

        pos["shares"] = rem_shares
        pos["costBasisTwd"] = rem_cost

        ma20_stop = round(float(ma20), 2) if (ma20 is not None and float(ma20) > 0) else 0.0
        new_stop = max(cur_stop, round(entry_px * 1.04, 2), ma20_stop)
        pos["stopLoss"] = new_stop
        pos["trailingStage"] = 2
        stage = 2
        cur_stop = new_stop
        msg = (
            f"💰【Stage 2 半倉鎖利＋移動停利】賣出 {pos['symbol']} {pos['name']} {sell_shares}股 @ {px}"
            f"（落袋 NT${pnl:+,}，剩 {rem_shares}股），停損線上移至 {new_stop}"
        )
        events.append(msg)
        pos.setdefault("trailingEvents", []).append(
            {"date": event_date, "stage": 2, "price": px, "soldShares": sell_shares, "newStop": new_stop, "pnlTwd": pnl}
        )
    elif stage >= 2 and ma20 is not None and float(ma20) > 0:
        # Maintain Stage 2 trailing stop strictly ratcheting upward along 20MA
        ma20_stop = round(float(ma20), 2)
        if ma20_stop > cur_stop and ma20_stop < px:
            pos["stopLoss"] = ma20_stop
            msg = (
                f"📈【Stage 2 移動停利上移】{pos['symbol']} {pos['name']} 20MA 上移，"
                f"停損線自 {cur_stop} 上移至 {ma20_stop}"
            )
            events.append(msg)
            pos.setdefault("trailingEvents", []).append({"date": event_date, "stage": 2, "price": px, "newStop": ma20_stop})

    # Ensure corrGroup is always populated on open positions
    if not pos.get("corrGroup"):
        pos["corrGroup"] = infer_corr_group(pos)
    if "trailingStage" not in pos:
        pos["trailingStage"] = stage

    return events
