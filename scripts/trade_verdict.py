#!/usr/bin/env python3
"""
Shared Single-Source-of-Truth Action Verdict Helpers (`trade_verdict.py`) for Division 2.
Translates technical levels (defenseStop, resistanceOrTrim, ma20, breakoutBuyAbove,
pullbackBuyBelow, CRO filters, and extended-hours session rules) into unmistakable
BUY / SELL / WAIT instructions across Pre-Market, Intraday 20m, Post-Market, and US Extended alerts.
"""

from __future__ import annotations

import html


def classify_boss_holding_action(
    px: float,
    defense: float,
    resist: float,
    ma20: float = 0.0,
    quadrant: str = "",
    is_preclose: bool = False,
    is_extended: bool = False,
    market: str = "TW",
    ext_chg: float | None = None,
) -> dict:
    """Classify an existing Boss TW/US holding into an explicit BUY / SELL / HOLD verdict."""
    px_f = float(px or 0.0)
    def_f = float(defense or 0.0)
    res_f = float(resist or 0.0)
    ma20_f = float(ma20 or 0.0)
    close_label = "15:40 ET 尾盤" if str(market).upper().startswith("US") else "13:10 尾盤"

    if def_f > 0 and px_f > 0 and px_f <= def_f:
        if is_extended:
            if ext_chg is not None and float(ext_chg) <= -8.0:
                return {
                    "status": "EXT_STOP_WARN",
                    "shortTag": "⚠️急殺破防(評估限價減碼)",
                    "actionText": "延長盤急殺破防，元大可評估限價分批降曝險或待正規盤站不回賣出",
                    "shouldActNow": False,
                    "side": "HOLD",
                }
            return {
                "status": "EXT_STOP_WARN",
                "shortTag": "⏳先不殺低(待正盤)",
                "actionText": "延長盤破防量薄，先不殺低，待正規盤站不回再賣出",
                "shouldActNow": False,
                "side": "HOLD",
            }
        act_text = (
            "已跌破防守線，建議紀律賣出／汰弱"
            if is_preclose
            else f"已破防守，{close_label}站不回建議賣出"
        )
        return {
            "status": "SELL_STOP",
            "shortTag": "🔴建議賣出(破防)",
            "actionText": act_text,
            "shouldActNow": True,
            "side": "SELL",
        }

    if res_f > 0 and px_f > 0 and px_f >= round(res_f * 0.985, 2):
        if is_extended:
            return {
                "status": "SELL_TRIM",
                "shortTag": "🟠建議限價分批賣",
                "actionText": "延長盤達減碼壓力區，元大可先掛限價分批賣出鎖利",
                "shouldActNow": True,
                "side": "SELL",
            }
        return {
            "status": "SELL_TRIM",
            "shortTag": "🟠建議分批賣出",
            "actionText": "已達目標／減碼壓力區，建議逢高分批賣出鎖利",
            "shouldActNow": True,
            "side": "SELL",
        }

    if not is_extended and quadrant == "Q1" and ma20_f > 0 and ma20_f <= px_f <= round(ma20_f * 1.018, 2):
        return {
            "status": "BUY_PULLBACK",
            "shortTag": "🟢建議低接買進",
            "actionText": "Q1強勢股回測月線有守，已達右側低接買點",
            "shouldActNow": True,
            "side": "BUY",
        }

    if def_f > 0 and px_f > 0 and ((px_f - def_f) / px_f * 100.0) <= 3.0:
        return {
            "status": "WATCH_NEAR_STOP",
            "shortTag": "⚠️暫不賣(近死線)",
            "actionText": "逼近防守底線，暫不賣亦嚴禁攤平",
            "shouldActNow": False,
            "side": "HOLD",
        }

    return {
        "status": "HOLD",
        "shortTag": "⚪暫不買賣・續抱",
        "actionText": "未達買賣門檻，原倉續抱觀望",
        "shouldActNow": False,
        "side": "HOLD",
    }


def classify_pending_buy_action(
    px: float,
    breakout: float | None = None,
    pullback: float | None = None,
    macro_blocked: bool = False,
    is_preclose: bool = False,
    is_regular_open: bool = False,
) -> dict:
    """Classify a pending/watchlist buy candidate into an explicit BUY / WAIT verdict."""
    px_f = float(px or 0.0)
    brk_f = float(breakout or 0.0)
    pull_f = float(pullback or 0.0)

    if brk_f > 0 and px_f >= brk_f:
        if macro_blocked:
            return {
                "status": "BUY_BLOCKED",
                "shortTag": "🟡已觸價・濾網擋單暫不買",
                "actionText": "雖已越過突破價，但遭總經／大盤濾網擋單，暫不買進",
                "shouldActNow": False,
                "side": "HOLD",
            }
        if is_preclose:
            return {
                "status": "BUY_NOW",
                "shortTag": "🟢已達買點・建議買進",
                "actionText": "尾盤確認站穩突破價且濾網通過，建議買進",
                "shouldActNow": True,
                "side": "BUY",
            }
        if is_regular_open:
            return {
                "status": "BUY_WAIT_CONFIRM",
                "shortTag": "🟡已觸價・等尾盤確認再買",
                "actionText": "盤中越過突破價，依防假突破紀律等尾盤站穩再買進",
                "shouldActNow": False,
                "side": "HOLD",
            }
        return {
            "status": "BUY_READY",
            "shortTag": "🟢已達突破價・開盤確認買進",
            "actionText": "現價已站上突破門檻，開盤量價確認後可進場買進",
            "shouldActNow": True,
            "side": "BUY",
        }

    if pull_f > 0 and 0 < px_f <= pull_f:
        if macro_blocked:
            return {
                "status": "BUY_BLOCKED",
                "shortTag": "🟡達低接價・濾網擋單暫不買",
                "actionText": "雖落入低接區，但總經濾網未過，暫不承接",
                "shouldActNow": False,
                "side": "HOLD",
            }
        return {
            "status": "BUY_NOW",
            "shortTag": "🟢已達低接區・可分批買進",
            "actionText": "已回測至右側低接區，留意止跌訊號分批買進",
            "shouldActNow": True,
            "side": "BUY",
        }

    gap_pct = round(((brk_f - px_f) / px_f) * 100.0, 2) if (brk_f > 0 and px_f > 0) else 99.0
    if gap_pct <= 2.8:
        return {
            "status": "WATCH_NEAR_BUY",
            "shortTag": f"👀差{gap_pct:.1f}%・先觀望暫不買",
            "actionText": f"距離買點僅差 {gap_pct:.1f}%，暫先盯盤不提前買進",
            "shouldActNow": False,
            "side": "HOLD",
        }

    if brk_f > 0 and px_f > 0:
        return {
            "status": "WAIT_BUY",
            "shortTag": f"⏳差{gap_pct:.1f}%・未到買點",
            "actionText": f"距離買點尚差 {gap_pct:.1f}%，未到買點暫不買進",
            "shouldActNow": False,
            "side": "HOLD",
        }

    return {
        "status": "WAIT_BUY",
        "shortTag": "⏳未到買點・暫不買",
        "actionText": "尚未到達進場買點，暫不買進",
        "shouldActNow": False,
        "side": "HOLD",
    }


def build_action_verdict_summary_html(
    title: str,
    buy_items: list[str],
    sell_stop_items: list[str],
    sell_trim_items: list[str],
    wait_confirm_items: list[str] | None = None,
) -> list[str]:
    """Render a compact, unmistakable Buy/Sell instruction summary block in Telegram HTML."""
    wait_list = wait_confirm_items or []
    lines = [f"<b>{html.escape(title)}</b>"]

    has_buy = bool(buy_items)
    has_sell = bool(sell_stop_items or sell_trim_items)
    has_wait = bool(wait_list)

    if not has_buy and not has_sell and not has_wait:
        lines.append("• ⚪ <b>目前暫無須買進或賣出標的（全部續抱觀望，等觸價再動作）</b>")
        return lines

    if has_buy:
        more = f" 等{len(buy_items)}檔" if len(buy_items) > 4 else ""
        lines.append(f"• 🟢 <b>已達買點（建議買進）</b>：{', '.join(buy_items[:4])}{more}")
    if sell_stop_items:
        more = f" 等{len(sell_stop_items)}檔" if len(sell_stop_items) > 4 else ""
        lines.append(f"• 🔴 <b>已破防守（建議賣出／停損）</b>：{', '.join(sell_stop_items[:4])}{more}")
    if sell_trim_items:
        more = f" 等{len(sell_trim_items)}檔" if len(sell_trim_items) > 4 else ""
        lines.append(f"• 🟠 <b>已達減碼區（建議分批賣出）</b>：{', '.join(sell_trim_items[:4])}{more}")
    if wait_list:
        more = f" 等{len(wait_list)}檔" if len(wait_list) > 3 else ""
        lines.append(f"• 🟡 <b>已觸價待確認（先觀望不急追）</b>：{', '.join(wait_list[:3])}{more}")

    if not has_buy:
        lines.append("• 🟢 <b>買進建議</b>：暫無")
    if not has_sell:
        lines.append("• 🔴 <b>賣出建議</b>：暫無")
    return lines
