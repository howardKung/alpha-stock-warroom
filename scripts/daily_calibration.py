#!/usr/bin/env python3
"""
Cross-Division Strategy Calibrator — Division 2 (TW + US Equities & Paper Fund).
Zero-Cost, Zero-AI-Quota Objective Post-Mortem & Rule Calibration Auditor (`daily_calibration.py`).

Philosophy (Checks & Balances):
  - Does NOT execute trades, place orders, or auto-modify strategy thresholds.
  - Compares previous-day / recent executions, CRO filter blocks, watchlist quadrants,
    and intraday signals against actual subsequent market prices (T+1 to T+7).
  - Logs objective accuracy metrics to `calibration_log.json` and `daily-reports/postmortem-YYYY-MM-DD.md`.
  - Escalates to Discord (#策略復盤校準官) only when:
      * A RED deviation occurs, OR
      * A YELLOW rule deviation repeats >= 2 times within 14 days (Rule Proposal opened), OR
      * >= 2 YELLOW warnings appear in one day, OR
      * `--mode weekly` (Sunday scorecard) or `--force-notify` is passed.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import urllib.parse
import urllib.request
from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parent.parent
PORTFOLIO_PATH = ROOT / "portfolio.json"
BOSS_WATCH_PATH = ROOT / "boss_watchlist.json"
PULSE_PATH = ROOT / "intraday_pulse.json"
NEWS_PATH = ROOT / "news_feed.json"
CANDIDATE_QUEUE_PATH = ROOT / "candidate_queue.json"
CAL_LOG_PATH = ROOT / "calibration_log.json"
REPORTS_DIR = ROOT / "daily-reports"

TZ_TW = ZoneInfo("Asia/Taipei")

try:
    from notify_discord import send_discord_message
    from risk_guard import infer_corr_group
except ImportError:
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from notify_discord import send_discord_message
    from risk_guard import infer_corr_group

RULE_META = {
    "DIV2_STOP_WHIPSAW": {
        "name": "停損遭洗盤／過窄嫌疑",
        "targetFile": "portfolio.json / scripts/intraday_advisor.py",
        "suggestedObservation": "檢視強制停損是否過於貼近月線或支撐雜訊區（例如考慮退至 50MA 或支撐下方 3%~5% 緩衝）。",
    },
    "DIV2_EARLY_TP": {
        "name": "停利偏保守／賣飛主升段",
        "targetFile": "portfolio.json (targetPrice) / scripts/intraday_advisor.py",
        "suggestedObservation": "強勢領頭股觸及目標價後仍強彈，觀察是否需改為分半停利＋移動停利追蹤 10MA/20MA。",
    },
    "DIV2_BAD_ENTRY": {
        "name": "新進場即套牢／假突破風險",
        "targetFile": "scripts/daily_settle.py / scripts/intraday_advisor.py",
        "suggestedObservation": "檢視該進場條件單的量比、20MA 乖離或大盤逆風過濾條件是否過寬。",
    },
    "DIV2_CRO_FILTER_STRICT": {
        "name": "CRO 風控濾網過嚴／踏空強勢段",
        "targetFile": "scripts/intraday_advisor.py / scripts/daily_settle.py",
        "suggestedObservation": "大盤或匯率濾網擋下突破單後標的續漲，累計多次可評估微調濾網門檻或改為半倉試單。",
    },
    "DIV2_STALE_PENDING_ORDER": {
        "name": "待命條件單觸發價偏離最新均線",
        "targetFile": "portfolio.json (pendingOrders)",
        "suggestedObservation": "待命單觸發價與現價/20MA 差距過大，建議於下次週三/週日 AI 重審重校觸發與停損價。",
    },
    "DIV2_TRIM_TOO_EARLY": {
        "name": "Boss 減碼提醒過早",
        "targetFile": "boss_watchlist.json (resistanceOrTrim) / scripts/intraday_advisor.py",
        "suggestedObservation": "觸及減碼區後隔日續漲 >= 5%，觀察是否僅壓在單日壓力位而實際已帶量突破。",
    },
    "DIV2_PULLBACK_FAILED": {
        "name": "Boss 強勢回測買點失靈",
        "targetFile": "boss_watchlist.json / scripts/intraday_advisor.py",
        "suggestedObservation": "Q1 領頭股回測月線買點提示後隔日續跌，確認是否有籌碼鬆動或量縮不及問題。",
    },
    "DIV2_QUADRANT_DRIFT": {
        "name": "25 檔強弱象限排序短期失真",
        "targetFile": "boss_watchlist.json (quadrant)",
        "suggestedObservation": "前日 Q1 群組平均表現明顯落後 Q4 弱勢群組，觀察市場是否正在高低切換或需等半週體檢重分層。",
    },
    "DIV2_CAPITAL_IDLE": {
        "name": "資金連續閒置踏空警報",
        "targetFile": "candidate_queue.json / portfolio.json (pendingOrders)",
        "suggestedObservation": "連續 3 個交易日現金 >= 95% 且待命掛單為 0，但市場已通過總經多頭閘門或出現合格候選標的，建議立即檢視 candidate_queue.json 補掛右側條件單。",
    },
    "DIV2_CONCENTRATION_BREACH": {
        "name": "單一市場／相關性群組集中度超標",
        "targetFile": "portfolio.json (positions) / scripts/risk_guard.py",
        "suggestedObservation": "單一市場持倉成本 > 50% NAV 或單一相關性群組 > 35% NAV，檢視是否需分批減碼或分散至低相關市場/題材。",
    },
}


def load_json_safe(path: Path) -> dict:
    if not path.exists():
        return {}
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return {}


def parse_date_safe(s: str | None) -> datetime | None:
    if not s:
        return None
    try:
        return datetime.strptime(str(s)[:10], "%Y-%m-%d").replace(tzinfo=TZ_TW)
    except Exception:
        return None


def fetch_quote_yahoo(symbol: str, cache: dict[str, dict | None]) -> dict | None:
    if symbol in cache:
        return cache[symbol]
    url = f"https://query1.finance.yahoo.com/v8/finance/chart/{urllib.parse.quote(symbol)}?range=2mo&interval=1d"
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 (Antigravity-Calibrator/1.0)"})
    try:
        with urllib.request.urlopen(req, timeout=8) as r:
            d = json.loads(r.read().decode("utf-8"))
        res = d["chart"]["result"][0]
        meta = res.get("meta", {})
        closes = [
            float(c)
            for c in ((res.get("indicators", {}).get("quote", [{}])[0].get("close")) or [])
            if c is not None
        ]
        px = float(meta.get("regularMarketPrice") or (closes[-1] if closes else 0))
        if px <= 0:
            cache[symbol] = None
            return None
        prev = float(closes[-2]) if len(closes) >= 2 else float(meta.get("previousClose") or px)
        chg = ((px - prev) / prev * 100.0) if prev > 0 else 0.0
        ma20 = (sum(closes[-20:]) / min(20, len(closes))) if closes else px
        bias20 = ((px - ma20) / ma20 * 100.0) if ma20 > 0 else 0.0
        out = {
            "price": round(px, 2),
            "chg": round(chg, 2),
            "ma20": round(ma20, 2),
            "bias20": round(bias20, 2),
        }
        cache[symbol] = out
        return out
    except Exception:
        cache[symbol] = None
        return None


def build_local_price_map(pf: dict, bw: dict, pulse: dict) -> dict[str, dict]:
    mp: dict[str, dict] = {}
    for p in pf.get("positions", []):
        sym = p.get("symbol")
        if sym and p.get("currentPrice"):
            mp[sym] = {"price": float(p["currentPrice"]), "chg": 0.0, "ma20": 0.0, "bias20": 0.0}
    for it in (bw.get("items") or []) + (bw.get("usItems") or []):
        sym = it.get("symbol")
        if sym and it.get("lastPrice"):
            px = float(it["lastPrice"])
            ma20 = float(it.get("ma20") or 0.0)
            bias20 = ((px - ma20) / ma20 * 100.0) if ma20 > 0 else 0.0
            mp[sym] = {"price": px, "chg": 0.0, "ma20": ma20, "bias20": round(bias20, 2)}
    for b in (pulse.get("bossWatchAdvices") or []) + (pulse.get("bossUsWatchAdvices") or []):
        sym = b.get("symbol")
        if sym and b.get("intradayPrice"):
            px = float(b["intradayPrice"])
            ma20 = float(b.get("ma20") or 0.0)
            bias20 = ((px - ma20) / ma20 * 100.0) if ma20 > 0 else 0.0
            mp[sym] = {
                "price": px,
                "chg": float(b.get("dayChangePct") or 0.0),
                "ma20": ma20,
                "bias20": round(bias20, 2),
            }
    return mp


def init_cal_log() -> dict:
    return {
        "division": "div2",
        "roleName": "🧭 策略復盤校準官",
        "policy": "只客觀記帳與提出規則誤差觀察提案，絕不自動修改策略參數或下單。",
        "updatedAt": "",
        "latestDate": "",
        "latestGrade": "GREEN",
        "rolling14d": {
            "runs": 0,
            "greenCount": 0,
            "yellowCount": 0,
            "redCount": 0,
            "ruleCounts": {},
        },
        "snapshots": [],
        "entries": [],
        "ruleProposals": [],
    }


def make_snapshot(pf: dict, bw: dict, pulse: dict, today_str: str) -> dict:
    watch_px = {}
    for it in (bw.get("items") or []) + (bw.get("usItems") or []):
        sym = it.get("symbol")
        if sym:
            watch_px[sym] = {
                "code": it.get("code", sym),
                "name": it.get("name", sym),
                "quadrant": it.get("quadrant", ""),
                "price": float(it.get("lastPrice") or 0.0),
                "ma20": float(it.get("ma20") or 0.0),
            }
    for adv in (pulse.get("bossWatchAdvices") or []) + (pulse.get("bossUsWatchAdvices") or []):
        sym = adv.get("symbol")
        if sym and sym in watch_px and adv.get("intradayPrice"):
            watch_px[sym]["price"] = float(adv["intradayPrice"])

    pending_snap = []
    for o in pf.get("pendingOrders", []):
        trig = float(o.get("breakoutBuyAbove") or o.get("limitPrice") or o.get("triggerPrice") or 0.0)
        pending_snap.append({
            "symbol": o.get("symbol"),
            "name": o.get("name", ""),
            "market": o.get("market", ""),
            "ruleType": o.get("ruleType", ""),
            "triggerPrice": trig,
        })

    signals_snap = []
    for s in pulse.get("bossActionableSignals") or []:
        key = str(s.get("key") or "")
        parts = key.split(":")
        code = parts[1] if len(parts) >= 2 else ""
        sig_kind = parts[2] if len(parts) >= 3 else ""
        if code:
            signals_snap.append({
                "key": key,
                "code": code,
                "kind": sig_kind,
                "type": s.get("type", ""),
                "title": s.get("title", ""),
            })

    return {
        "date": today_str,
        "navTwd": int((pf.get("summary") or {}).get("navTwd") or 1000000),
        "alphaVs0050Pct": float((pf.get("summary") or {}).get("alphaVs0050Pct") or 0.0),
        "watchPrices": watch_px,
        "pendingOrders": pending_snap,
        "signals": signals_snap,
    }


def evaluate_calibration(now_tw: datetime, pf: dict, bw: dict, pulse: dict, cal_log: dict) -> tuple[dict, list[dict], list[dict], bool]:
    """Returns (entry_dict, findings, good_calls, baseline_initialized)."""
    today_str = now_tw.strftime("%Y-%m-%d")
    local_prices = build_local_price_map(pf, bw, pulse)
    q_cache: dict[str, dict | None] = {}

    def get_quote(sym: str) -> dict | None:
        live = fetch_quote_yahoo(sym, q_cache)
        if live:
            return live
        return local_prices.get(sym)

    findings: list[dict] = []
    good_calls: list[dict] = []

    # 1. Closed trades post-mortem (within last 10 calendar days)
    for ct in pf.get("closedTrades", []):
        exit_dt = parse_date_safe(ct.get("exitDate"))
        if not exit_dt or (now_tw - exit_dt).days > 10:
            continue
        sym = ct.get("symbol", "")
        exit_px = float(ct.get("exitPrice") or 0.0)
        reason = str(ct.get("exitReason") or "")
        if not sym or exit_px <= 0:
            continue
        q = get_quote(sym)
        if not q or q["price"] <= 0:
            continue
        cur_px = q["price"]
        diff_pct = round((cur_px - exit_px) / exit_px * 100.0, 2)

        if "STOP" in reason:
            if diff_pct >= 6.0:
                findings.append({
                    "severity": "RED",
                    "ruleCode": "DIV2_STOP_WHIPSAW",
                    "symbol": sym,
                    "detail": f"{sym}({ct.get('name','')}) 於 {ct.get('exitDate')} 停損@{exit_px}，最新價 {cur_px}（已反彈 {diff_pct:+.2f}%），疑似停損過窄遭洗盤。",
                })
            elif diff_pct >= 4.0:
                findings.append({
                    "severity": "YELLOW",
                    "ruleCode": "DIV2_STOP_WHIPSAW",
                    "symbol": sym,
                    "detail": f"{sym}({ct.get('name','')}) 停損@{exit_px} 後最新回升至 {cur_px}（{diff_pct:+.2f}%），納入停損緩衝觀察。",
                })
            elif diff_pct <= 0.0:
                good_calls.append({
                    "symbol": sym,
                    "detail": f"✅ 停損正確：{sym}@{exit_px} 出場後最新 {cur_px}（{diff_pct:+.2f}%），成功避開後續續跌。",
                })
            else:
                good_calls.append({
                    "symbol": sym,
                    "detail": f"⚪ 停損後震盪持平：{sym}@{exit_px} 出場後最新 {cur_px}（{diff_pct:+.2f}%），尚未達洗盤警戒線（+4%）。",
                })
        elif "TARGET" in reason or "TP" in reason or "PROFIT" in reason:
            if diff_pct >= 8.0:
                findings.append({
                    "severity": "YELLOW",
                    "ruleCode": "DIV2_EARLY_TP",
                    "symbol": sym,
                    "detail": f"{sym}({ct.get('name','')}) 於 {ct.get('exitDate')} 停利@{exit_px}，後續續攻至 {cur_px}（{diff_pct:+.2f}%），評估強勢股分批移動停利。",
                })
            else:
                good_calls.append({
                    "symbol": sym,
                    "detail": f"✅ 停利妥當：{sym}@{exit_px} 鎖利後最新 {cur_px}（{diff_pct:+.2f}%），未明顯賣飛。",
                })

    # 2. Recent open entries check (entered within last 4 calendar days)
    for pos in pf.get("positions", []):
        ent_dt = parse_date_safe(pos.get("entryDate"))
        if not ent_dt or (now_tw - ent_dt).days > 4:
            continue
        sym = pos.get("symbol", "")
        unr_pct = float(pos.get("unrealizedPnlPct") or 0.0)
        if unr_pct <= -5.5:
            findings.append({
                "severity": "RED",
                "ruleCode": "DIV2_BAD_ENTRY",
                "symbol": sym,
                "detail": f"{sym}({pos.get('name','')}) 新進場({pos.get('entryDate')}) 即回撤 {unr_pct:+.2f}%，懷疑假突破或大盤濾網不足。",
            })
        elif unr_pct <= -3.5:
            findings.append({
                "severity": "YELLOW",
                "ruleCode": "DIV2_BAD_ENTRY",
                "symbol": sym,
                "detail": f"{sym}({pos.get('name','')}) 新進場({pos.get('entryDate')}) 帳面 {unr_pct:+.2f}%，貼近追高風險區，先記帳觀察。",
            })

    # 3. Pending orders & CRO counterfactual check
    mp = pulse.get("marketPulse") or {}
    twii_px = float(mp.get("twiiPrice") or 0.0)
    vix_px = float(mp.get("vix") or 0.0)
    fx_val = float(pf.get("fxUsdTwd") or 0.0)

    for ord_item in pf.get("pendingOrders", []):
        sym = ord_item.get("symbol", "")
        trig = float(ord_item.get("breakoutBuyAbove") or ord_item.get("limitPrice") or ord_item.get("triggerPrice") or 0.0)
        if not sym or trig <= 0:
            continue
        q = get_quote(sym)
        if not q or q["price"] <= 0:
            continue
        cur_px = q["price"]
        gap_pct = round((trig - cur_px) / cur_px * 100.0, 2)
        if abs(gap_pct) >= 12.0:
            findings.append({
                "severity": "YELLOW",
                "ruleCode": "DIV2_STALE_PENDING_ORDER",
                "symbol": sym,
                "detail": f"待命單 {sym}({ord_item.get('name','')}) 觸發價 {trig} 距現價 {cur_px} 達 {gap_pct:+.1f}%，建議於下次重審重新校準價位。",
            })
        # Counterfactual check: price exceeded breakout trigger yet stayed pending (blocked by CRO/volume filter)
        if ord_item.get("ruleType") == "BREAKOUT_ABOVE" and cur_px >= trig:
            if cur_px >= trig * 1.05:
                findings.append({
                    "severity": "YELLOW",
                    "ruleCode": "DIV2_CRO_FILTER_STRICT",
                    "symbol": sym,
                    "detail": f"{sym} 突破觸發 {trig} 仍處未成交待命（受大盤/量比/CRO濾網 TWII={twii_px}/VIX={vix_px} 擋單），現已漲至 {cur_px}（+{(cur_px-trig)/trig*100:.1f}%）。",
                })

    # 4. Prior snapshot comparison (T-1 vs today) for watchlist quadrant & intraday alerts
    prev_snaps = [s for s in cal_log.get("snapshots", []) if s.get("date") != today_str]
    prev_snap = prev_snaps[-1] if prev_snaps else None
    baseline_initialized = prev_snap is None

    if prev_snap:
        prev_watch = prev_snap.get("watchPrices") or {}
        code_to_sym = {str(v.get("code")): k for k, v in prev_watch.items() if v.get("code")}

        # Check previously blocked pending orders that may have turned down after block
        for po in prev_snap.get("pendingOrders", []):
            sym = po.get("symbol", "")
            trig = float(po.get("triggerPrice") or 0.0)
            q = get_quote(sym) if sym and trig > 0 else None
            if q and po.get("ruleType") == "BREAKOUT_ABOVE" and q["price"] <= trig * 0.96 and prev_watch.get(sym, {}).get("price", 0) >= trig:
                good_calls.append({
                    "symbol": sym,
                    "detail": f"✅ CRO 濾網救命：{sym} 前日曾摸到觸發 {trig} 被擋，今日回測 {q['price']}。",
                })

        # Check previous Boss intraday signals
        for sig in prev_snap.get("signals", []):
            code = sig.get("code", "")
            sym = code_to_sym.get(code)
            if not sym:
                continue
            prev_px = float(prev_watch.get(sym, {}).get("price") or 0.0)
            q = get_quote(sym)
            if not q or prev_px <= 0:
                continue
            ret_pct = round((q["price"] - prev_px) / prev_px * 100.0, 2)
            kind = sig.get("kind", "")
            if kind == "TRIM_ZONE":
                if ret_pct >= 5.0:
                    findings.append({
                        "severity": "YELLOW",
                        "ruleCode": "DIV2_TRIM_TOO_EARLY",
                        "symbol": sym,
                        "detail": f"前日提示 {code} 減碼區@{prev_px}，隔日卻續強至 {q['price']}（{ret_pct:+.2f}%），檢視壓力位設定。",
                    })
                elif ret_pct <= -1.5:
                    good_calls.append({
                        "symbol": sym,
                        "detail": f"✅ 減碼訊號準確：{code} 觸壓提示@{prev_px} 後回落至 {q['price']}（{ret_pct:+.2f}%）。",
                    })
            elif kind == "PULLBACK_ADD":
                if ret_pct <= -4.0:
                    findings.append({
                        "severity": "YELLOW",
                        "ruleCode": "DIV2_PULLBACK_FAILED",
                        "symbol": sym,
                        "detail": f"前日 Q1 提示 {code} 回測月線買點@{prev_px}，隔日續跌至 {q['price']}（{ret_pct:+.2f}%）。",
                    })
                elif ret_pct >= 1.5:
                    good_calls.append({
                        "symbol": sym,
                        "detail": f"✅ 低接買點命中：{code} 月線@{prev_px} 後彈升至 {q['price']}（{ret_pct:+.2f}%）。",
                    })

        # Quadrant drift check (Q1 vs Q4 next-day average)
        q1_rets, q4_rets = [], []
        for sym, meta in prev_watch.items():
            p0 = float(meta.get("price") or 0.0)
            cur = local_prices.get(sym) or get_quote(sym)
            if p0 <= 0 or not cur or cur.get("price", 0) <= 0:
                continue
            r = (cur["price"] - p0) / p0 * 100.0
            if meta.get("quadrant") == "Q1":
                q1_rets.append(r)
            elif meta.get("quadrant") == "Q4":
                q4_rets.append(r)
        if len(q1_rets) >= 2 and len(q4_rets) >= 2:
            avg_q1 = sum(q1_rets) / len(q1_rets)
            avg_q4 = sum(q4_rets) / len(q4_rets)
            if avg_q4 - avg_q1 >= 3.0:
                findings.append({
                    "severity": "YELLOW",
                    "ruleCode": "DIV2_QUADRANT_DRIFT",
                    "symbol": "Q1_vs_Q4",
                    "detail": f"前日 Q1 強勢股平均隔日 {avg_q1:+.2f}% 明顯落後 Q4 弱勢股 {avg_q4:+.2f}%（風格高低切換訊號）。",
                })

    # 5. Honest Capital-Idle Check (DIV2_CAPITAL_IDLE):
    # If last 3 trading days all had cashRatioPct >= 95% AND pendingOrders == 0
    # AND candidate_queue.json shows any market passing macro bull gate (or approved candidates > 0),
    # force YELLOW warning (prohibits GREEN).
    pending_cnt = len(pf.get("pendingOrders") or [])
    eq_curve = pf.get("equityCurve") or []
    recent_3 = eq_curve[-3:] if len(eq_curve) >= 3 else []
    recent_3_idle = False
    if len(recent_3) == 3:
        ratios = []
        for c in recent_3:
            c_nav = float(c.get("navTwd") or 0.0)
            c_cash = float(c.get("cashTwd") or 0.0)
            ratios.append((c_cash / c_nav * 100.0) if c_nav > 0 else 0.0)
        recent_3_idle = all(r >= 95.0 for r in ratios)

    cur_cash_ratio = float((pf.get("summary") or {}).get("cashRatioPct") or 0.0)
    if recent_3_idle and cur_cash_ratio >= 95.0 and pending_cnt == 0:
        cand_q = load_json_safe(CANDIDATE_QUEUE_PATH)
        mg = cand_q.get("macroGates") or {}
        tw_pass = bool((mg.get("tw") or {}).get("passed"))
        us_pass = bool((mg.get("us") or {}).get("passed"))
        approved_cands = cand_q.get("approvedCandidates") or []
        if tw_pass or us_pass or len(approved_cands) > 0:
            open_mkts = []
            if tw_pass:
                open_mkts.append("台股")
            if us_pass:
                open_mkts.append("美股")
            mkt_str = "/".join(open_mkts) if open_mkts else "候選池"
            cand_syms = ", ".join(str(c.get("symbol")) for c in approved_cands[:5])
            cand_note = f"（合格候選 {len(approved_cands)} 檔：{cand_syms}）" if approved_cands else ""
            findings.append({
                "severity": "YELLOW",
                "ruleCode": "DIV2_CAPITAL_IDLE",
                "symbol": "PORTFOLIO_CASH",
                "detail": (
                    f"近 3 個交易日持續現金 >= 95%（目前 {cur_cash_ratio:.1f}%）且待命掛單為 0，"
                    f"但 {mkt_str} 已通過總經多頭閘門{cand_note}；強制黃燈告警，禁止評為 GREEN。"
                ),
            })

    # 6. Concentration & Correlation Breach Check (DIV2_CONCENTRATION_BREACH):
    # Single market cost > 50% NAV OR single corrGroup cost > 35% NAV -> YELLOW
    nav_twd = float((pf.get("summary") or {}).get("navTwd") or pf.get("initialCapitalTwd") or 1000000.0)
    if nav_twd > 0 and pf.get("positions"):
        mkt_costs: dict[str, int] = {"TW": 0, "US": 0}
        grp_costs: dict[str, int] = {}
        for pos in pf.get("positions", []):
            cost = int(pos.get("costBasisTwd") or 0)
            m_raw = str(pos.get("market") or "").upper()
            m_key = "TW" if m_raw.startswith("TW") else ("US" if m_raw.startswith("US") else m_raw or "OTHER")
            mkt_costs[m_key] = mkt_costs.get(m_key, 0) + cost
            grp = infer_corr_group(pos)
            grp_costs[grp] = grp_costs.get(grp, 0) + cost

        for m_key, m_cost in mkt_costs.items():
            m_pct = (m_cost / nav_twd) * 100.0
            if m_pct > 50.0:
                findings.append({
                    "severity": "YELLOW",
                    "ruleCode": "DIV2_CONCENTRATION_BREACH",
                    "symbol": f"MARKET_{m_key}",
                    "detail": f"單一市場 {m_key} 持倉總成本 NT${m_cost:,}（佔 NAV {m_pct:.1f}%）超過 50% 警戒線。",
                })

        for grp, g_cost in grp_costs.items():
            g_pct = (g_cost / nav_twd) * 100.0
            if g_pct > 35.0:
                findings.append({
                    "severity": "YELLOW",
                    "ruleCode": "DIV2_CONCENTRATION_BREACH",
                    "symbol": f"GROUP_{grp}",
                    "detail": f"單一相關性群組 {grp} 持倉總成本 NT${g_cost:,}（佔 NAV {g_pct:.1f}%）超過 35% 警戒線。",
                })

    severities = [f["severity"] for f in findings]
    if "RED" in severities:
        grade = "RED"
    elif "YELLOW" in severities:
        grade = "YELLOW"
    else:
        grade = "GREEN"

    entry = {
        "date": today_str,
        "timestamp": now_tw.strftime("%Y-%m-%d %H:%M:%S TWT"),
        "grade": grade,
        "baselineInitialized": baseline_initialized,
        "navTwd": int((pf.get("summary") or {}).get("navTwd") or 1000000),
        "alphaVs0050Pct": float((pf.get("summary") or {}).get("alphaVs0050Pct") or 0.0),
        "findingCount": len(findings),
        "goodCallCount": len(good_calls),
        "findings": findings,
        "goodCalls": good_calls,
    }
    return entry, findings, good_calls, baseline_initialized


def update_proposals_and_rolling(cal_log: dict, entry: dict, now_tw: datetime) -> list[dict]:
    """Updates rolling 14d metrics and opens/updates pending_boss_review proposals. Returns newly escalated proposals."""
    today_str = entry["date"]
    entries = [e for e in cal_log.get("entries", []) if e.get("date") != today_str]
    entries.insert(0, entry)
    cal_log["entries"] = entries[:30]

    cutoff = now_tw - timedelta(days=14)
    recent_14d = [e for e in cal_log["entries"] if (parse_date_safe(e.get("date")) or now_tw) >= cutoff]
    rule_counts: dict[str, int] = {}
    rule_latest_evidence: dict[str, list[str]] = {}
    rule_has_red: dict[str, bool] = {}

    for e in recent_14d:
        seen_today: set[str] = set()
        for f in e.get("findings", []):
            rc = f.get("ruleCode", "")
            if not rc:
                continue
            if rc not in seen_today:
                rule_counts[rc] = rule_counts.get(rc, 0) + 1
                seen_today.add(rc)
            rule_latest_evidence.setdefault(rc, []).append(f"[{e.get('date')}] {f.get('detail','')}")
            if f.get("severity") == "RED":
                rule_has_red[rc] = True

    cal_log["rolling14d"] = {
        "runs": len(recent_14d),
        "greenCount": sum(1 for e in recent_14d if e.get("grade") == "GREEN"),
        "yellowCount": sum(1 for e in recent_14d if e.get("grade") == "YELLOW"),
        "redCount": sum(1 for e in recent_14d if e.get("grade") == "RED"),
        "ruleCounts": rule_counts,
    }

    proposals = cal_log.get("ruleProposals", [])
    prop_by_code = {p.get("ruleCode"): p for p in proposals if p.get("status") == "pending_boss_review"}
    resolved_at_by_code: dict[str, str] = {}
    for p in proposals:
        rc_p = p.get("ruleCode")
        res_at = str(p.get("resolvedAt") or "")
        if rc_p and p.get("status") in ("approved", "rejected", "resolved") and res_at:
            if res_at > resolved_at_by_code.get(rc_p, ""):
                resolved_at_by_code[rc_p] = res_at

    post_res_counts: dict[str, int] = {}
    post_res_evidence: dict[str, list[str]] = {}
    post_res_red: dict[str, bool] = {}
    for e in recent_14d:
        e_date = str(e.get("date") or "")
        seen_post: set[str] = set()
        for f in e.get("findings", []):
            rc = f.get("ruleCode", "")
            if not rc:
                continue
            cutoff_date = resolved_at_by_code.get(rc, "")
            if cutoff_date and e_date <= cutoff_date:
                continue
            if rc not in seen_post:
                post_res_counts[rc] = post_res_counts.get(rc, 0) + 1
                seen_post.add(rc)
            post_res_evidence.setdefault(rc, []).append(f"[{e_date}] {f.get('detail','')}")
            if f.get("severity") == "RED":
                post_res_red[rc] = True

    escalated: list[dict] = []

    for rc, cnt in post_res_counts.items():
        if cnt >= 2 or post_res_red.get(rc):
            meta = RULE_META.get(rc, {})
            evs = post_res_evidence.get(rc, [])[:5]
            if rc in prop_by_code:
                p = prop_by_code[rc]
                prev_cnt = int(p.get("occurrences14d") or 0)
                p["occurrences14d"] = cnt
                p["evidence"] = evs
                p["lastSeenAt"] = today_str
                if cnt > prev_cnt or any(f.get("ruleCode") == rc for f in entry.get("findings", [])):
                    escalated.append(p)
            else:
                new_p = {
                    "id": f"PROP-DIV2-{rc}-{today_str.replace('-', '')}",
                    "ruleCode": rc,
                    "ruleName": meta.get("name", rc),
                    "targetFile": meta.get("targetFile", ""),
                    "status": "pending_boss_review",
                    "occurrences14d": cnt,
                    "evidence": evs,
                    "suggestedObservation": meta.get("suggestedObservation", "請大 Boss 審視近期紀錄後決定是否微調門檻。"),
                    "createdAt": today_str,
                    "lastSeenAt": today_str,
                }
                proposals.insert(0, new_p)
                escalated.append(new_p)

    cal_log["ruleProposals"] = proposals[:20]
    cal_log["updatedAt"] = entry["timestamp"]
    cal_log["latestDate"] = today_str
    cal_log["latestGrade"] = entry["grade"]
    return escalated


def write_markdown_report(today_str: str, entry: dict, escalated: list[dict], cal_log: dict) -> Path:
    REPORTS_DIR.mkdir(parents=True, exist_ok=True)
    out_path = REPORTS_DIR / f"postmortem-{today_str}.md"
    grade_zh = {"GREEN": "🟢 策略在線正常", "YELLOW": "🟡 輕微誤差記帳觀察", "RED": "🔴 顯著偏離警報"}.get(entry["grade"], entry["grade"])
    lines = [
        f"# 🧭 第二事業部（台美股）策略復盤校準日報（{today_str}）",
        f"- **校準時間**：`{entry['timestamp']}`（$0 零成本・0 AI 額度量化驗算）",
        f"- **綜合評等**：**{grade_zh}** ｜ 基準 `baselineInitialized={entry['baselineInitialized']}`",
        f"- **模擬倉快照**：`NAV NT${entry['navTwd']:,}` ｜ `Alpha vs 0050: {entry['alphaVs0050Pct']:+.2f}%`",
        f"- **近 14 日滾動統計**：累計 `{cal_log['rolling14d']['runs']}` 次校準（🟢 {cal_log['rolling14d']['greenCount']} / 🟡 {cal_log['rolling14d']['yellowCount']} / 🔴 {cal_log['rolling14d']['redCount']}）",
        "",
        "## 一、規則誤差與風險觀察（先記帳，未擅自改規則）",
    ]
    if entry["findings"]:
        for f in entry["findings"]:
            ico = "🔴" if f["severity"] == "RED" else "🟡"
            lines.append(f"- {ico} `[{f['ruleCode']}]` {f['detail']}")
    else:
        lines.append("- 🟢 今日無顯著策略誤差或偏離紀錄。")

    lines.extend(["", "## 二、事後驗證表現良好處置（Good Calls）"])
    if entry["goodCalls"]:
        for g in entry["goodCalls"]:
            lines.append(f"- {g['detail']}")
    else:
        lines.append("- （今日無近端已實現單／訊號對照樣本，或持續累積明日 T+1 基準中）")

    lines.extend(["", "## 三、待大 Boss 審閱之規則調整提案（Pending Proposals）"])
    pending_props = [p for p in cal_log.get("ruleProposals", []) if p.get("status") == "pending_boss_review"]
    if pending_props:
        for p in pending_props:
            lines.append(f"- 📋 **{p['id']}**（`{p['ruleCode']}` · 近 14 日出現 `{p['occurrences14d']}` 次）")
            lines.append(f"  - 涉及檔案：`{p['targetFile']}`")
            lines.append(f"  - 建議觀察方向：{p['suggestedObservation']}")
    else:
        lines.append("- 目前無達升級門檻之規則提案，原有策略與風控門檻維持不變。")

    out_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return out_path


def format_discord_embed(mode: str, entry: dict, escalated: list[dict], cal_log: dict) -> tuple[str, str, int]:
    grade = entry["grade"]
    color_map = {"GREEN": 0x10B981, "YELLOW": 0xF59E0B, "RED": 0xEF4444}
    roll = cal_log["rolling14d"]

    if mode == "weekly":
        title = f"🧭【週復盤成績單｜二部台美股 7 日策略校準】{entry['date']}"
        color = 0x14B8A6
        cutoff = datetime.strptime(entry["date"], "%Y-%m-%d").replace(tzinfo=TZ_TW) - timedelta(days=7)
        week_entries = [
            e for e in cal_log.get("entries", [])
            if (parse_date_safe(e.get("date")) or cutoff) >= cutoff
        ]
        lines = [
            f"📅 **近 7 日共校準 `{len(week_entries)}` 次** ｜ 🟢 正常 `{sum(1 for e in week_entries if e['grade']=='GREEN')}` ・ 🟡 記帳 `{sum(1 for e in week_entries if e['grade']=='YELLOW')}` ・ 🔴 警報 `{sum(1 for e in week_entries if e['grade']=='RED')}`",
            f"💰 **最新基金水準**：`NT${entry['navTwd']:,}`（`Alpha vs 0050: {entry['alphaVs0050Pct']:+.2f}%`）",
            "",
            "**📌 今日事後驗證摘要：**",
        ]
    else:
        grade_tag = {"GREEN": "🟢 策略在線確認（建檔完成）", "YELLOW": "🟡 誤差記帳提醒", "RED": "🔴 顯著規則誤差警報"}[grade]
        title = f"🧭【二部每日復盤校準】{entry['date']} · {grade_tag}"
        color = color_map.get(grade, 0x14B8A6)
        lines = [
            f"💰 **二部基準**：`NT${entry['navTwd']:,}`（`Alpha vs 0050: {entry['alphaVs0050Pct']:+.2f}%`）｜ 14日統計 🟢{roll['greenCount']} 🟡{roll['yellowCount']} 🔴{roll['redCount']}",
        ]
        if entry.get("baselineInitialized"):
            lines.append("🆕 **初任建檔**：今日已建立昨日／現有部位基準線並完成近 10 日已實現單回測。")
        lines.append("")

    if entry["findings"]:
        lines.append("**⚠️ 抓到的潛在誤差／偏離：**")
        for f in entry["findings"][:6]:
            ico = "🔴" if f["severity"] == "RED" else "🟡"
            lines.append(f"• {ico} `{f['ruleCode']}`：{f['detail']}")
    else:
        lines.append("**🟢 誤差掃描**：昨日處置、停損與條件單皆在線上，未發現明顯策略失真。")

    if entry["goodCalls"]:
        lines.append("")
        lines.append("**🏆 事後驗證妥當紀錄：**")
        for g in entry["goodCalls"][:4]:
            lines.append(f"• {g['detail']}")

    pending_props = [p for p in cal_log.get("ruleProposals", []) if p.get("status") == "pending_boss_review"]
    if escalated or (mode == "weekly" and pending_props):
        lines.append("")
        lines.append("**📋 建議大 Boss 觀察之規則提案（未自動修改）：**")
        show_props = escalated if escalated else pending_props[:3]
        for p in show_props[:3]:
            lines.append(f"• **`{p['ruleCode']}`**（14日 `{p['occurrences14d']}` 次｜`{p['targetFile']}`）\n  ↳ {p['suggestedObservation']}")

    lines.append("")
    lines.append("🔒 *只記帳與提案，絕不擅自修改交易門檻；如需調整規則請大 Boss 審閱後指示。*")
    lines.append("🔗 [查看二部戰情網 ↗](https://howardkung.github.io/alpha-stock-warroom/)")
    return title, "\n".join(lines), color


def main() -> int:
    parser = argparse.ArgumentParser(description="Division 2 Daily Strategy Calibrator")
    parser.add_argument("--mode", choices=["daily", "weekly"], default="daily")
    parser.add_argument("--force-notify", action="store_true")
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()

    now_tw = datetime.now(TZ_TW)
    today_str = now_tw.strftime("%Y-%m-%d")

    pf = load_json_safe(PORTFOLIO_PATH)
    bw = load_json_safe(BOSS_WATCH_PATH)
    pulse = load_json_safe(PULSE_PATH)
    cal_log = load_json_safe(CAL_LOG_PATH) or init_cal_log()

    entry, findings, good_calls, baseline_init = evaluate_calibration(now_tw, pf, bw, pulse, cal_log)
    escalated = update_proposals_and_rolling(cal_log, entry, now_tw)

    snap = make_snapshot(pf, bw, pulse, today_str)
    snaps = [s for s in cal_log.get("snapshots", []) if s.get("date") != today_str]
    snaps.append(snap)
    cal_log["snapshots"] = snaps[-14:]

    title, md_body, color = format_discord_embed(args.mode, entry, escalated, cal_log)
    should_notify = (
        args.force_notify
        or args.mode == "weekly"
        or entry["grade"] == "RED"
        or bool(escalated)
        or (entry["grade"] == "YELLOW" and len(findings) >= 2)
    )

    if args.dry_run:
        print(f"[CALIBRATOR-DIV2-DRY-RUN] date={today_str} mode={args.mode} grade={entry['grade']} "
              f"findings={len(findings)} good={len(good_calls)} escalated={len(escalated)} notify={should_notify}")
        print(f"TITLE: {title}")
        print(md_body)
        return 0

    CAL_LOG_PATH.write_text(json.dumps(cal_log, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    md_path = write_markdown_report(today_str, entry, escalated, cal_log)
    print(f"[CALIBRATOR-DIV2] Logged {entry['grade']} (findings={len(findings)}, good={len(good_calls)}, escalated={len(escalated)}) -> {md_path.name}")

    if should_notify:
        ok = send_discord_message(
            "calibrator",
            md_body,
            is_html=False,
            persona="calibrator",
            title=title,
            color=color,
        )
        print(f"[CALIBRATOR-DIV2] Discord notify={ok}")
    else:
        print(f"[CALIBRATOR-SILENT] {entry['grade']} (findings={len(findings)}) — logged locally only, no Discord ping.")

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
