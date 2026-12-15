#!/usr/bin/env python3
"""
Zero-Cost Telegram Bot Push Notification Engine (`send_telegram_alert.py`).
Uses Python standard library only (`urllib.request`, `json`, `os`).
Reads `TELEGRAM_BOT_TOKEN` and `TELEGRAM_CHAT_ID` strictly from environment variables.
If either is unset or empty, exits gracefully with code 0 so GitHub Actions stays green.

Modes:
  --mode auto     : 06:00~11:30 Asia/Taipei -> morning brief; otherwise -> close settlement report
  --mode morning  : Force 3-minute Morning Boss Brief
  --mode settle   : Force Paper-Fund Close Settlement & Alpha Benchmark report
"""

import argparse
import html
import json
import os
import sys
import urllib.error
import urllib.request
from datetime import datetime, timedelta
from pathlib import Path

try:
    from trade_verdict import (
        build_action_verdict_summary_html,
        classify_boss_holding_action,
        classify_pending_buy_action,
    )
    from us_market_clock import TZ_ET, TZ_TW, fetch_dual_quote, format_ext_badge
except ImportError:
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from trade_verdict import (
        build_action_verdict_summary_html,
        classify_boss_holding_action,
        classify_pending_buy_action,
    )
    from us_market_clock import TZ_ET, TZ_TW, fetch_dual_quote, format_ext_badge

ROOT = Path(__file__).resolve().parent.parent
PORTFOLIO_PATH = ROOT / "portfolio.json"
NEWS_FEED_PATH = ROOT / "news_feed.json"
INTRADAY_PULSE_PATH = ROOT / "intraday_pulse.json"
BOSS_WATCH_PATH = ROOT / "boss_watchlist.json"
DISPATCH_STATE_PATH = ROOT / "tg_dispatch_state.json"
WARROOM_URL = "https://howardkung.github.io/alpha-stock-warroom/"

# Exact mapping from GitHub Actions `on.schedule` cron expressions to intended report modes
SCHEDULE_TO_MODE = {
    "15 0 * * 1-5": "pre_tw",
    "50 5 * * 1-5": "post_tw",
    "0 13 * * 1-5": "pre_us",
    "30 21 * * 1-5": "post_us",
}

# Expected Taiwan Time (minutes from midnight) and max acceptable delay (minutes) for backup GitHub schedule runs
MODE_FRESHNESS_WINDOWS = {
    "pre_tw": (8 * 60 + 15, 60),    # 08:15 TWT, skip if delayed past 09:15
    "post_tw": (13 * 60 + 50, 150), # 13:50 TWT, skip if delayed past 16:20
    "pre_us": (21 * 60 + 0, 90),    # fallback EST 21:00 TWT
    "post_us": (5 * 60 + 30, 150),  # fallback EST 05:30 TWT
}


def load_json(path: Path) -> dict:
    if not path.exists():
        return {}
    return json.loads(path.read_text(encoding="utf-8"))


def save_dispatch_state(mode: str, now_tw: datetime, source: str) -> None:
    state = load_json(DISPATCH_STATE_PATH)
    last_sent = state.setdefault("lastSent", {})
    last_sent[mode] = {
        "date": now_tw.strftime("%Y-%m-%d"),
        "sentAt": now_tw.strftime("%Y-%m-%d %H:%M:%S (台灣時間)"),
        "source": source or "unknown",
    }
    state["updatedAt"] = now_tw.strftime("%Y-%m-%d %H:%M:%S (台灣時間)")
    DISPATCH_STATE_PATH.write_text(json.dumps(state, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def resolve_mode(requested_mode: str, now_tw: datetime, gh_schedule: str) -> str:
    if requested_mode == "morning":
        return "pre_tw"
    if requested_mode == "settle":
        return "post_tw"
    if requested_mode in ("pre_tw", "post_tw", "pre_us", "post_us"):
        return requested_mode

    # Auto mode: trust GitHub's exact cron string first so delayed schedule runs never misclassify the session
    sched_key = gh_schedule.strip()
    if sched_key in SCHEDULE_TO_MODE:
        return SCHEDULE_TO_MODE[sched_key]

    hhmm = now_tw.hour * 60 + now_tw.minute
    if 390 <= hhmm <= 545:        # 06:30 ~ 09:05 TWT -> TW Pre-Market
        return "pre_tw"
    if 810 <= hhmm <= 1080:       # 13:30 ~ 18:00 TWT -> TW Post-Market
        return "post_tw"
    if 1170 <= hhmm <= 1350:      # 19:30 ~ 22:30 TWT -> US Pre-Market
        return "pre_us"
    if 210 <= hhmm < 390:         # 03:30 ~ 06:29 TWT -> US Post-Market (covers DST 04:30 & Std 05:30)
        return "post_us"
    return "post_tw"


def check_freshness_for_schedule(mode: str, now_tw: datetime) -> tuple[bool, str]:
    """Ensure a severely delayed GitHub `on: schedule` run does not fire hours late."""
    if mode not in MODE_FRESHNESS_WINDOWS:
        return True, ""
    target_min, max_delay_min = MODE_FRESHNESS_WINDOWS[mode]
    if mode in ("pre_us", "post_us"):
        now_et = now_tw.astimezone(TZ_ET)
        et_target = now_et.replace(hour=(8 if mode == "pre_us" else 16), minute=(0 if mode == "pre_us" else 30), second=0, microsecond=0)
        tw_target = et_target.astimezone(TZ_TW)
        target_min = tw_target.hour * 60 + tw_target.minute
    now_min = now_tw.hour * 60 + now_tw.minute
    delay = now_min - target_min
    if delay < -720:
        delay += 1440
    elif delay > 720:
        delay -= 1440
    if delay > max_delay_min:
        return False, f"delayed by {delay}m (limit {max_delay_min}m)"
    if delay < -30:
        return False, f"triggered {-delay}m too early"
    return True, ""


def fmt_pct(val: float | int | None) -> str:
    v = float(val or 0.0)
    return f"{v:+.2f}%"


def _get_live_pending_buy_verdict(pf: dict, ord_item: dict, pulse: dict) -> tuple[float, dict]:
    sym = str(ord_item.get("symbol") or "")
    brk = ord_item.get("breakoutBuyAbove")
    pull = ord_item.get("pullbackBuyBelow")
    watch_map = {str(w.get("symbol")): w for w in (pulse.get("watchlistAdvices") or []) if w.get("symbol")}
    w_live = watch_map.get(sym) or {}
    px = float(w_live.get("intradayPrice") or 0.0)
    if px <= 0:
        try:
            dq = fetch_dual_quote(sym, timeout=5)
            if dq and dq.get("price"):
                px = float(dq["price"])
        except Exception:
            pass

    mp = pulse.get("marketPulse") or {}
    vix = float(mp.get("vix") or 20.0)
    twii_px = float(mp.get("twiiPrice") or 0.0)
    fx = float(pf.get("fxUsdTwd") or 33.0)
    macro_blocked = (
        (sym == "3711.TW" and fx >= 32.90)
        or (sym == "ANET" and vix >= 25.0)
        or (sym == "6223.TWO" and twii_px > 0 and twii_px < 40200)
    )
    buy_v = classify_pending_buy_action(
        px,
        breakout=brk,
        pullback=pull,
        macro_blocked=macro_blocked,
        is_preclose=False,
        is_regular_open=False,
    )
    return px, buy_v


def build_market_action_verdict_block(
    pf: dict,
    is_us: bool,
    phase: str = "pre",
    us_rows: list[dict] | None = None,
) -> list[str]:
    boss_cfg = load_json(BOSS_WATCH_PATH)
    pulse = load_json(INTRADAY_PULSE_PATH)
    buy_items: list[str] = []
    sell_stop_items: list[str] = []
    sell_trim_items: list[str] = []
    wait_confirm_items: list[str] = []

    if is_us:
        if us_rows is not None:
            for r in us_rows:
                v = r.get("verdict") or classify_boss_holding_action(
                    r.get("px", 0.0),
                    0.0 if r.get("defense") == "--" else float(r.get("defense") or 0.0),
                    0.0 if r.get("trim") == "--" else float(r.get("trim") or 0.0),
                    ma20=float(r.get("ma20") or 0.0),
                    quadrant=str(r.get("quadrant") or ""),
                    is_preclose=False,
                    is_extended=False,
                    market="US",
                )
                sym = str(r.get("sym") or "")
                px = float(r.get("px") or 0.0)
                if v["status"] == "SELL_STOP":
                    sell_stop_items.append(f"{sym}(${px:.2f})")
                elif v["status"] == "SELL_TRIM":
                    sell_trim_items.append(f"{sym}(${px:.2f})")
                elif v["status"] == "BUY_PULLBACK":
                    buy_items.append(f"{sym}(${px:.2f})")
        else:
            live_map = {x.get("symbol"): x for x in (pulse.get("bossUsWatchAdvices") or [])}
            for it in (boss_cfg.get("usItems") or []):
                sym = str(it.get("symbol") or "")
                live = live_map.get(sym) or {}
                px = float(live.get("intradayPrice") or it.get("lastPrice") or 0.0)
                v = classify_boss_holding_action(
                    px,
                    float(it.get("defenseStop") or 0.0),
                    float(it.get("resistanceOrTrim") or 0.0),
                    ma20=float(it.get("ma20") or 0.0),
                    quadrant=str(it.get("quadrant") or ""),
                    is_preclose=False,
                    is_extended=False,
                    market="US",
                )
                if v["status"] == "SELL_STOP":
                    sell_stop_items.append(f"{sym}(${px:.2f})")
                elif v["status"] == "SELL_TRIM":
                    sell_trim_items.append(f"{sym}(${px:.2f})")
                elif v["status"] == "BUY_PULLBACK":
                    buy_items.append(f"{sym}(${px:.2f})")
    else:
        live_map = {x.get("symbol"): x for x in (pulse.get("bossWatchAdvices") or [])}
        for it in (boss_cfg.get("items") or []):
            sym = str(it.get("symbol") or "")
            code = str(it.get("code") or sym.split(".")[0])
            name = str(it.get("name") or "")
            live = live_map.get(sym) or {}
            px = float(live.get("intradayPrice") or it.get("lastPrice") or 0.0)
            v = classify_boss_holding_action(
                px,
                float(it.get("defenseStop") or 0.0),
                float(it.get("resistanceOrTrim") or 0.0),
                ma20=float(it.get("ma20") or 0.0),
                quadrant=str(it.get("quadrant") or ""),
                is_preclose=False,
                is_extended=False,
                market="TW",
            )
            lbl = f"{code}{name}({px})"
            if v["status"] == "SELL_STOP":
                sell_stop_items.append(lbl)
            elif v["status"] == "SELL_TRIM":
                sell_trim_items.append(lbl)
            elif v["status"] == "BUY_PULLBACK":
                buy_items.append(f"{code}{name}(月線低接@{px})")

    for o in pf.get("pendingOrders", []):
        if str(o.get("market") or "").startswith("US") != is_us:
            continue
        px, buy_v = _get_live_pending_buy_verdict(pf, o, pulse)
        lbl = f"{o.get('symbol')}{o.get('name', '')}({px or '--'})"
        if buy_v["side"] == "BUY":
            buy_items.append(lbl)
        elif buy_v["status"] in ("BUY_BLOCKED", "BUY_WAIT_CONFIRM"):
            wait_confirm_items.append(f"{o.get('symbol')}({buy_v['shortTag']})")

    if phase == "pre":
        title = f"🚦【{'今晚美股' if is_us else '今日台股'}盤前：目前是否要買進／賣出？】"
    else:
        title = f"🚦【{'美股' if is_us else '台股'}收盤結論：次日是否要買進／賣出？】"

    return build_action_verdict_summary_html(
        title,
        buy_items=buy_items,
        sell_stop_items=sell_stop_items,
        sell_trim_items=sell_trim_items,
        wait_confirm_items=wait_confirm_items,
    )


def build_theme_radar_lines(news: dict, max_items: int = 3) -> list[str]:
    """Renders compact auto-detected hot theme radar + newly auto-tracked theme notifications."""
    radar = news.get("themeRadar") or {}
    newly = radar.get("newlyAutoTracked") or []
    hot = radar.get("hotThemes") or []
    if not hot and not newly:
        return []
    out: list[str] = []
    if newly:
        out.append("<b>🆕【二部已自動立案追蹤新題材（有異議請告知移除）】</b>")
        for nt in newly[:3]:
            name = html.escape(str(nt.get("name", "")))
            cnt = int(nt.get("tickerCount") or 0)
            score = int(nt.get("score") or 0)
            hp = "、".join(nt.get("healthyPicks") or [])
            op = "、".join(nt.get("overheatedPicks") or [])
            extra = ""
            if hp:
                extra += f"｜🟢健康多頭：{html.escape(hp)}"
            if op:
                extra += f"｜🚨過熱禁追：{html.escape(op)}"
            out.append(f"• <b>{name}</b>（熱度<code>{score}</code>｜已自動寫入 <code>{cnt}</code> 檔報價與均線{extra}）")
        out.append("")
    if hot:
        out.append("<b>🔥【二部自動題材挖掘雷達（0 額度跨媒體熱度）】</b>")
        for th in hot[:max_items]:
            name = html.escape(str(th.get("name", "")))
            badge = html.escape(str(th.get("heatBadge", "🔥")))
            score = int(th.get("score") or 0)
            surge = int(th.get("surgeHits") or 0)
            if th.get("autoTrackedNow"):
                flag = " <b>[🆕剛剛自動立案]</b>"
            elif th.get("newThemeAlert"):
                flag = " <b>[🚨未建檔新題材]</b>"
            elif th.get("tracked"):
                flag = " [✅已追蹤]"
            else:
                flag = ""
            hl_txt = ""
            hls = th.get("topHeadlines") or []
            if hls:
                t0 = html.escape(str(hls[0].get("title", ""))[:42])
                hl_txt = f" — {t0}"
            out.append(f"• {badge} <b>{name}</b>{flag} (熱度<code>{score}</code>/強攻<code>{surge}</code>){hl_txt}")
    return out


def build_premarket_message(pf: dict, news: dict, now_tw: datetime, is_us: bool = False) -> str:
    brief = news.get("executiveBrief", {})
    t_items = brief.get("takeawayItems", [])[:6]
    takeaways = brief.get("boss3MinTakeaways", [])[:6]
    social = news.get("social", {})
    ptt = social.get("pttStock", {})
    reddit = social.get("redditHotTickers", [])

    s = pf.get("summary", {})
    nav = int(s.get("navTwd", 1000000))
    ret_pct = float(s.get("totalReturnPct", 0.0))
    alpha = float(s.get("alphaVs0050Pct", 0.0))
    cash = int(s.get("cashTwd", 0))

    header = "🌆 <b>【美股盤前獨立戰略專報 ＆ 今晚買賣好球帶】</b>" if is_us else "🌅 <b>【台股盤前獨立戰略早報 ＆ 今日買賣預備單】</b>"
    lines = [
        header,
        f"🕒 <code>{now_tw.strftime('%Y-%m-%d %H:%M')} (台灣時間 · 開盤前專報)</code>",
        "",
        "<b>📌 盤前核心情報重點（皆附媒體來源）</b>",
    ]
    if t_items:
        for idx, it in enumerate(t_items, 1):
            src = html.escape(str(it.get("source", "財經媒體")))
            url = html.escape(str(it.get("url", "")))
            cat = html.escape(str(it.get("category", "")))
            txt = html.escape(str(it.get("text", "")))
            src_tag = f'<a href="{url}">{src} ↗</a>' if url else src
            lines.append(f"{idx}. {it.get('icon', '•')} <b>{cat}</b>：{txt} ［來源：{src_tag}］")
    elif takeaways:
        for idx, t in enumerate(takeaways, 1):
            lines.append(f"{idx}. {html.escape(str(t))}")
    else:
        lines.append("• 暫無重點摘要，請開啟戰情網檢視即時雷達。")

    theme_lines = build_theme_radar_lines(news, max_items=3)
    if theme_lines:
        lines.extend(["", *theme_lines])

    lines.append("")
    if not is_us:
        ptt_label = html.escape(str(ptt.get("sentimentLabel", "情緒監測中")))
        ptt_url = html.escape(str(ptt.get("sourceUrl", "https://www.ptt.cc/bbs/Stock/index.html")))
        lines.append(f'<b>💬 PTT 股版散戶溫度計</b>：{ptt_label} ［來源：<a href="{ptt_url}">PTT Stock 股版 ↗</a>］')
    elif reddit:
        top3 = " ｜ ".join(
            f'<a href="{html.escape(str(r.get("url", "")))}"><b>${html.escape(str(r.get("ticker", "")))}</b></a> ({r.get("mentions", 0)}則, {float(r.get("momentum24hPct", 0)):+.0f}%)'
            for r in reddit[:3]
        )
        lines.append(f"<b>👽 美股社群熱議</b>：{top3} ［來源：Reddit WSB/r/stocks］")

    us_lines_pre: list[str] = []
    us_rows_pre: list[dict] | None = None
    if is_us:
        us_lines_pre, us_rows_pre = _build_boss_us_summary_with_rows(fetch_live_ext=True)

    verdict_block = build_market_action_verdict_block(pf, is_us=is_us, phase="pre", us_rows=us_rows_pre)
    if verdict_block:
        lines.extend(["", *verdict_block])

    # Pre-market actionable buy zones for the upcoming session
    pulse = load_json(INTRADAY_PULSE_PATH)
    pending = [
        o for o in pf.get("pendingOrders", [])
        if (o["market"].startswith("US") if is_us else o["market"].startswith("TW"))
    ]
    if pending:
        lines.extend(["", f"<b>🎯 {'今晚美股' if is_us else '今日台股'}開盤預備買進好球帶（開市後每 20m 自動盯盤）</b>"])
        for o in pending[:5]:
            px_live, buy_v = _get_live_pending_buy_verdict(pf, o, pulse)
            cond = (
                f"低接 &lt;= {o['pullbackBuyBelow']} 或突破 &gt;= {o['breakoutBuyAbove']}"
                if o.get("pullbackBuyBelow")
                else f"突破 &gt;= {o['breakoutBuyAbove']}"
            )
            px_hint = f"現 {px_live}｜" if px_live > 0 else ""
            lines.append(
                f"• <b>{html.escape(o['symbol'])} {html.escape(o['name'])}</b>：{px_hint}{cond}"
                f"（目標 {o['targetPrice']} / 停損 {o['stopLoss']}）➔ <b>{html.escape(buy_v['shortTag'])}</b>"
            )

    if not is_us:
        tw_lines = build_boss_tw_premarket_lines()
        if tw_lines:
            lines.extend(["", *tw_lines])
        div1 = load_json(ROOT / "div1_traffic.json")
        if div1.get("apify"):
            ap = div1["apify"]
            gh = div1.get("github", {})
            n8 = div1.get("n8n", {})
            lines.extend([
                "",
                "<b>💰 金流一部 6 座收銀台流量日報</b>",
                f"• Apify 5 機呼叫 <code>{ap.get('totalRuns', 0)}</code> 次（<code>{ap.get('totalUsers', 0)}</code> 人）｜ GH 14d 瀏覽 <code>{gh.get('totalViews14d', 0)}</code> / Clone <code>{gh.get('totalClones14d', 0)}</code> ｜ n8n 上架 <code>{n8.get('approvedCount', 0)}</code> 支",
            ])
    else:
        if us_lines_pre:
            lines.extend(["", *us_lines_pre])
        lines.extend(["", "🏦 <b>元大盤前提醒</b>：投資先生全日盤已開市（僅限價單，量薄勿追高；模擬倉停損仍鎖定正規盤）。"])

    lines.extend([
        "",
        f"<b>💼 模擬倉盤前基準</b>：NAV <code>NT${nav:,}</code> (<code>{fmt_pct(ret_pct)}</code>) ｜ Alpha <code>{fmt_pct(alpha)}</code> ｜ 現金 <code>NT${cash:,}</code>",
        f'🔗 <a href="{WARROOM_URL}?tab={"boss-us" if is_us else "boss"}">開啟戰情網 ＆ 持股損益面板 ↗</a>',
    ])
    return "\n".join(lines)


def build_boss_tw_premarket_lines() -> list[str]:
    boss_cfg = load_json(BOSS_WATCH_PATH)
    items = boss_cfg.get("items") or []
    if not items:
        return []
    pulse = load_json(INTRADAY_PULSE_PATH)
    live_map = {x.get("symbol"): x for x in (pulse.get("bossWatchAdvices") or [])}
    ranked = []
    for it in items:
        sym = it.get("symbol", "")
        live = live_map.get(sym) or {}
        px = float(live.get("intradayPrice") or it.get("lastPrice") or 0.0)
        ma20 = float(it.get("ma20") or 0.0)
        defense = float(it.get("defenseStop") or 0.0)
        trim = float(it.get("resistanceOrTrim") or 0.0)
        quad = str(it.get("quadrant") or "")
        dist_def_pct = ((px - defense) / px * 100.0) if (px > 0 and defense > 0) else 99.0

        v = classify_boss_holding_action(
            px,
            defense,
            trim,
            ma20=ma20,
            quadrant=quad,
            is_preclose=False,
            is_extended=False,
            market="TW",
        )
        prio_map = {
            "SELL_STOP": 0,
            "SELL_TRIM": 1,
            "WATCH_NEAR_STOP": 1,
            "BUY_PULLBACK": 2,
            "HOLD": 3,
        }
        prio = prio_map.get(v["status"], 4)

        ranked.append((prio, dist_def_pct, {
            "code": it.get("code", ""),
            "name": it.get("name", ""),
            "px": px,
            "ma20": ma20,
            "defense": defense,
            "trim": trim,
            "tag": v["shortTag"],
        }))

    ranked.sort(key=lambda x: (x[0], x[1]))
    out = ["<b>👑 大 Boss 台股 10 檔盤前動態操作判定</b>"]
    for _, _, r in ranked[:5]:
        out.append(
            f"• <code>{html.escape(str(r['code']))} {html.escape(str(r['name']))}</code> "
            f"現<code>{r['px']}</code> (月<code>{r['ma20']}</code>) ➔ <b>{html.escape(r['tag'])}</b> "
            f"[守<code>{r['defense']}</code>/壓<code>{r['trim']}</code>]"
        )
    if len(ranked) > 5:
        rest = "、".join(f"{r['code']}{r['name']}({r['px']})" for _, _, r in ranked[5:])
        out.append(f"• 其餘 5 檔（暫續抱觀望）：<code>{html.escape(rest)}</code>")
    return out


def _build_boss_us_summary_with_rows(
    title: str = "🇺🇸【大 Boss 美股 15 檔即時損益與操作判定】",
    fetch_live_ext: bool = False,
) -> tuple[list[str], list[dict]]:
    boss_cfg = load_json(BOSS_WATCH_PATH)
    us_items = boss_cfg.get("usItems") or []
    if not us_items:
        return [], []
    pulse = load_json(INTRADAY_PULSE_PATH)
    live_map = {x.get("symbol"): x for x in (pulse.get("bossUsWatchAdvices") or [])}

    rows = []
    tot_cost = 0.0
    tot_mv = 0.0
    for it in us_items:
        sym = it.get("symbol", "")
        cost = float(it.get("cost") or 0.0)
        shares = float(it.get("shares") or 0.0)
        live = live_map.get(sym) or {}
        dual_q = None
        if fetch_live_ext and sym:
            try:
                dual_q = fetch_dual_quote(sym, timeout=6)
            except Exception:
                dual_q = None
        if dual_q:
            px = float(dual_q["price"])
            chg = float(dual_q["dayChangePct"])
        else:
            px = float(live.get("intradayPrice") or it.get("lastPrice") or 0.0)
            chg = float(live.get("dayChangePct") or 0.0)
            if live.get("extPrice") is not None and live.get("extSession"):
                dual_q = {
                    "extPrice": live.get("extPrice"),
                    "extChangePct": live.get("extChangePct"),
                    "extSession": live.get("extSession"),
                }

        ext_badge = format_ext_badge(dual_q, min_abs_pct=0.5)
        ext_chg_val = float((dual_q or {}).get("extChangePct") or 0.0)
        if cost > 0 and shares > 0 and px > 0:
            tot_cost += cost * shares
            tot_mv += px * shares
            pnl_pct = ((px - cost) / cost) * 100.0
        else:
            pnl_pct = 0.0

        defense_f = float(it.get("defenseStop") or 0.0)
        trim_f = float(it.get("resistanceOrTrim") or 0.0)
        verdict = classify_boss_holding_action(
            px,
            defense_f,
            trim_f,
            ma20=float(it.get("ma20") or 0.0),
            quadrant=str(it.get("quadrant") or ""),
            is_preclose=False,
            is_extended=False,
            market="US",
        )

        rows.append({
            "sym": sym,
            "px": px,
            "cost": cost,
            "chg": chg,
            "pnl_pct": pnl_pct,
            "ma20": it.get("ma20", 0.0),
            "quadrant": it.get("quadrant", ""),
            "defense": it.get("defenseStop", "--"),
            "trim": it.get("resistanceOrTrim", "--"),
            "priority": int(live.get("priority") or (1 if verdict["shouldActNow"] else 4)),
            "badge": live.get("badge") or it.get("quadrantLabel", ""),
            "verdict": verdict,
            "extBadge": ext_badge,
            "extChgVal": ext_chg_val,
            "extPrice": (dual_q or {}).get("extPrice"),
        })

    tot_pnl = tot_mv - tot_cost
    tot_pnl_pct = ((tot_pnl / tot_cost) * 100.0) if tot_cost > 0 else 0.0
    out = [
        f"<b>{html.escape(title)}</b>",
        f"• 總市值 <code>${tot_mv:,.0f}</code> / 成本 <code>${tot_cost:,.0f}</code> ➔ 帳面 <code>${tot_pnl:+,.0f}</code> (<code>{tot_pnl_pct:+.1f}%</code>)",
    ]
    ranked = sorted(rows, key=lambda r: (r["priority"], -max(abs(r["chg"]), abs(r["extChgVal"]))))
    for r in ranked[:5]:
        v_tag = r["verdict"]["shortTag"]
        out.append(
            f"• <b>{html.escape(r['sym'])}</b> <code>{r['px']:.2f}</code> (日<code>{r['chg']:+.1f}%</code>{html.escape(r['extBadge'])}｜本<code>{r['cost']}</code>/<code>{r['pnl_pct']:+.1f}%</code>) [守{r['defense']}/壓{r['trim']}] ➔ <b>{html.escape(v_tag)}</b>"
        )
    if len(ranked) > 5:
        rest = "、".join(f"{r['sym']}({r['pnl_pct']:+.0f}%)" for r in ranked[5:])
        out.append(f"• 其餘 10 檔：<code>{html.escape(rest)}</code>")
        ext_movers = [
            f"{r['sym']} ${float(r['extPrice']):.2f}({r['extChgVal']:+.1f}%)"
            for r in ranked[5:]
            if r["extPrice"] is not None and abs(r["extChgVal"]) >= 3.0
        ]
        if ext_movers:
            out.append(f"• ⚡ 延長盤異動（其餘標的）：<code>{html.escape('、'.join(ext_movers[:5]))}</code>")
    return out, rows


def build_boss_us_summary_lines(
    title: str = "🇺🇸【大 Boss 美股 15 檔即時損益與操作判定】",
    fetch_live_ext: bool = False,
) -> list[str]:
    out, _ = _build_boss_us_summary_with_rows(title=title, fetch_live_ext=fetch_live_ext)
    return out


def build_paper_trades_ledger(pf: dict, now_tw: datetime, mode: str) -> list[str]:
    """Always summarize today's paper-fund BUYS and SELLS (including intraday 20m fills) for the closing market."""
    is_us = mode == "post_us"
    today_str = now_tw.strftime("%Y-%m-%d")
    # US session spans Taiwan evening (yesterday_str 22:30~23:59) + early morning (today_str 00:00~05:30)
    valid_dates = {today_str, (now_tw - timedelta(days=1)).strftime("%Y-%m-%d")} if is_us else {today_str}

    def mkt_match(m: str) -> bool:
        return str(m or "").startswith("US") if is_us else str(m or "").startswith("TW")

    reason_map = {
        "INTRADAY_TARGET_HIT": "盤中達標停利",
        "TARGET_HIT": "達標停利",
        "STOP_LOSS": "觸發停損",
        "INTRADAY_STOP_LOSS": "盤中觸發停損",
        "FLASH_CRASH_STOP": "閃崩硬停損",
    }

    buys: list[str] = []
    for p in pf.get("positions", []):
        if p.get("entryDate") in valid_dates and mkt_match(p.get("market", "")):
            cur = "$" if p.get("currency") == "USD" else ""
            buys.append(
                f"• 🟢 <b>買進 {html.escape(str(p['symbol']))} {html.escape(str(p['name']))}</b>｜"
                f"<code>{p['shares']}</code> 股 @ <code>{cur}{p['entryPrice']}</code>（投入 <code>NT${int(p.get('costBasisTwd', 0)):,}</code>）"
            )

    sells: list[str] = []
    for c in pf.get("closedTrades", []):
        if c.get("exitDate") in valid_dates and mkt_match(c.get("market", "")):
            cur = "$" if c.get("currency") == "USD" else ""
            pnl = int(c.get("realizedPnlTwd", 0))
            reason = reason_map.get(str(c.get("exitReason", "")), str(c.get("exitReason", "收盤賣出")))
            sells.append(
                f"• 🔴 <b>賣出 {html.escape(str(c['symbol']))} {html.escape(str(c['name']))}</b>｜"
                f"<code>{c['shares']}</code> 股 @ <code>{cur}{c.get('exitPrice', '--')}</code>"
                f"（已實現 <code>NT${pnl:+,}</code>｜{html.escape(reason)}）"
            )
            if c.get("entryDate") in valid_dates:
                buys.append(
                    f"• 🟢 <b>買進 {html.escape(str(c['symbol']))} {html.escape(str(c['name']))}</b>｜"
                    f"<code>{c['shares']}</code> 股 @ <code>{cur}{c.get('entryPrice', '--')}</code>（當日已出場）"
                )

    mkt_label = "美股" if is_us else "台股"
    out = [f"<b>🧾【模擬倉今日{mkt_label}買賣成交明細】</b>"]
    if buys or sells:
        out.extend(buys)
        out.extend(sells)
    else:
        pos_cnt = sum(1 for p in pf.get("positions", []) if mkt_match(p.get("market", "")))
        pend_cnt = sum(1 for o in pf.get("pendingOrders", []) if mkt_match(o.get("market", "")))
        out.append(f"• 今日無買進／賣出成交（目前持有 {mkt_label} <code>{pos_cnt}</code> 檔續抱、待命條件單 <code>{pend_cnt}</code> 檔）")
    return out


def build_settle_message(pf: dict, news: dict, now_tw: datetime, mode: str = "post_tw") -> str:
    s = pf.get("summary", {})
    reports = pf.get("dailyReports", [])
    latest = reports[0] if reports else {}
    actions = latest.get("actions", [])

    nav = int(s.get("navTwd", 1000000))
    total_ret_twd = int(s.get("totalReturnTwd", 0))
    total_ret_pct = float(s.get("totalReturnPct", 0.0))
    daily_chg_twd = int(latest.get("dailyChangeTwd", 0))
    daily_chg_pct = float(latest.get("dailyChangePct", 0.0))
    tw0050_ret = float(s.get("tw0050ReturnPct", 0.0))
    tw0050_nav = int(s.get("tw0050NavTwd", 1000000))
    sp500_ret = float(s.get("sp500ReturnPct", 0.0))
    alpha = float(s.get("alphaVs0050Pct", total_ret_pct - tw0050_ret))
    cash = int(s.get("cashTwd", 0))
    cash_pct = float(s.get("cashRatioPct", 0.0))
    fx = pf.get("fxUsdTwd", "--")

    # Check if Stop-Loss / Target Take-Profit / Conditional Order Buy triggered
    alert_triggers = [
        a for a in actions
        if "無觸發" not in str(a)
        and any(k in str(a) for k in ("觸發停損", "達標停利", "條件單觸發買進", "⚡", "🛑", "🎯"))
    ]

    lines: list[str] = []
    if alert_triggers:
        lines.append("🚨 <b>【風控 / 條件單即時觸發警報！】</b> 🚨")
        for act in alert_triggers:
            lines.append(f"• <b>{html.escape(str(act))}</b>")
        lines.append("")

    alpha_verdict = "✅ 贏大盤" if alpha >= 0 else "⚠️ 落後大盤"
    lines.extend([
        f"📊 <b>【百萬模擬倉收盤戰報 ＆ 大盤對決】</b>",
        f"🕒 <code>{pf.get('lastUpdated', now_tw.strftime('%Y-%m-%d %H:%M'))}</code> ｜ <code>USD/TWD = {fx}</code>",
        "",
        f"💰 <b>最新總淨值 (NAV)</b>：<code>NT${nav:,}</code>（累計 <code>{fmt_pct(total_ret_pct)}</code> / <code>NT${total_ret_twd:+,}</code>）",
        f"📈 <b>當日結算損益</b>：<code>NT${daily_chg_twd:+,}</code> (<code>{fmt_pct(daily_chg_pct)}</code>)",
        f"🏆 <b>對決無腦買 0050</b>：模擬倉 <code>{fmt_pct(total_ret_pct)}</code> vs 0050 <code>{fmt_pct(tw0050_ret)}</code> (<code>NT${tw0050_nav:,}</code>) ➔ <b>Alpha <code>{fmt_pct(alpha)}</code> {alpha_verdict}</b>",
        f"🇺🇸 <b>美股 S&amp;P 500 基準</b>：<code>{fmt_pct(sp500_ret)}</code>",
        f"💵 <b>機動現金水位</b>：<code>NT${cash:,}</code> (<code>{cash_pct:.1f}%</code>)",
    ])

    lines.append("")
    lines.extend(build_paper_trades_ledger(pf, now_tw, mode))

    us_lines_post: list[str] = []
    us_rows_post: list[dict] | None = None
    if mode == "post_us":
        us_lines_post, us_rows_post = _build_boss_us_summary_with_rows("🇺🇸【大 Boss 美股 15 檔收盤損益與操作判定】", fetch_live_ext=True)

    verdict_block = build_market_action_verdict_block(pf, is_us=(mode == "post_us"), phase="post", us_rows=us_rows_post)
    if verdict_block:
        lines.extend(["", *verdict_block])

    brief = news.get("executiveBrief", {})
    live_pulse = brief.get("livePulse", {})
    top_headline = live_pulse.get("topMarketHeadline")
    top_src = live_pulse.get("topMarketSource", "")
    top_url = live_pulse.get("topMarketUrl", "")
    if not top_headline:
        market_items = news.get("sections", {}).get("marketAndAi", [])
        if market_items:
            top_headline = market_items[0].get("title", "")
            top_src = market_items[0].get("source", "財經媒體")
            top_url = market_items[0].get("url", "")
    if top_headline:
        src_html = (
            f' ［來源：<a href="{html.escape(str(top_url))}">{html.escape(str(top_src or "原文"))} ↗</a>］'
            if top_url
            else (f" ［來源：{html.escape(str(top_src))}］" if top_src else "")
        )
        lines.extend(["", f"📰 <b>最新市場頭條</b>：{html.escape(str(top_headline))}{src_html}"])

    theme_lines = build_theme_radar_lines(news, max_items=3)
    if theme_lines:
        lines.extend(["", *theme_lines])

    if mode == "post_us":
        if us_lines_post:
            lines.extend(["", *us_lines_post])
    else:
        pulse = load_json(INTRADAY_PULSE_PATH)
        boss_advices = pulse.get("bossWatchAdvices") or []
        if boss_advices:
            boss_cfg = load_json(BOSS_WATCH_PATH)
            quad_map = {x.get("symbol"): x.get("quadrant", "") for x in (boss_cfg.get("items") or [])}
            sorted_boss = sorted(boss_advices, key=lambda x: (x.get("priority", 4), -abs(float(x.get("dayChangePct", 0.0)))))
            lines.extend(["", "<b>👑【大 Boss 台股 10 檔收盤強弱與操作判定】</b>"])
            for b in sorted_boss[:5]:
                sym = b.get("symbol", "")
                act_tag = b.get("actionLabel") or classify_boss_holding_action(
                    float(b.get("intradayPrice") or 0.0),
                    float(b.get("defenseStop") or 0.0),
                    float(b.get("resistanceOrTrim") or 0.0),
                    ma20=float(b.get("ma20") or 0.0),
                    quadrant=str(b.get("quadrant") or quad_map.get(sym, "")),
                    is_preclose=False,
                    is_extended=False,
                    market="TW",
                )["shortTag"]
                lines.append(
                    f"• <b>{html.escape(str(b.get('code', '')))} {html.escape(str(b.get('name', '')))}</b> "
                    f"<code>{b.get('intradayPrice', '--')}</code> (<code>{float(b.get('dayChangePct', 0.0)):+.2f}%</code>) ➔ "
                    f"<b>{html.escape(str(act_tag))}</b>"
                )
            if len(sorted_boss) > 5:
                rest = "、".join(
                    f"{b.get('code', '')}({float(b.get('dayChangePct', 0.0)):+.1f}%)"
                    for b in sorted_boss[5:]
                )
                lines.append(f"• 其餘追蹤（暫續抱）：<code>{html.escape(rest)}</code>")
        else:
            boss_cfg = load_json(BOSS_WATCH_PATH)
            boss_items = boss_cfg.get("items", [])
            if boss_items:
                summary_codes = "、".join(f"{x.get('code', '')}{x.get('name', '')}" for x in boss_items[:5])
                lines.extend(["", f"<b>👑【大 Boss 台股 10 檔收盤強弱快篩】</b>", f"• 常態監測中：{html.escape(summary_codes)} 等 10 檔（詳見戰情網專屬頁籤）"])

    tab_slug = "boss-us" if mode == "post_us" else "boss"
    lines.extend(["", f'🔗 <a href="{WARROOM_URL}?tab={tab_slug}">查看完整持倉損益與戰情網 ↗</a>'])
    msg = "\n".join(lines)
    if len(msg) > 3750:
        msg = msg[:3700] + "\n...\n" + f'🔗 <a href="{WARROOM_URL}?tab={tab_slug}">查看戰情網 ↗</a>'
    return msg


def send_telegram_message(token: str, chat_id: str, text: str) -> None:
    url = f"https://api.telegram.org/bot{token}/sendMessage"
    payload = json.dumps({
        "chat_id": chat_id,
        "text": text,
        "parse_mode": "HTML",
        "disable_web_page_preview": True,
    }).encode("utf-8")
    req = urllib.request.Request(
        url,
        data=payload,
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=15) as resp:
        body = json.loads(resp.read().decode("utf-8"))
        if not body.get("ok"):
            raise RuntimeError(f"Telegram API error: {body}")


def main() -> int:
    parser = argparse.ArgumentParser(description="Send dedicated Pre/Post-Market Telegram report")
    parser.add_argument("--mode", choices=["auto", "morning", "settle", "pre_tw", "post_tw", "pre_us", "post_us"], default="auto")
    parser.add_argument("--force", action="store_true", help="Bypass dedup and freshness guards")
    parser.add_argument("--dry-run", action="store_true", help="Render message and run guards without calling Telegram API")
    args = parser.parse_args()

    now_tw = datetime.now(TZ_TW)
    today_str = now_tw.strftime("%Y-%m-%d")
    event_name = os.environ.get("GITHUB_EVENT_NAME", "").strip()
    gh_schedule = os.environ.get("GITHUB_EVENT_SCHEDULE", "").strip()
    trigger_source = os.environ.get("TRIGGER_SOURCE", "").strip()

    mode = resolve_mode(args.mode, now_tw, gh_schedule)
    is_automated = (event_name == "schedule") or (trigger_source == "external_cron")
    source_tag = trigger_source or event_name or "local"

    # Guard 1: Prevent duplicate sends on the same Taiwan date for automated runs (external cron + backup GH schedule)
    if is_automated and not args.force:
        dispatch_state = load_json(DISPATCH_STATE_PATH)
        prev = (dispatch_state.get("lastSent") or {}).get(mode) or {}
        if prev.get("date") == today_str:
            print(
                f"[TG] Skip duplicate {mode} for {today_str} "
                f"(already sent at {prev.get('sentAt')} via {prev.get('source')})."
            )
            return 0

    # Guard 2: Prevent severely delayed GitHub `on: schedule` runs from firing hours late into the wrong session
    if event_name == "schedule" and not args.force:
        is_fresh, reason = check_freshness_for_schedule(mode, now_tw)
        if not is_fresh:
            print(
                f"[TG] Skip stale GitHub schedule run for {mode} "
                f"(now={now_tw.strftime('%H:%M')} TWT, cron='{gh_schedule}', {reason})."
            )
            return 0

    discord_channel = "div2_us" if mode in ("pre_us", "post_us") else "div2_tw"
    try:
        from notify_discord import get_webhook_url, send_discord_message
    except ImportError:
        sys.path.insert(0, str(Path(__file__).resolve().parent))
        from notify_discord import get_webhook_url, send_discord_message

    has_discord = bool(get_webhook_url(discord_channel))
    token = os.environ.get("TELEGRAM_BOT_TOKEN", "").strip()
    chat_id = os.environ.get("TELEGRAM_CHAT_ID", "").strip()
    if not args.dry_run and not has_discord and (not token or not chat_id):
        print("[NOTIFY] Neither Discord Webhook nor Telegram configured — skipping push gracefully.")
        return 0

    pf = load_json(PORTFOLIO_PATH)
    news = load_json(NEWS_FEED_PATH)

    if mode == "pre_tw":
        msg = build_premarket_message(pf, news, now_tw, is_us=False)
    elif mode == "pre_us":
        msg = build_premarket_message(pf, news, now_tw, is_us=True)
    else:
        msg = build_settle_message(pf, news, now_tw, mode=mode)
        if mode == "post_tw":
            msg = msg.replace("【百萬模擬倉收盤戰報 ＆ 大盤對決】", "【台股盤後獨立結算專報 ＆ 大盤對決】", 1)
        elif mode == "post_us":
            msg = msg.replace("【百萬模擬倉收盤戰報 ＆ 大盤對決】", "【美股盤後暨全日總結算專報】", 1)

    if trigger_source == "external_cron":
        msg = msg.replace("(台灣時間", "(台灣時間 · ⚡準點觸發", 1)

    if args.dry_run:
        target = f"discord:{discord_channel}" if has_discord else "telegram"
        print(f"[NOTIFY-DRY-RUN] mode={mode} target={target} source={source_tag} len={len(msg)}")
        print(msg[:220].replace("\n", " | "))
        return 0

    try:
        if has_discord:
            persona = "news_radar" if mode in ("pre_tw", "pre_us") else "paper_trader"
            send_discord_message(discord_channel, msg, is_html=True, persona=persona)
            save_dispatch_state(mode, now_tw, f"{source_tag}:discord:{discord_channel}:{persona}")
            print(f"[DISCORD] Sent {mode} to {discord_channel} as {persona} ({len(msg)} chars, source={source_tag}).")
            return 0
        send_telegram_message(token, chat_id, msg)
        save_dispatch_state(mode, now_tw, source_tag)
        print(f"[TG] Sent {mode} notification successfully ({len(msg)} chars, source={source_tag}).")
        return 0
    except urllib.error.HTTPError as e:
        err_body = e.read().decode("utf-8", errors="ignore")
        print(f"[NOTIFY] HTTP {e.code} error sending notification: {err_body}", file=sys.stderr)
        return 1
    except Exception as e:
        print(f"[NOTIFY] Failed to send notification: {e}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
