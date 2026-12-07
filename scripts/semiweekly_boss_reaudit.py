#!/usr/bin/env python3
"""
Alpha Stock Division — Semi-Weekly Automated Boss Portfolio Re-Audit (`semiweekly_boss_reaudit.py`).
Runs twice a week (Wed 20:00 & Sun 20:00 Asia/Taipei) via Contabo VPS -> GitHub workflow_dispatch ($0, 0 AI quota):
1. Fetches fresh 1-year daily bars from Yahoo Finance for all Boss TW 10 + US 15 holdings + macro benchmarks.
2. Recalculates live 20MA / 50MA / 200MA, 1W / 1M returns, RS vs benchmark, and updates `boss_watchlist.json`.
3. Detects technical regime changes (reclaimed 20MA/50MA, breached defenseStop, reached trim zone).
4. Writes a dated Markdown report (`daily-reports/boss-reaudit-YYYY-MM-DD.md`) and pushes a concise
   Semi-Weekly Portfolio Health & Action Brief to Telegram.
"""

import argparse
import html
import json
import os
import sys
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
BOSS_WATCH_PATH = ROOT / "boss_watchlist.json"
REPORTS_DIR = ROOT / "daily-reports"
WARROOM_URL = "https://howardkung.github.io/alpha-stock-warroom/"
TZ_TW = timezone(timedelta(hours=8))


def fetch_1y_stats(symbol: str) -> dict | None:
    url = f"https://query1.finance.yahoo.com/v8/finance/chart/{urllib.parse.quote(symbol)}?range=1y&interval=1d"
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    try:
        with urllib.request.urlopen(req, timeout=12) as r:
            d = json.loads(r.read().decode("utf-8"))
        res = d["chart"]["result"][0]
        meta = res.get("meta", {})
        q = res["indicators"]["quote"][0]
        closes = [float(c) for c in (q.get("close") or []) if c is not None]
        if not closes:
            return None
        px = float(meta.get("regularMarketPrice") or closes[-1])
        ma20 = round(sum(closes[-20:]) / min(20, len(closes)), 2)
        ma50 = round(sum(closes[-50:]) / min(50, len(closes)), 2)
        ma200 = round(sum(closes[-200:]) / min(200, len(closes)), 2) if len(closes) >= 60 else 0.0
        ret1w = round(((px - closes[-6]) / closes[-6]) * 100.0, 2) if len(closes) >= 6 else 0.0
        ret1m = round(((px - closes[-22]) / closes[-22]) * 100.0, 2) if len(closes) >= 22 else 0.0
        return {
            "price": round(px, 2),
            "ma20": ma20,
            "ma50": ma50,
            "ma200": ma200,
            "ret1w": ret1w,
            "ret1m": ret1m,
        }
    except Exception:
        return None


def analyze_group(items: list[dict], bench_1m: float) -> tuple[list[dict], list[str], dict]:
    results = []
    alerts = []
    tot_cost = 0.0
    tot_mv = 0.0
    above_ma20 = 0

    for it in items:
        sym = it["symbol"]
        st = fetch_1y_stats(sym)
        if not st:
            continue
        px = st["price"]
        prev_ma20 = float(it.get("ma20") or 0.0)
        it["lastPrice"] = px
        it["ma20"] = st["ma20"]
        it["ma50"] = st["ma50"]
        if st["ma200"] > 0:
            it["ma200"] = st["ma200"]

        defense = float(it.get("defenseStop") or 0.0)
        trim = float(it.get("resistanceOrTrim") or 0.0)
        cost = float(it.get("cost") or 0.0)
        shares = float(it.get("shares") or 0.0)
        pnl_pct = round(((px - cost) / cost) * 100.0, 2) if cost > 0 else None
        if cost > 0 and shares > 0:
            tot_cost += cost * shares
            tot_mv += px * shares

        if px >= st["ma20"]:
            above_ma20 += 1

        rs_1m = round(st["ret1m"] - bench_1m, 2)
        status = "觀望整理"
        priority = 3
        if defense and px <= defense:
            status = f"🚨 跌破防守死線 ({defense})"
            priority = 1
            alerts.append(f"🚨 <b>{html.escape(it.get('code', sym))} {html.escape(it.get('name', ''))}</b> 現價 <code>{px}</code> 跌破防守線 <code>{defense}</code>（週 {st['ret1w']:+.1f}%）")
        elif trim and px >= round(trim * 0.985, 2):
            status = f"💰 觸及減碼／壓力區 ({trim})"
            priority = 1
            alerts.append(f"💰 <b>{html.escape(it.get('code', sym))} {html.escape(it.get('name', ''))}</b> 現價 <code>{px}</code> 逼近／觸及減碼區 <code>{trim}</code>（週 {st['ret1w']:+.1f}%）")
        elif px >= st["ma20"] and (st["ma50"] > 0 and px >= st["ma50"]):
            status = "🟢 站穩月季線強勢多頭"
            priority = 2
        elif px >= st["ma20"]:
            status = "🟢 站上月線修復中"
            priority = 2
            if prev_ma20 and px >= st["ma20"] and st["ret1w"] >= 5.0:
                alerts.append(f"🔥 <b>{html.escape(it.get('code', sym))} {html.escape(it.get('name', ''))}</b> 週漲 <code>{st['ret1w']:+.1f}%</code> 強勢站回月線 <code>{st['ma20']}</code>")
        else:
            status = "🟠 月線下方弱勢整理"
            priority = 3

        results.append({
            "code": it.get("code", sym),
            "name": it.get("name", ""),
            "price": px,
            "cost": cost if cost > 0 else None,
            "pnlPct": pnl_pct,
            "ma20": st["ma20"],
            "ma50": st["ma50"],
            "ma200": st["ma200"],
            "ret1w": st["ret1w"],
            "ret1m": st["ret1m"],
            "rs1m": rs_1m,
            "defense": defense,
            "trim": trim,
            "status": status,
            "priority": priority,
        })

    summary = {
        "count": len(results),
        "aboveMa20": above_ma20,
        "totCost": round(tot_cost, 2),
        "totMv": round(tot_mv, 2),
        "totPnl": round(tot_mv - tot_cost, 2),
        "totPnlPct": round(((tot_mv - tot_cost) / tot_cost) * 100.0, 2) if tot_cost > 0 else None,
    }
    return results, alerts, summary


def send_telegram(token: str, chat_id: str, text: str) -> None:
    url = f"https://api.telegram.org/bot{token}/sendMessage"
    payload = json.dumps({
        "chat_id": chat_id,
        "text": text,
        "parse_mode": "HTML",
        "disable_web_page_preview": True,
    }).encode("utf-8")
    req = urllib.request.Request(url, data=payload, headers={"Content-Type": "application/json"}, method="POST")
    with urllib.request.urlopen(req, timeout=15) as resp:
        body = json.loads(resp.read().decode("utf-8"))
        if not body.get("ok"):
            raise RuntimeError(f"Telegram API error: {body}")


def main() -> int:
    parser = argparse.ArgumentParser(description="Semi-weekly Boss TW 10 + US 15 Re-Audit")
    parser.add_argument("--dry-run", action="store_true", help="Do not write files or send Telegram")
    args = parser.parse_args()

    now_tw = datetime.now(TZ_TW)
    date_str = now_tw.strftime("%Y-%m-%d")
    ts_str = now_tw.strftime("%Y-%m-%d %H:%M (台灣時間)")
    shift_name = "週中體檢" if now_tw.weekday() in (1, 2, 3) else "週末總健檢"

    bw = json.loads(BOSS_WATCH_PATH.read_text(encoding="utf-8"))

    # Macro benchmarks
    twii = fetch_1y_stats("^TWII") or {"price": 0, "ret1w": 0, "ret1m": 0}
    spx = fetch_1y_stats("^GSPC") or {"price": 0, "ret1w": 0, "ret1m": 0}
    sox = fetch_1y_stats("^SOX") or {"price": 0, "ret1w": 0, "ret1m": 0}
    vix = fetch_1y_stats("^VIX") or {"price": 0, "ret1w": 0, "ret1m": 0}

    tw_rows, tw_alerts, tw_sum = analyze_group(bw.get("items", []), twii["ret1m"])
    us_rows, us_alerts, us_sum = analyze_group(bw.get("usItems", []), spx["ret1m"])

    # Refresh themeWatchlists (Quantum & Physical AI Robotics) live prices & MAs too
    tw_themes = bw.get("themeWatchlists")
    if isinstance(tw_themes, dict):
        theme_cnt = 0
        for th in tw_themes.get("themes", []):
            for tk in th.get("tickers", []):
                st = fetch_1y_stats(tk.get("symbol", ""))
                if not st:
                    continue
                tk["lastPrice"] = st["price"]
                tk["ma20"] = st["ma20"]
                tk["ma50"] = st["ma50"]
                if st["ma200"] > 0:
                    tk["ma200"] = st["ma200"]
                theme_cnt += 1
        if theme_cnt > 0:
            tw_themes["updatedAt"] = f"{date_str} ({shift_name}均線自動重算)"

    bw["updatedAt"] = f"{date_str} ({shift_name}均線自動重算)"
    bw["usUpdatedAt"] = f"{date_str} ({shift_name}均線自動重算)"

    # Build Markdown report
    md = [
        f"# 📋 二部{shift_name}報告：大 Boss 台美股 25 檔均線重算 ＆ 強弱診斷（{date_str}）",
        f"> **執行時間**：{ts_str} ｜ **加權指數**：`{twii['price']:,.0f}` (週 `{twii['ret1w']:+.1f}%` / 月 `{twii['ret1m']:+.1f}%`) ｜ **S&P 500**：`{spx['price']:,.0f}` (週 `{spx['ret1w']:+.1f}%`) ｜ **費半**：`{sox['price']:,.0f}` (週 `{sox['ret1w']:+.1f}%`) ｜ **VIX**：`{vix['price']}`",
        "",
        f"## 🇹🇼 台股 10 檔（站上 20MA：`{tw_sum['aboveMa20']}/{tw_sum['count']}` 檔）",
        "| 代號 | 名稱 | 現價 | 週漲跌 | 月漲跌 | 20MA / 50MA / 200MA | 防守 / 減碼 | 診斷狀態 |",
        "| :--- | :--- | ---: | ---: | ---: | :---: | :---: | :--- |",
    ]
    for r in sorted(tw_rows, key=lambda x: (x["priority"], -x["ret1w"])):
        md.append(
            f"| {r['code']} | {r['name']} | {r['price']} | {r['ret1w']:+.1f}% | {r['ret1m']:+.1f}% | "
            f"{r['ma20']} / {r['ma50']} / {r['ma200']} | {r['defense']} / {r['trim']} | {r['status']} |"
        )

    us_pnl_hdr = (
        f"｜總市值 `${us_sum['totMv']:,.0f}` / 成本 `${us_sum['totCost']:,.0f}` / 損益 `${us_sum['totPnl']:+,.0f}` (`{us_sum['totPnlPct']:+.1f}%`)"
        if us_sum["totCost"] > 0
        else ""
    )
    md.extend([
        "",
        f"## 🇺🇸 美股 15 檔（站上 20MA：`{us_sum['aboveMa20']}/{us_sum['count']}` 檔{us_pnl_hdr}）",
        "| 代號 | 現價 | 成本 / 損益% | 週漲跌 | 月漲跌 | 20MA / 50MA | 防守 / 減碼 | 診斷狀態 |",
        "| :--- | ---: | :---: | ---: | ---: | :---: | :---: | :--- |",
    ])
    for r in sorted(us_rows, key=lambda x: (x["priority"], -x["ret1w"])):
        c_str = f"{r['cost']} ({r['pnlPct']:+.1f}%)" if r["cost"] and r["pnlPct"] is not None else "--"
        md.append(
            f"| {r['code']} | {r['price']} | {c_str} | {r['ret1w']:+.1f}% | {r['ret1m']:+.1f}% | "
            f"{r['ma20']} / {r['ma50']} | {r['defense']} / {r['trim']} | {r['status']} |"
        )

    # Build Telegram message
    tg_lines = [
        f"📋 <b>【二部{shift_name}｜台美股 25 檔均線重算 ＆ 風控診斷】</b>",
        f"🕒 <code>{ts_str}</code>",
        f"🌍 <b>總經基準</b>：加權 <code>{twii['price']:,.0f}</code>(週<code>{twii['ret1w']:+.1f}%</code>) ｜ S&amp;P <code>{spx['price']:,.0f}</code>(週<code>{spx['ret1w']:+.1f}%</code>) ｜ 費半 <code>{sox['price']:,.0f}</code>(週<code>{sox['ret1w']:+.1f}%</code>) ｜ VIX <code>{vix['price']}</code>",
        "",
        f"🇹🇼 <b>台股 10 檔結構</b>：站上 20MA <code>{tw_sum['aboveMa20']}/{tw_sum['count']}</code> 檔",
    ]
    if tw_sum["totCost"] > 0:
        tg_lines.append(f"• 市值 <code>NT${tw_sum['totMv']:,.0f}</code> / 損益 <code>NT${tw_sum['totPnl']:+,.0f}</code> (<code>{tw_sum['totPnlPct']:+.1f}%</code>)")
    tw_best = sorted(tw_rows, key=lambda x: -x["ret1w"])[:2]
    tw_worst = sorted(tw_rows, key=lambda x: x["ret1w"])[:2]
    if tw_best:
        tg_lines.append("• 週強勢：" + "、".join(f"<b>{r['code']}{r['name']}</b>(<code>{r['ret1w']:+.1f}%</code>)" for r in tw_best))
    if tw_worst:
        tg_lines.append("• 週偏弱：" + "、".join(f"<b>{r['code']}{r['name']}</b>(<code>{r['ret1w']:+.1f}%</code>)" for r in tw_worst))

    tg_lines.extend([
        "",
        f"🇺🇸 <b>美股 15 檔結構</b>：站上 20MA <code>{us_sum['aboveMa20']}/{us_sum['count']}</code> 檔",
    ])
    if us_sum["totCost"] > 0:
        tg_lines.append(f"• 市值 <code>${us_sum['totMv']:,.0f}</code> / 成本 <code>${us_sum['totCost']:,.0f}</code> ➔ 帳面 <code>${us_sum['totPnl']:+,.0f}</code> (<code>{us_sum['totPnlPct']:+.1f}%</code>)")
    us_best = sorted(us_rows, key=lambda x: -x["ret1w"])[:3]
    us_worst = sorted(us_rows, key=lambda x: x["ret1w"])[:2]
    if us_best:
        tg_lines.append("• 週強勢：" + "、".join(f"<b>{r['code']}</b>(<code>{r['ret1w']:+.1f}%</code>)" for r in us_best))
    if us_worst:
        tg_lines.append("• 週偏弱：" + "、".join(f"<b>{r['code']}</b>(<code>{r['ret1w']:+.1f}%</code>)" for r in us_worst))

    all_alerts = (tw_alerts + us_alerts)[:6]
    if all_alerts:
        tg_lines.extend(["", "<b>⚡ 本次觸及防守／減碼／轉強關鍵訊號</b>"])
        for a in all_alerts:
            tg_lines.append(f"• {a}")
    else:
        tg_lines.extend(["", "✅ <b>目前 25 檔均未觸破防守死線，均線基準已全數刷新至最新一日。</b>"])

    tg_lines.extend([
        "",
        "💡 <i>如需啟動 AI PRO 風控官調整換股清單或重訂防守價，直接到 Antigravity 說「二部開會重審」即可！</i>",
        f'🔗 <a href="{WARROOM_URL}?tab=boss">台股 10 檔 ↗</a> ｜ <a href="{WARROOM_URL}?tab=boss-us">美股 15 檔 ↗</a>',
    ])
    tg_msg = "\n".join(tg_lines)

    if args.dry_run:
        print(f"[REAUDIT-DRY-RUN] {shift_name} TW={tw_sum['aboveMa20']}/{tw_sum['count']} US={us_sum['aboveMa20']}/{us_sum['count']} alerts={len(all_alerts)} len={len(tg_msg)}")
        print(tg_msg[:350].replace("\n", " | "))
        return 0

    BOSS_WATCH_PATH.write_text(json.dumps(bw, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    REPORTS_DIR.mkdir(parents=True, exist_ok=True)
    (REPORTS_DIR / f"boss-reaudit-{date_str}.md").write_text("\n".join(md) + "\n", encoding="utf-8")

    try:
        from notify_discord import get_webhook_url, send_discord_message
    except ImportError:
        sys.path.insert(0, str(Path(__file__).resolve().parent))
        from notify_discord import get_webhook_url, send_discord_message

    if get_webhook_url("div2"):
        send_discord_message("div2", tg_msg, is_html=True, persona="cro_guard")
        print(f"[REAUDIT] Sent Discord (div2/cro_guard) {shift_name} report ({len(tg_msg)} chars).")
        return 0

    token = os.environ.get("TELEGRAM_BOT_TOKEN", "").strip()
    chat_id = os.environ.get("TELEGRAM_CHAT_ID", "").strip()
    if token and chat_id:
        send_telegram(token, chat_id, tg_msg)
        print(f"[REAUDIT] Sent Telegram {shift_name} report ({len(tg_msg)} chars).")
    else:
        print("[REAUDIT] No Discord/Telegram secrets set — saved report & updated boss_watchlist.json locally.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
