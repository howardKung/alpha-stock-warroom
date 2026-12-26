#!/usr/bin/env python3
"""
Daily Automated NAV Settlement & Rule Execution Engine for Alpha Stock Division's
NT$1,000,000 Paper-Trading Desk (`daily_settle.py`).
Runs strictly on market-close slots (`post_tw --market tw`, `post_us --market us`) ($0, 0 AI quota):
1. Fetches official prices (`regularMarketPrice` first, never overnight cached daily bar rollbacks).
2. Market-scoped SL/TP & conditional order matching (with CRO macro & anti-FOMO 20MA bias <= 15% gates).
3. Uses US ET trading date when `--market us` settles Sat 05:30 TWT (= Fri US close).
4. Updates `portfolio.json` and writes `daily-reports/YYYY-MM-DD.md`.
"""

import argparse
import json
import sys
import urllib.parse
import urllib.request
from datetime import datetime
from pathlib import Path

try:
    from risk_guard import (
        apply_trailing_stop_and_partial_tp,
        check_macro_rules,
        evaluate_buy_risk_gates,
        infer_corr_group,
    )
    from us_market_clock import TZ_ET, TZ_TW
except ImportError:
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from risk_guard import (
        apply_trailing_stop_and_partial_tp,
        check_macro_rules,
        evaluate_buy_risk_gates,
        infer_corr_group,
    )
    from us_market_clock import TZ_ET, TZ_TW

ROOT = Path(__file__).resolve().parent.parent
PORTFOLIO_PATH = ROOT / "portfolio.json"
DAILY_DIR = ROOT / "daily-reports"

TW_FEE_RATE = 0.001425
TW_STOCK_TAX_RATE = 0.003
TW_ETF_TAX_RATE = 0.001
US_FRICTION_RATE = 0.001


def fetch_price_and_mas(symbol: str) -> tuple[float | None, float | None, float | None]:
    url = f"https://query1.finance.yahoo.com/v8/finance/chart/{urllib.parse.quote(symbol)}?range=4mo&interval=1d"
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    try:
        with urllib.request.urlopen(req, timeout=10) as r:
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
            return None, None, None

        ma20 = round(sum(closes[-20:]) / min(20, len(closes)), 2) if closes else px
        ma50 = round(sum(closes[-50:]) / min(50, len(closes)), 2) if len(closes) >= 20 else None
        return px, ma20, ma50
    except Exception:
        return None, None, None


def fetch_price_and_ma20(symbol: str) -> tuple[float | None, float | None]:
    px, ma20, _ = fetch_price_and_mas(symbol)
    return px, ma20


def fetch_latest_price(symbol: str) -> float | None:
    px, _ = fetch_price_and_ma20(symbol)
    return px


def market_matches(mkt: str, scope: str) -> bool:
    if scope == "all":
        return True
    m = str(mkt or "").upper()
    if scope == "tw":
        return m.startswith("TW")
    if scope == "us":
        return m.startswith("US")
    return True


def calc_sell_proceeds_twd(pos: dict, exit_price: float, fx: float) -> tuple[int, int]:
    gross_twd = pos["shares"] * exit_price * (fx if pos["currency"] == "USD" else 1.0)
    if pos["market"] == "TW":
        fee = gross_twd * (TW_FEE_RATE + TW_STOCK_TAX_RATE)
    elif pos["market"] == "TW_ETF":
        fee = gross_twd * (TW_FEE_RATE + TW_ETF_TAX_RATE)
    else:
        fee = gross_twd * US_FRICTION_RATE
    fee_int = max(1, round(fee))
    return round(gross_twd) - fee_int, fee_int


def calc_buy_cost_twd(market: str, shares: int, price: float, fx: float) -> tuple[int, int]:
    is_usd = market in ("US", "US_ETF")
    gross_twd = shares * price * (fx if is_usd else 1.0)
    fee_rate = TW_FEE_RATE if market.startswith("TW") else US_FRICTION_RATE
    fee_int = max(1, round(gross_twd * fee_rate))
    return round(gross_twd) + fee_int, fee_int


def settle_portfolio(pf: dict, scope: str = "all", now_tw: datetime | None = None, dry_run: bool = False) -> dict:
    if now_tw is None:
        now_tw = datetime.now(TZ_TW)
    settlement_date = (
        now_tw.astimezone(TZ_ET).strftime("%Y-%m-%d")
        if scope == "us"
        else now_tw.strftime("%Y-%m-%d")
    )
    ts_str = now_tw.strftime("%Y-%m-%d %H:%M:%S (台灣時間)")

    fx = fetch_latest_price("TWD=X") or pf.get("fxUsdTwd", 32.94)
    twii_px = fetch_latest_price("^TWII") or 0.0
    vix_px = fetch_latest_price("^VIX") or 0.0
    tnx_px = fetch_latest_price("^TNX") or 0.0
    pf["fxUsdTwd"] = fx

    curve_today_label = f"{settlement_date} (收盤)"
    prior_curves = [c for c in pf.get("equityCurve", []) if str(c.get("date", "")) < curve_today_label]
    prev_nav = prior_curves[-1]["navTwd"] if prior_curves else pf["initialCapitalTwd"]
    actions: list[str] = []

    # 1. Update positions (fetch & evaluate SL/TP + stepped trailing stop / 50% partial TP ONLY for scoped market)
    remaining_positions = []
    for pos in pf["positions"]:
        in_scope = market_matches(pos.get("market", ""), scope)
        if in_scope:
            fetched_px, ma20 = fetch_price_and_ma20(pos["symbol"])
            if fetched_px is not None:
                pos["currentPrice"] = fetched_px
            px = float(pos["currentPrice"])

            if px <= pos["stopLoss"]:
                proceeds, fee = calc_sell_proceeds_twd(pos, px, fx)
                pnl = proceeds - pos["costBasisTwd"]
                pf["summary"]["cashTwd"] += proceeds
                pf["summary"]["realizedPnlTwd"] += pnl
                pf["summary"]["totalFeesPaidTwd"] += fee
                if pnl >= 0:
                    pf["summary"]["winCount"] += 1
                else:
                    pf["summary"]["lossCount"] += 1
                closed = {**pos, "exitDate": settlement_date, "exitPrice": px, "realizedPnlTwd": pnl, "exitReason": "STOP_LOSS"}
                pf["closedTrades"].insert(0, closed)
                actions.append(f"🛑【觸發停損出場】賣出 {pos['symbol']} {pos['name']} {pos['shares']}股 @ {px}（已實現損益 NT${pnl:+,}）")
                continue

            if px >= pos["targetPrice"]:
                proceeds, fee = calc_sell_proceeds_twd(pos, px, fx)
                pnl = proceeds - pos["costBasisTwd"]
                pf["summary"]["cashTwd"] += proceeds
                pf["summary"]["realizedPnlTwd"] += pnl
                pf["summary"]["totalFeesPaidTwd"] += fee
                pf["summary"]["winCount"] += 1
                closed = {**pos, "exitDate": settlement_date, "exitPrice": px, "realizedPnlTwd": pnl, "exitReason": "TARGET_HIT"}
                pf["closedTrades"].insert(0, closed)
                actions.append(f"🎯【達標停利出場】賣出 {pos['symbol']} {pos['name']} {pos['shares']}股 @ {px}（已實現獲利 NT${pnl:+,}）")
                continue

            # Stepped breakeven trailing stop (Stage 1) & 50% partial take-profit (Stage 2)
            trailing_events = apply_trailing_stop_and_partial_tp(
                pf, pos, px, ma20, fx, settlement_date, calc_sell_proceeds_twd
            )
            actions.extend(trailing_events)
        else:
            px = float(pos["currentPrice"])

        mkt_val = round(pos["shares"] * px * (fx if pos["currency"] == "USD" else 1.0))
        pos["marketValueTwd"] = mkt_val
        pos["unrealizedPnlTwd"] = mkt_val - pos["costBasisTwd"]
        pos["unrealizedPnlPct"] = round((pos["unrealizedPnlTwd"] / pos["costBasisTwd"]) * 100, 2) if pos.get("costBasisTwd") else 0.0
        if not pos.get("corrGroup"):
            pos["corrGroup"] = infer_corr_group(pos)
        pos.setdefault("trailingStage", 0)
        remaining_positions.append(pos)

    pf["positions"] = remaining_positions

    # 2. Check pending conditional orders (market-scoped + CRO macro + live R/R >= 2.0 + anti-FOMO + 3-tier risk & sizing gates)
    cash_floor = pf.get("cashReserveFloorTwd", 120000)
    still_pending = []
    for po in pf.get("pendingOrders", []):
        if not market_matches(po.get("market", ""), scope):
            still_pending.append(po)
            continue

        px, ma20, ma50 = fetch_price_and_mas(po["symbol"])
        if px is None:
            still_pending.append(po)
            continue

        pull_lvl = po.get("pullbackBuyBelow")
        brk_lvl = po.get("breakoutBuyAbove")
        pull_hit = bool(pull_lvl is not None and px <= float(pull_lvl))
        brk_hit = bool(brk_lvl is not None and px >= float(brk_lvl))

        if po.get("ruleType") == "PULLBACK_OR_BREAKOUT":
            triggered = pull_hit or brk_hit
        else:
            triggered = brk_hit

        if not triggered:
            still_pending.append(po)
            continue

        is_breakout_only = brk_hit and not pull_hit

        # CRO macro filters + optional declarative macroRules (maxFx, maxVix, minTwii)
        macro_ok, macro_reason = check_macro_rules(
            po, fx, vix_px, twii_px, px, ma50, is_breakout_only=is_breakout_only
        )
        if not macro_ok:
            po["lastRejectReason"] = macro_reason
            actions.append(f"🛡️【總經濾網拒單】{po['symbol']} {po['name']} @ {px}（{macro_reason}）")
            still_pending.append(po)
            continue

        # Pre-fill strict risk gates: anti-FOMO 20MA bias <= 15%, live_rr >= 2.0, 1.0% NAV sizing, 3-tier concentration/correlation
        gate = evaluate_buy_risk_gates(
            pf,
            po,
            fill_px=px,
            fx=fx,
            cash_floor=cash_floor,
            calc_buy_cost_fn=calc_buy_cost_twd,
            ma20=ma20,
            is_breakout_only=is_breakout_only,
        )
        if not gate["ok"]:
            po["lastRejectReason"] = gate["reason"]
            actions.append(f"🚫【風控閘門拒單】{po['symbol']} {po['name']} @ {px}（{gate['reason']}）")
            still_pending.append(po)
            continue

        shares = gate["shares"]
        cost_twd = gate["costTwd"]
        fee = gate["fee"]
        live_rr = gate["liveRr"]
        corr_group = gate["corrGroup"]
        pf["summary"]["cashTwd"] -= cost_twd
        pf["summary"]["totalFeesPaidTwd"] += fee
        mkt_val = cost_twd - fee
        stop_px = float(po["stopLoss"])
        new_pos = {
            "id": f"POS-{settlement_date}-{po['symbol']}",
            "symbol": po["symbol"],
            "name": po["name"],
            "market": po["market"],
            "corrGroup": corr_group,
            "category": "條件單右側觸發",
            "entryDate": settlement_date,
            "shares": shares,
            "entryPrice": px,
            "currentPrice": px,
            "currency": "USD" if po["market"].startswith("US") else "TWD",
            "fxRateAtEntry": fx if po["market"].startswith("US") else 1.0,
            "costBasisTwd": cost_twd,
            "marketValueTwd": mkt_val,
            "unrealizedPnlTwd": -fee,
            "unrealizedPnlPct": round((-fee / cost_twd) * 100, 2),
            "targetPrice": po["targetPrice"],
            "expectedReturnPct": round(((po["targetPrice"] / px) - 1) * 100, 2),
            "stopLoss": stop_px,
            "initialRiskPerShare": round(px - stop_px, 4),
            "trailingStage": 0,
            "riskRewardRatio": live_rr,
            "thesis": po["note"],
            "status": "OPEN",
        }
        pf["positions"].append(new_pos)
        resize_note = f"｜風險定額縮倉 {gate['origShares']}→{shares}股" if gate.get("resized") else ""
        actions.append(
            f"⚡【條件單觸發買進】{po['symbol']} {po['name']} {shares}股 @ {px}（投入 NT${cost_twd:,}｜R/R {live_rr:.2f}x{resize_note}）"
        )
    pf["pendingOrders"] = still_pending

    # 3. Recompute Fund NAV Summary & Benchmarks (0050.TW / ^GSPC)
    total_mkt_val = sum(p["marketValueTwd"] for p in pf["positions"])
    total_unrealized = sum(p["unrealizedPnlTwd"] for p in pf["positions"])
    nav = pf["summary"]["cashTwd"] + total_mkt_val
    init_cap = pf["initialCapitalTwd"]
    total_ret_twd = nav - init_cap
    total_ret_pct = round((total_ret_twd / init_cap) * 100, 2)
    daily_chg_twd = nav - prev_nav
    daily_chg_pct = round((daily_chg_twd / prev_nav) * 100, 2) if prev_nav else 0.0

    bm = pf.setdefault("benchmarks", {
        "tw0050BasePrice": 92.85,
        "tw0050InitNetTwd": 998575,
        "sp500BasePrice": 7182.78,
    })
    base_0050 = float(bm.get("tw0050BasePrice", 92.85))
    init_net_0050 = float(bm.get("tw0050InitNetTwd", 998575))
    base_sp500 = float(bm.get("sp500BasePrice", 7182.78))

    if scope in ("all", "tw"):
        px_0050 = fetch_latest_price("0050.TW")
        if px_0050 is None:
            px_0050 = next((float(p["currentPrice"]) for p in pf["positions"] if p["symbol"] == "0050.TW"), base_0050)
        tw0050_nav_twd = round(init_net_0050 * (px_0050 / base_0050))
        tw0050_ret_pct = round(((tw0050_nav_twd - init_cap) / init_cap) * 100, 2)
    else:
        pos_0050 = next((float(p["currentPrice"]) for p in pf["positions"] if p["symbol"] == "0050.TW"), None)
        if pos_0050:
            tw0050_nav_twd = round(init_net_0050 * (pos_0050 / base_0050))
            tw0050_ret_pct = round(((tw0050_nav_twd - init_cap) / init_cap) * 100, 2)
        else:
            tw0050_nav_twd = int(pf["summary"].get("tw0050NavTwd", init_cap))
            tw0050_ret_pct = float(pf["summary"].get("tw0050ReturnPct", 0.0))

    if scope in ("all", "us"):
        px_sp500 = fetch_latest_price("^GSPC")
        if px_sp500 is None:
            prev_sp_ret = float(pf["summary"].get("sp500ReturnPct", 0.0))
            px_sp500 = base_sp500 * (1.0 + prev_sp_ret / 100.0)
        sp500_ret_pct = round(((px_sp500 / base_sp500) - 1) * 100, 2)
    else:
        sp500_ret_pct = float(pf["summary"].get("sp500ReturnPct", 0.0))

    alpha_vs_0050_pct = round(total_ret_pct - tw0050_ret_pct, 2)
    alpha_vs_sp500_pct = round(total_ret_pct - sp500_ret_pct, 2)
    composite_5050_ret_pct = round(0.5 * tw0050_ret_pct + 0.5 * sp500_ret_pct, 2)
    alpha_vs_composite_pct = round(total_ret_pct - composite_5050_ret_pct, 2)

    pf["lastUpdated"] = ts_str
    pf["summary"]["navTwd"] = nav
    pf["summary"]["marketValueTwd"] = total_mkt_val
    pf["summary"]["unrealizedPnlTwd"] = total_unrealized
    pf["summary"]["totalReturnTwd"] = total_ret_twd
    pf["summary"]["totalReturnPct"] = total_ret_pct
    pf["summary"]["tw0050NavTwd"] = tw0050_nav_twd
    pf["summary"]["tw0050ReturnPct"] = tw0050_ret_pct
    pf["summary"]["sp500ReturnPct"] = sp500_ret_pct
    pf["summary"]["alphaVs0050Pct"] = alpha_vs_0050_pct
    pf["summary"]["alphaVsSp500Pct"] = alpha_vs_sp500_pct
    pf["summary"]["composite5050ReturnPct"] = composite_5050_ret_pct
    pf["summary"]["alphaVsComposite5050Pct"] = alpha_vs_composite_pct
    pf["summary"]["investedRatioPct"] = round((total_mkt_val / nav) * 100, 1) if nav else 0.0
    pf["summary"]["cashRatioPct"] = round((pf["summary"]["cashTwd"] / nav) * 100, 1) if nav else 0.0
    if tnx_px > 0 and vix_px > 0:
        pf["summary"]["marketRegime"] = f"10Y美債 {tnx_px:.2f}% × VIX {vix_px:.1f} · 右側分批風控運作中"

    existing_rep = next((r for r in pf.get("dailyReports", []) if r.get("date") == settlement_date), None)
    prior_day_actions = (
        [a for a in existing_rep.get("actions", []) if "無觸發" not in str(a)]
        if existing_rep
        else []
    )
    combined_actions = list(actions) + [a for a in prior_day_actions if a not in actions]
    if not combined_actions:
        combined_actions = [f"今日無觸發停損/停利或新條件單，現有 {len(pf['positions'])} 檔核心與對沖部位續抱追蹤中。"]

    # Update or append trading day's equityCurve & dailyReport
    existing_curve = next((c for c in pf["equityCurve"] if c["date"] == curve_today_label), None)
    curve_payload = {
        "navTwd": nav,
        "cashTwd": pf["summary"]["cashTwd"],
        "returnPct": total_ret_pct,
        "tw0050NavTwd": tw0050_nav_twd,
        "tw0050ReturnPct": tw0050_ret_pct,
        "sp500ReturnPct": sp500_ret_pct,
        "alphaVsSp500Pct": alpha_vs_sp500_pct,
        "composite5050ReturnPct": composite_5050_ret_pct,
    }
    if existing_curve:
        existing_curve.update(curve_payload)
        existing_curve["note"] = combined_actions[0]
    else:
        pf["equityCurve"].append({
            "date": curve_today_label,
            **curve_payload,
            "note": combined_actions[0],
        })
        pf["equityCurve"].sort(key=lambda c: str(c.get("date", "")))

    report_entry = {
        "date": settlement_date,
        "navTwd": nav,
        "dailyChangeTwd": daily_chg_twd,
        "dailyChangePct": daily_chg_pct,
        "totalReturnPct": total_ret_pct,
        "tw0050ReturnPct": tw0050_ret_pct,
        "sp500ReturnPct": sp500_ret_pct,
        "alphaVs0050Pct": alpha_vs_0050_pct,
        "alphaVsSp500Pct": alpha_vs_sp500_pct,
        "composite5050ReturnPct": composite_5050_ret_pct,
        "alphaVsComposite5050Pct": alpha_vs_composite_pct,
        "cashTwd": pf["summary"]["cashTwd"],
        "actions": combined_actions,
        "commentary": (
            f"自動收盤結算完成（market={scope}, USD/TWD={fx}）：總淨值 NT${nav:,}（累計報酬 {total_ret_pct:+.2f}%），"
            f"對決無腦買 0050（{tw0050_ret_pct:+.2f}%）超額報酬 Alpha {alpha_vs_0050_pct:+.2f}%；"
            f"S&P 500 同期 {sp500_ret_pct:+.2f}%（Alpha vs SPX {alpha_vs_sp500_pct:+.2f}%）；"
            f"50/50 複合基準 {composite_5050_ret_pct:+.2f}%（Alpha {alpha_vs_composite_pct:+.2f}%）；"
            f"持倉市值 NT${total_mkt_val:,}，現金儲備 NT${pf['summary']['cashTwd']:,}。"
        ),
    }
    if existing_rep and settlement_date != pf["inceptionDate"]:
        idx = pf["dailyReports"].index(existing_rep)
        pf["dailyReports"][idx] = report_entry
    elif not existing_rep:
        pf["dailyReports"].insert(0, report_entry)
        pf["dailyReports"].sort(key=lambda r: str(r.get("date", "")), reverse=True)

    md_lines = [
        f"# 百萬實盤模擬基金 · 每日投資結算報告（{settlement_date}）",
        f"- **結算時間**：`{ts_str}`（Asia/Taipei · 市場範圍 `{scope}`）",
        f"- **初始本金**：`NT$1,000,000` ｜ **今日總淨值（NAV）**：**`NT${nav:,}`**（累計 `{total_ret_pct:+.2f}%` / `NT${total_ret_twd:+,}`）",
        f"- **大盤基準對決**：`0050.TW` 無腦買進 `{tw0050_ret_pct:+.2f}%`（淨值 `NT${tw0050_nav_twd:,}`）➔ **Alpha vs 0050 `{alpha_vs_0050_pct:+.2f}%`** ｜ `S&P 500` `{sp500_ret_pct:+.2f}%`（**Alpha vs SPX `{alpha_vs_sp500_pct:+.2f}%`**） ｜ **50/50 複合基準 `{composite_5050_ret_pct:+.2f}%`**（Alpha `{alpha_vs_composite_pct:+.2f}%`）",
        f"- **持倉總市值**：`NT${total_mkt_val:,}`（`{pf['summary']['investedRatioPct']}%`） ｜ **機動現金**：`NT${pf['summary']['cashTwd']:,}`（`{pf['summary']['cashRatioPct']}%`）",
        f"- **匯率基準**：`USD/TWD = {fx}`",
        "",
        "## 一、今日交易與風控執行紀錄",
        *[f"- {a}" for a in combined_actions],
        "",
        "## 二、當前持倉明細（預期結果 vs 實際結果對照）",
        "| 代號 | 名稱 | 股數 | 進場價 | 最新價 | 預期目標價 | 強制停損價 | 市值 (TWD) | 未實現損益 |",
        "| :--- | :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |",
        *[
            f"| `{p['symbol']}` | {p['name']} | {p['shares']} | {p['entryPrice']} | **{p['currentPrice']}** | {p['targetPrice']} (+{p.get('expectedReturnPct', round((float(p['targetPrice']) - float(p['entryPrice'])) / float(p['entryPrice']) * 100, 1) if float(p.get('entryPrice') or 0) else 0)}%) | {p['stopLoss']} | NT${p['marketValueTwd']:,} | NT${p['unrealizedPnlTwd']:+,} ({p['unrealizedPnlPct']:+.2f}%) |"
            for p in pf["positions"]
        ],
    ]

    if not dry_run:
        DAILY_DIR.mkdir(parents=True, exist_ok=True)
        PORTFOLIO_PATH.write_text(json.dumps(pf, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        (DAILY_DIR / f"{settlement_date}.md").write_text("\n".join(md_lines) + "\n", encoding="utf-8")

    return {
        "settlementDate": settlement_date,
        "scope": scope,
        "navTwd": nav,
        "totalReturnPct": total_ret_pct,
        "tw0050ReturnPct": tw0050_ret_pct,
        "alphaVs0050Pct": alpha_vs_0050_pct,
        "sp500ReturnPct": sp500_ret_pct,
        "alphaVsSp500Pct": alpha_vs_sp500_pct,
        "composite5050ReturnPct": composite_5050_ret_pct,
        "alphaVsComposite5050Pct": alpha_vs_composite_pct,
        "actions": combined_actions,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="Market-scoped Paper Fund Closing Settlement Engine")
    parser.add_argument("--market", choices=["all", "tw", "us"], default="all")
    parser.add_argument("--dry-run", action="store_true", help="Compute settlement without modifying files")
    args = parser.parse_args()

    pf = json.loads(PORTFOLIO_PATH.read_text(encoding="utf-8"))
    now_tw = datetime.now(TZ_TW)
    res = settle_portfolio(pf, scope=args.market, now_tw=now_tw, dry_run=args.dry_run)
    prefix = "[SETTLE-DRY-RUN]" if args.dry_run else "[SETTLED]"
    print(
        f"{prefix} {res['settlementDate']} ({res['scope']}) | NAV=NT${res['navTwd']:,} ({res['totalReturnPct']:+.2f}%) | "
        f"0050={res['tw0050ReturnPct']:+.2f}% | Alpha0050={res['alphaVs0050Pct']:+.2f}% | "
        f"SPX={res['sp500ReturnPct']:+.2f}% (AlphaSPX={res['alphaVsSp500Pct']:+.2f}%) | "
        f"Comp5050={res['composite5050ReturnPct']:+.2f}%"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
