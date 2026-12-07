#!/usr/bin/env python3
"""
Read-Only US Extended / Pre-Market / 23-5 Overnight Silent Shock Watch (`us_extended_watch.py`).
Runs at 0 cost / 0 AI quota and NEVER mutates `portfolio.json` or `boss_watchlist.json`.

Triggers Discord `div2_us` ONLY when significant after-hours/pre-market/overnight gaps
or key defense/resistance breaches occur; otherwise exits silently.
"""

from __future__ import annotations

import argparse
import html
import json
import os
import sys
import time
from datetime import datetime
from pathlib import Path

try:
    from trade_verdict import (
        build_action_verdict_summary_html,
        classify_boss_holding_action,
    )
    from us_market_clock import TZ_ET, TZ_TW, ext_session_label_zh, fetch_dual_quote
except ImportError:
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from trade_verdict import (
        build_action_verdict_summary_html,
        classify_boss_holding_action,
    )
    from us_market_clock import TZ_ET, TZ_TW, ext_session_label_zh, fetch_dual_quote

ROOT = Path(__file__).resolve().parent.parent
PORTFOLIO_PATH = ROOT / "portfolio.json"
BOSS_WATCH_PATH = ROOT / "boss_watchlist.json"
WARROOM_URL = "https://howardkung.github.io/alpha-stock-warroom/?tab=boss-us"

SESSION_RULES = {
    "post": {
        "valid_sessions": ("POST",),
        "max_age_sec": 12 * 3600,
        "stock_pct": 5.0,
        "qqq_pct": 2.0,
        "below_def_pct": -3.0,
        "header": "🚨 <b>【美股盤後財報／公告異動哨（元大盤後 09:00 前參考）】</b>",
    },
    "pre": {
        "valid_sessions": ("PRE", "OVERNIGHT"),
        "max_age_sec": 14 * 3600,
        "stock_pct": 3.0,
        "qqq_pct": 1.5,
        "below_def_pct": -2.5,
        "header": "🌅 <b>【元大美股盤前開跑異動速覽（17:00 已開盤）】</b>",
    },
    "overnight": {
        "valid_sessions": ("OVERNIGHT",),
        "max_age_sec": 10 * 3600,
        "stock_pct": 4.0,
        "qqq_pct": 1.5,
        "below_def_pct": -3.0,
        "header": "🌙 <b>【美股官方 23/5 夜盤異動速覽】</b>",
    },
}


def load_json(path: Path) -> dict:
    if not path.exists():
        return {}
    return json.loads(path.read_text(encoding="utf-8"))


def main() -> int:
    parser = argparse.ArgumentParser(description="Read-only US Extended/Overnight Shock Watch")
    parser.add_argument("--session", choices=["post", "pre", "overnight"], required=True)
    parser.add_argument("--always", action="store_true", help="Send summary even when calm (0 triggers)")
    parser.add_argument("--ignore-age", action="store_true", help="Ignore extended bar age (for weekend dry-runs)")
    parser.add_argument("--dry-run", action="store_true", help="Print rendered output without pushing Discord/TG")
    args = parser.parse_args()

    rule = SESSION_RULES[args.session]
    now_tw = datetime.now(TZ_TW)
    now_et = now_tw.astimezone(TZ_ET)
    now_epoch = int(time.time())

    pf = load_json(PORTFOLIO_PATH)
    boss_cfg = load_json(BOSS_WATCH_PATH)

    boss_map: dict[str, dict] = {}
    symbols: list[str] = []
    for it in (boss_cfg.get("usItems") or []):
        sym = str(it.get("symbol") or "").strip().upper()
        if sym:
            boss_map[sym] = it
            symbols.append(sym)

    pf_us_syms: set[str] = set()
    for pos in (pf.get("positions") or []):
        if str(pos.get("market") or "").startswith("US"):
            sym = str(pos.get("symbol") or "").strip().upper()
            if sym:
                pf_us_syms.add(sym)
                symbols.append(sym)

    for ref in ("QQQ", "TSM"):
        symbols.append(ref)

    unique_syms = list(dict.fromkeys(symbols))
    quotes: dict[str, dict] = {}
    for sym in unique_syms:
        q = fetch_dual_quote(sym)
        if q:
            quotes[sym] = q

    triggers: list[dict] = []
    has_downside_alert = False
    sell_trim_items: list[str] = []
    wait_confirm_items: list[str] = []

    for sym in unique_syms:
        q = quotes.get(sym)
        if not q:
            continue
        ext_px = q.get("extPrice")
        ext_chg = q.get("extChangePct")
        ext_sess = q.get("extSession")
        ext_epoch = q.get("extEpoch")
        if ext_px is None or ext_chg is None or not ext_sess:
            continue
        if ext_sess not in rule["valid_sessions"]:
            continue
        if not args.ignore_age:
            if not ext_epoch or (now_epoch - int(ext_epoch)) > rule["max_age_sec"]:
                continue

        reg_px = float(q["price"])
        ext_px = float(ext_px)
        ext_chg = float(ext_chg)

        meta_it = boss_map.get(sym) or {}
        defense = float(meta_it.get("defenseStop") or 0.0)
        resist = float(meta_it.get("resistanceOrTrim") or 0.0)
        cost = float(meta_it.get("cost") or 0.0)

        reasons: list[str] = []
        if sym == "QQQ":
            if abs(ext_chg) >= rule["qqq_pct"]:
                reasons.append(f"指數振幅達 {ext_chg:+.2f}%")
        else:
            if abs(ext_chg) >= rule["stock_pct"]:
                reasons.append(f"跳空 {ext_chg:+.2f}%")
            if defense > 0 and ext_px <= defense:
                if reg_px > defense:
                    reasons.append(f"延長盤跌破防守線 ${defense}")
                elif ext_chg <= rule["below_def_pct"]:
                    reasons.append(f"壓在防守 ${defense} 下再急殺 {ext_chg:+.2f}%")
            if resist > 0 and ext_px >= resist * 0.99 and reg_px < resist * 0.99:
                reasons.append(f"延長盤逼近減碼區 ${resist}")

        if reasons:
            is_down = ext_chg < 0 or (defense > 0 and ext_px <= defense)
            if is_down:
                has_downside_alert = True

            if sym == "QQQ":
                verdict_tag = "⚠️觀察大盤方向・暫不追買"
                verdict_status = "HOLD"
            else:
                v = classify_boss_holding_action(
                    ext_px,
                    defense,
                    resist,
                    is_extended=True,
                    market="US",
                    ext_chg=ext_chg,
                )
                verdict_status = v["status"]
                if verdict_status == "EXT_STOP_WARN":
                    verdict_tag = (
                        "⚠️ 盤後急殺，元大可評估限價分批降曝險或待正盤處理"
                        if ext_chg <= -8.0
                        else "⏳ 延長盤量薄暫不殺低（待正盤站不回再賣出）"
                    )
                    wait_confirm_items.append(f"{sym}(破防待正盤)")
                elif verdict_status == "SELL_TRIM":
                    verdict_tag = "🟠 建議分批賣出（元大可先掛限價鎖利）"
                    sell_trim_items.append(f"{sym}(@${ext_px:.2f})")
                elif ext_chg > 0:
                    verdict_tag = "⚪ 暫不追買・續抱觀望"
                else:
                    verdict_tag = "⚠️ 暫不賣出亦不攤平（續守防守價）"

            triggers.append({
                "symbol": sym,
                "name": meta_it.get("name") or ("Invesco QQQ" if sym == "QQQ" else "TSMC ADR" if sym == "TSM" else sym),
                "isBoss": sym in boss_map,
                "isPaper": sym in pf_us_syms,
                "regPrice": reg_px,
                "extPrice": ext_px,
                "extChangePct": ext_chg,
                "extSession": ext_sess,
                "extTimeEt": q.get("extTimeEt") or "",
                "cost": cost,
                "defense": defense,
                "resist": resist,
                "reasons": reasons,
                "verdictTag": verdict_tag,
                "verdictStatus": verdict_status,
                "priority": 0 if is_down else 1,
            })

    if not triggers and not args.always:
        print(f"[EXT-WATCH] session={args.session} calm (0 triggers, checked={len(quotes)}) — silent exit.")
        return 0

    triggers.sort(key=lambda x: (x["priority"], -abs(x["extChangePct"])))
    verdict_block = build_action_verdict_summary_html(
        "🚦【延長盤操作指令：現在要買／賣嗎？】",
        buy_items=[],
        sell_stop_items=[],
        sell_trim_items=sell_trim_items,
        wait_confirm_items=wait_confirm_items,
    )
    lines: list[str] = [
        rule["header"],
        f"🕒 <code>{now_tw.strftime('%Y-%m-%d %H:%M TWT')}</code> ｜ 美東 <code>{now_et.strftime('%H:%M ET')}</code>",
        "",
        *verdict_block,
        "",
    ]

    if triggers:
        lines.append(f"<b>🎯 觸發異動名單（共 {len(triggers)} 檔）</b>")
        for t in triggers[:10]:
            tag_parts = []
            if t["isBoss"]:
                tag_parts.append("Boss")
            if t["isPaper"]:
                tag_parts.append("模擬倉")
            tag = f"[{'/'.join(tag_parts)}] " if tag_parts else ""
            sess_zh = ext_session_label_zh(t["extSession"])
            lvl_bits = []
            if t["cost"] > 0:
                lvl_bits.append(f"本${t['cost']}")
            if t["defense"] > 0:
                lvl_bits.append(f"守${t['defense']}")
            if t["resist"] > 0:
                lvl_bits.append(f"壓${t['resist']}")
            lvl_str = f" [{' / '.join(lvl_bits)}]" if lvl_bits else ""
            lines.append(
                f"• {tag}<b>{html.escape(t['symbol'])}</b> 正盤 <code>${t['regPrice']:.2f}</code> ➔ "
                f"{sess_zh} <code>${t['extPrice']:.2f}</code> (<code>{t['extChangePct']:+.2f}%</code>) "
                f"— {html.escape('、'.join(t['reasons']))}{lvl_str} ｜ <b>{html.escape(t['verdictTag'])}</b>"
            )
    else:
        lines.append("• 本時段美股延長盤走勢平穩，暫無單檔大幅跳空或破線訊號。")

    ref_bits = []
    for ref_sym in ("QQQ", "TSM"):
        rq = quotes.get(ref_sym)
        if rq and rq.get("extPrice") is not None and rq.get("extSession"):
            sess_zh = ext_session_label_zh(rq["extSession"])
            ref_bits.append(
                f"{ref_sym} <code>${rq['price']:.2f}</code>→{sess_zh}<code>${float(rq['extPrice']):.2f}({float(rq['extChangePct']):+.1f}%)</code>"
            )
        elif rq:
            ref_bits.append(f"{ref_sym} <code>${rq['price']:.2f}</code>({rq['dayChangePct']:+.1f}%)")
    if ref_bits:
        lines.extend(["", f"📊 <b>風向基準</b>：{' ｜ '.join(ref_bits)}"])

    lines.extend([
        "",
        "⚠️ <i>延長盤／夜盤量能偏薄、價差較寬：僅接受限價單；模擬倉停損仍以正規盤為準，切忌被薄量插針洗出場（元大冬令盤後至 09:00，週五提早 1h）。</i>",
        f'🔗 <a href="{WARROOM_URL}">開啟大 Boss 美股 15 檔戰情面板 ↗</a>',
    ])

    msg = "\n".join(lines)
    persona = "cro_guard" if has_downside_alert else "news_radar"

    if args.dry_run:
        print(f"[EXT-WATCH-DRY-RUN] session={args.session} persona={persona} triggers={len(triggers)} checked={len(quotes)}")
        print(msg)
        return 0

    try:
        from notify_discord import get_webhook_url, send_discord_message
    except ImportError:
        sys.path.insert(0, str(Path(__file__).resolve().parent))
        from notify_discord import get_webhook_url, send_discord_message

    if get_webhook_url("div2_us"):
        send_discord_message("div2_us", msg, is_html=True, persona=persona)
        print(f"[DISCORD-EXT-WATCH] Sent {args.session} alert ({len(triggers)} triggers) to div2_us as {persona}.")
        return 0

    token = os.environ.get("TELEGRAM_BOT_TOKEN", "").strip()
    chat_id = os.environ.get("TELEGRAM_CHAT_ID", "").strip()
    if token and chat_id:
        import urllib.request

        url = f"https://api.telegram.org/bot{token}/sendMessage"
        payload = json.dumps({
            "chat_id": chat_id,
            "text": msg,
            "parse_mode": "HTML",
            "disable_web_page_preview": True,
        }).encode("utf-8")
        req = urllib.request.Request(url, data=payload, headers={"Content-Type": "application/json"}, method="POST")
        with urllib.request.urlopen(req, timeout=15):
            pass
        print(f"[TG-EXT-WATCH] Sent {args.session} alert ({len(triggers)} triggers).")
        return 0

    print("[EXT-WATCH] No Discord/Telegram secrets configured — skipping push gracefully.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
