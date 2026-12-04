#!/usr/bin/env python3
"""
Dedicated Macro / Global Intel Digest (`send_intel_digest.py`) -> Discord `DISCORD_WEBHOOK_INTEL`.
Strictly filters `news_feed.json` to ONLY 4 high-signal buckets (explicitly excluding individual stock news!):
  1. 🇹🇼 台灣時事
  2. 🌍 國際戰爭與地緣重大事件
  3. 🛠️ AI 工具與前沿趨勢
  4. 🪙 加密貨幣 ＆ 重大總經財經事件（不含個股消息）
"""

import argparse
import html
import json
import os
import re
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
NEWS_FEED_PATH = ROOT / "news_feed.json"
DISPATCH_STATE_PATH = ROOT / "tg_dispatch_state.json"
WARROOM_NEWS_URL = "https://howardkung.github.io/alpha-stock-warroom/?tab=news"
TZ_TW = timezone(timedelta(hours=8))

CRYPTO_KW = (
    "比特幣", "以太幣", "加密", "幣圈", "穩定幣", "區塊鏈", "虛擬貨幣",
    "btc", "bitcoin", "eth", "ethereum", "solana", "crypto", "usdt", "usdc", "binance",
)
WAR_GEO_KW = (
    "戰爭", "開火", "空襲", "飛彈", "停火", "軍事", "衝突", "中東", "俄烏", "以伊",
    "台海", "制裁", "關稅", "貿易戰", "地緣", "外交", "北約", "美中", "伊朗", "烏克蘭",
    "war", "strike", "missile", "ceasefire", "conflict", "tariff", "sanction", "geopolitic", "nato", "iran", "ukraine",
)
MAJOR_FINANCE_KW = (
    "聯準會", "fed", "降息", "升息", "利率", "通膨", "cpi", "pce", "非農", "央行",
    "gdp", "衰退", "美債", "殖利率", "油價", "黃金", "匯率", "美元", "台幣", "關稅",
    "崩跌", "熔斷", "金融危機", "財政", "inflation", "interest rate", "treasury", "oil", "gold", "recession",
)
SINGLE_STOCK_RE = re.compile(
    r"(\b\d{4}\b|\b(NVDA|TSLA|AAPL|MSFT|META|AMZN|GOOG|PLTR|AMD|AVGO|MU|QCOM|MRVL|SMCI|INTC|ARM)\b|"
    r"台積電|鴻海|聯發科|廣達|緯創|華碩|長榮|陽明|欣興|京元電|華東|華泰|至上|世芯|奇鋐|群聯|財報|法說|目標價|EPS|營收創|漲停|跌停|除息)",
    re.IGNORECASE,
)


def load_json(path: Path) -> dict:
    if not path.exists():
        return {}
    return json.loads(path.read_text(encoding="utf-8"))


def is_single_stock_noise(title: str) -> bool:
    return bool(SINGLE_STOCK_RE.search(title or ""))


def has_any(text: str, keywords: tuple[str, ...]) -> bool:
    low = (text or "").lower()
    return any(k in low for k in keywords)


def fmt_item(it: dict) -> str:
    title = html.escape(str(it.get("title", "")).strip())
    src = html.escape(str(it.get("source", "來源")).strip())
    url = html.escape(str(it.get("url", "")).strip())
    src_link = f'<a href="{url}">{src} ↗</a>' if url else src
    return f"• {title} ［{src_link}］"


def build_intel_message(news: dict, now_tw: datetime, slot: str) -> str:
    sec = news.get("sections") or {}
    tw_crypto_raw = sec.get("twTrendingCrypto") or []
    macro_raw = sec.get("globalMacroTariff") or []
    ai_raw = sec.get("aiToolsCashflow") or []
    market_raw = sec.get("marketAndAi") or []

    # 1. 🇹🇼 台灣時事（排除加密、排除個股）
    tw_news = [
        it for it in tw_crypto_raw
        if not has_any(it.get("title", ""), CRYPTO_KW) and not is_single_stock_noise(it.get("title", ""))
    ][:3]

    # 2. 🌍 國際戰爭與地緣重大事件（優先戰爭／衝突／制裁，排除個股）
    war_first = [it for it in macro_raw if has_any(it.get("title", ""), WAR_GEO_KW) and not is_single_stock_noise(it.get("title", ""))]
    macro_rest = [it for it in macro_raw if it not in war_first and not is_single_stock_noise(it.get("title", ""))]
    geo_war_news = (war_first + macro_rest)[:3]

    # 3. 🛠️ AI 工具與前沿趨勢（排除純個股股價新聞）
    ai_tools_news = [it for it in ai_raw if not is_single_stock_noise(it.get("title", ""))][:3]

    # 4. 🪙 加密貨幣 ＆ 重大總經財經（不含個股）
    crypto_items = (sec.get("cryptoIntel") or []) or [it for it in tw_crypto_raw if has_any(it.get("title", ""), CRYPTO_KW)]
    major_fin_pool = [
        it for it in (macro_raw + market_raw)
        if it not in geo_war_news
        and has_any(it.get("title", ""), MAJOR_FINANCE_KW)
        and not is_single_stock_noise(it.get("title", ""))
    ]
    seen_titles = set()
    crypto_major_fin = []
    for it in (crypto_items[:2] + major_fin_pool):
        t = it.get("title", "")
        if t and t not in seen_titles:
            seen_titles.add(t)
            crypto_major_fin.append(it)
        if len(crypto_major_fin) >= 3:
            break

    slot_label = "晨間情報早報" if slot == "am" else "晚間全球情報快報"
    lines = [
        f"🌍 <b>【全球重大情報站｜{slot_label}】</b>",
        f"🕒 <code>{now_tw.strftime('%Y-%m-%d %H:%M')} (台灣時間 · 已過濾個股雜訊)</code>",
    ]

    if tw_news:
        lines.extend(["", "<b>🇹🇼 台灣時事焦點</b>", *[fmt_item(x) for x in tw_news]])
    if geo_war_news:
        lines.extend(["", "<b>🌍 國際戰爭與地緣重大事件</b>", *[fmt_item(x) for x in geo_war_news]])
    if ai_tools_news:
        lines.extend(["", "<b>🛠️ AI 工具與前沿趨勢</b>", *[fmt_item(x) for x in ai_tools_news]])
    if crypto_major_fin:
        lines.extend(["", "<b>🪙 加密貨幣 ＆ 重大財經事件</b>", *[fmt_item(x) for x in crypto_major_fin]])

    lines.extend(["", f'🔗 <a href="{WARROOM_NEWS_URL}">開啟完整情報站與社群雷達 ↗</a>'])
    return "\n".join(lines)


def main() -> int:
    parser = argparse.ArgumentParser(description="Send filtered Global Intel Digest to Discord")
    parser.add_argument("--slot", choices=["auto", "am", "pm"], default="auto")
    parser.add_argument("--force", action="store_true")
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()

    now_tw = datetime.now(TZ_TW)
    today_str = now_tw.strftime("%Y-%m-%d")
    slot = args.slot if args.slot in ("am", "pm") else ("am" if now_tw.hour < 14 else "pm")
    dedup_key = f"intel_{slot}"

    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from notify_discord import get_webhook_url, send_discord_message

    if not args.dry_run and not get_webhook_url("intel"):
        print("[INTEL] DISCORD_WEBHOOK_INTEL not configured — skipping.")
        return 0

    if not args.force and not args.dry_run:
        state = load_json(DISPATCH_STATE_PATH)
        prev = (state.get("lastSent") or {}).get(dedup_key) or {}
        if prev.get("date") == today_str:
            print(f"[INTEL] Skip duplicate {dedup_key} for {today_str}.")
            return 0

    news = load_json(NEWS_FEED_PATH)
    msg = build_intel_message(news, now_tw, slot)

    if args.dry_run:
        print(f"[INTEL-DRY-RUN] slot={slot} len={len(msg)}")
        print(msg)
        return 0

    send_discord_message("intel", msg, is_html=True, persona="intel_director")
    state = load_json(DISPATCH_STATE_PATH)
    state.setdefault("lastSent", {})[dedup_key] = {
        "date": today_str,
        "sentAt": now_tw.strftime("%Y-%m-%d %H:%M:%S (台灣時間)"),
        "source": "discord:intel:intel_director",
    }
    state["updatedAt"] = now_tw.strftime("%Y-%m-%d %H:%M:%S (台灣時間)")
    DISPATCH_STATE_PATH.write_text(json.dumps(state, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"[INTEL] Sent {dedup_key} to Discord intel channel ({len(msg)} chars).")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
