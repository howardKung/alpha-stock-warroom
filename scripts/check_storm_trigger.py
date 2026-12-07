#!/usr/bin/env python3
"""
Zero-Quota Event-Driven Storm & Opportunity Detector (`check_storm_trigger.py`).
Evaluates 6 institutional-grade trigger categories with strict anti-false-positive guards:
  1. Macro Shock        : ^TNX >= 5.00% (with fresh move or >=5.15%), ^VIX >= 25 or +15%, Index crash
  2. Core Bellwether    : NVDA / 2449.TW / 8112.TW single-day drop <= -6%
  3. FX & War Commodity : USD/TWD >= 33.20 (+0.4%) or +0.8%/day, Oil CL=F >= +5%, Gold GC=F >= +2.5%
  4. Portfolio Breach   : >= 3 active-market Boss holdings breaching defenseStop, OR Paper Fund daily <= -2.5%
  5. Black-Swan News    : >= 2 distinct headlines matching war/ban/crisis keywords in fresh news_feed.json
  6. Weekend Liquidity  : BTC-USD 24h drop <= -7% (leading liquidity canary)
  7. Positive Breakout  : >= 3 active-market Boss holdings in trim zone, OR Quantum/Robotics leader healthy breakout (bias <= 12%)

Cooldown Protection (prevents AI quota burn):
  - Global Cooldown     : 24 hours minimum between ANY two auto AI audits
  - Per-Category Lock   : 72 hours per identical category key so flat levels never nag daily

Exit codes / stdout:
  - Prints trigger reason string to stdout if an AI re-audit should fire; prints nothing if calm/cooled-down.
  - `--dry-run` shows all live telemetry & matched categories without updating cooldown state.
"""

import argparse
import json
import re
import sys
import time
import urllib.parse
import urllib.request
from datetime import datetime
from pathlib import Path

try:
    from us_market_clock import TZ_TW, ext_session_label_zh, fetch_dual_quote, get_us_session
except ImportError:
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from us_market_clock import TZ_TW, ext_session_label_zh, fetch_dual_quote, get_us_session

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_STATE_FILE = Path.home() / "alpha-cron" / ".storm_trigger_state.json"

GLOBAL_COOLDOWN_SEC = 24 * 3600      # 24h global guard (max 1 auto AI audit per day)
CATEGORY_COOLDOWN_SEC = 72 * 3600    # 72h per identical category (prevents daily nagging on flat levels)

BLACK_SWAN_PATTERNS = [
    r"開火|空襲|飛彈攻擊|飛彈襲擊|宣戰|軍事衝突升級|封鎖海峽|台海衝突",
    r"股市熔斷|緊急升息|銀行倒閉|金融危機|流動性危機|債務違約",
    r"晶片禁令|全面關稅|擴大出口管制|半導體封鎖",
    r"\b(missile strike|airstrike|circuit breaker|emergency rate hike|bank run|export ban)\b",
]
BLACK_SWAN_RE = re.compile("|".join(BLACK_SWAN_PATTERNS), re.IGNORECASE)

# Quantum & Physical AI Robotics healthy-breakout radar (symbol, name, breakout_price, market)
THEME_BREAKOUT_WATCH = [
    ("QTUM", "QTUM量子ETF", 139.0, "US"),
    ("2049.TW", "2049上銀", 315.0, "TW"),
    ("2395.TW", "2395研華", 650.0, "TW"),
    ("ISRG", "ISRG直覺手術", 433.0, "US"),
    ("SYM", "SYM倉儲機器人", 45.6, "US"),
]


def fetch_quote_and_ma20(symbol: str) -> dict | None:
    url = f"https://query1.finance.yahoo.com/v8/finance/chart/{urllib.parse.quote(symbol)}?range=2mo&interval=1d"
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    try:
        with urllib.request.urlopen(req, timeout=8) as r:
            d = json.loads(r.read().decode("utf-8"))
        res = d["chart"]["result"][0]
        meta = res.get("meta", {})
        closes = [float(c) for c in ((res.get("indicators", {}).get("quote", [{}])[0].get("close")) or []) if c is not None]
        px = float(meta.get("regularMarketPrice") or (closes[-1] if closes else 0))
        if px <= 0:
            return None
        # NOTE: For range=2mo, Yahoo's `chartPreviousClose` is 2 months ago!
        # Always use `closes[-2]` (previous trading day close) for accurate 1-day % change.
        prev = float(closes[-2]) if len(closes) >= 2 else float(meta.get("previousClose") or px)
        chg = ((px - prev) / prev * 100.0) if prev > 0 else 0.0
        ma20 = (sum(closes[-20:]) / min(20, len(closes))) if closes else px
        bias20 = ((px - ma20) / ma20 * 100.0) if ma20 > 0 else 0.0
        return {"price": round(px, 2), "chg": round(chg, 2), "ma20": round(ma20, 2), "bias20": round(bias20, 2)}
    except Exception:
        return None


def load_json_safe(path: Path) -> dict:
    if not path.exists():
        return {}
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return {}


def get_active_market(now_tw: datetime) -> str:
    wd = now_tw.weekday()  # 0=Mon .. 6=Sun
    hm = now_tw.hour * 60 + now_tw.minute
    if 0 <= wd <= 4 and (540 <= hm <= 830):
        return "TW"
    us_sess = get_us_session(now_tw)
    if us_sess == "REGULAR":
        return "US"
    if us_sess in ("PRE", "POST", "OVERNIGHT"):
        return "US_EXT"
    if us_sess == "WEEKEND":
        return "WEEKEND"
    return "OFF"


def is_near_scheduled_reaudit(now_tw: datetime) -> bool:
    """True during the 12h lead-up to Wed/Sun 20:05 scheduled AI re-audit (08:00~20:15 TWT)."""
    hm = now_tw.hour * 60 + now_tw.minute
    return now_tw.weekday() in (2, 6) and (8 * 60 <= hm <= 20 * 60 + 15)


CATASTROPHIC_CATEGORIES = ("NEWS_BLACKSWAN", "INDEX_SPX", "INDEX_SOX", "INDEX_TWII", "CRYPTO_BTC")


def evaluate_all_conditions(now_tw: datetime, ignore_age: bool = False) -> tuple[list[tuple[str, str]], dict]:
    """Returns ([(category_key, description), ...], telemetry_dict)."""
    active_mkt = get_active_market(now_tw)
    us_sess = get_us_session(now_tw)
    is_weekend = active_mkt == "WEEKEND"
    hits: list[tuple[str, str]] = []
    tele: dict = {"activeMarket": active_mkt, "usSession": us_sess, "suppressedPreScheduled": False, "quotes": {}, "extQuotes": {}}

    def get_q(sym: str) -> dict | None:
        if sym not in tele["quotes"]:
            tele["quotes"][sym] = fetch_quote_and_ma20(sym)
        return tele["quotes"][sym]

    # When traditional equity markets are closed all weekend, evaluate ONLY 24/7 BTC & Black-Swan News!
    if not is_weekend:
        # 1. Macro Shock (TNX / VIX / Indices)
        tnx = get_q("^TNX")
        if tnx and ((tnx["price"] >= 5.00 and tnx["chg"] >= 0.8) or tnx["price"] >= 5.15):
            hits.append(("MACRO_TNX", f"美債10Y破5%殺估值({tnx['price']}%, {tnx['chg']:+.1f}%)"))

        vix = get_q("^VIX")
        if vix and (vix["price"] >= 25.0 or vix["chg"] >= 15.0):
            hits.append(("MACRO_VIX", f"VIX恐慌飆升({vix['price']}, {vix['chg']:+.1f}%)"))

        if active_mkt in ("US", "US_EXT", "OFF"):
            spx = get_q("^GSPC")
            if spx and spx["chg"] <= -2.2:
                hits.append(("INDEX_SPX", f"S&P500重挫({spx['chg']:+.1f}%)"))
            sox = get_q("^SOX")
            if sox and sox["chg"] <= -4.0:
                hits.append(("INDEX_SOX", f"費半暴跌({sox['chg']:+.1f}%)"))

        if active_mkt == "TW":
            twii = get_q("^TWII")
            if twii and twii["chg"] <= -2.5:
                hits.append(("INDEX_TWII", f"台股加權急殺({twii['chg']:+.1f}%)"))

        # 2. Core Bellwether Shock (only check active market bellwethers)
        bellwethers = [("2449.TW", "2449京元電"), ("8112.TW", "8112至上")] if active_mkt == "TW" else (
            [("NVDA", "NVDA")] if active_mkt == "US" else []
        )
        for sym, label in bellwethers:
            q = get_q(sym)
            if q and q["chg"] <= -6.0:
                hits.append((f"CORE_{sym}", f"核心股{label}急殺({q['price']}, {q['chg']:+.1f}%)"))

        # 3. FX & War Commodity Black Swan
        fx = get_q("TWD=X")
        if fx and ((fx["price"] >= 33.20 and fx["chg"] >= 0.35) or fx["chg"] >= 0.8):
            hits.append(("FX_TWD", f"台幣急貶外資撤出風險({fx['price']}, {fx['chg']:+.2f}%)"))

        oil = get_q("CL=F")
        if oil and oil["chg"] >= 5.0:
            hits.append(("WAR_OIL", f"國際原油暴漲({oil['price']}, {oil['chg']:+.1f}%)"))

        gold = get_q("GC=F")
        if gold and gold["chg"] >= 2.5:
            hits.append(("WAR_GOLD", f"避險黃金大漲({gold['price']}, {gold['chg']:+.1f}%)"))

    # 4. Weekend / 24-7 Crypto Liquidity Canary (BTC <= -7%)
    btc = get_q("BTC-USD")
    if btc and btc["chg"] <= -7.0:
        hits.append(("CRYPTO_BTC", f"BTC流動性閃崩({btc['price']:,.0f}, {btc['chg']:+.1f}%)"))

    # 5. Portfolio Group Breach & Positive Trim Zone (from fresh intraday_pulse.json <= 3h old)
    pulse = load_json_safe(ROOT / "intraday_pulse.json")
    updated_ms = int(pulse.get("updatedEpochMs") or 0)
    age_sec = (time.time() - updated_ms / 1000.0) if updated_ms > 0 else 999999
    tele["pulseAgeSec"] = int(age_sec)

    if not is_weekend and age_sec <= 3 * 3600 and active_mkt in ("TW", "US"):
        adv_list = (pulse.get("bossWatchAdvices") if active_mkt == "TW" else pulse.get("bossUsWatchAdvices")) or []
        breached = [
            b["code"] for b in adv_list
            if float(b.get("defenseStop") or 0) > 0 and float(b.get("intradayPrice") or 0) <= float(b["defenseStop"])
        ]
        if len(breached) >= 3:
            hits.append((f"GROUP_BREACH_{active_mkt}", f"{active_mkt}持股群體破防({len(breached)}檔: {','.join(breached[:4])})"))

        in_trim = [
            b["code"] for b in adv_list
            if float(b.get("resistanceOrTrim") or 0) > 0
            and float(b.get("intradayPrice") or 0) >= float(b["resistanceOrTrim"]) * 0.985
        ]
        if len(in_trim) >= 3:
            hits.append((f"GROUP_TRIM_{active_mkt}", f"正向減碼鎖利機會({len(in_trim)}檔達標: {','.join(in_trim[:4])})"))

    # Paper Fund single-day drawdown <= -2.5%
    pf = load_json_safe(ROOT / "portfolio.json")
    latest_rep = (pf.get("dailyReports") or [{}])[0]
    if not is_weekend and latest_rep.get("date") == now_tw.strftime("%Y-%m-%d") and float(latest_rep.get("dailyChangePct") or 0) <= -2.5:
        hits.append(("PAPER_DD", f"模擬倉單日回撤超標({float(latest_rep['dailyChangePct']):+.2f}%)"))

    # 6. Black-Swan News Keyword Radar (require >= 2 distinct headlines in fresh news_feed.json)
    news = load_json_safe(ROOT / "news_feed.json")
    sec = news.get("sections") or {}
    matched_titles = []
    for bucket in ("globalMacroTariff", "marketAndAi", "twTrendingCrypto"):
        for it in (sec.get(bucket) or []):
            t = str(it.get("title") or "").strip()
            if t and t not in matched_titles and BLACK_SWAN_RE.search(t):
                matched_titles.append(t)
    tele["blackSwanHeadlines"] = len(matched_titles)
    if len(matched_titles) >= 2:
        hits.append(("NEWS_BLACKSWAN", f"重大黑天鵝新聞共振({len(matched_titles)}則: {matched_titles[0][:24]}...)"))

    # 7. Positive Theme Breakout Radar (Quantum / Physical AI Robotics, anti-FOMO bias <= 12%)
    if not is_weekend:
        breakouts = []
        for sym, label, trig_px, mkt in THEME_BREAKOUT_WATCH:
            if active_mkt in ("TW", "US") and mkt != active_mkt:
                continue
            q = get_q(sym)
            if q and q["price"] >= trig_px and q["chg"] >= 2.5 and q["bias20"] <= 12.0:
                breakouts.append(f"{label}@{q['price']}(+{q['chg']}%,乖離+{q['bias20']}%)")
        if breakouts:
            hits.append((f"THEME_BREAKOUT_{active_mkt}", f"量子/機器人健康突破({', '.join(breakouts[:2])})"))

    # 8. US Extended / Overnight High-Threshold Shock Guard (NVDA / QQQ)
    if (us_sess in ("PRE", "POST", "OVERNIGHT") and not is_weekend) or ignore_age:
        now_epoch = int(time.time())
        for ext_sym, base_thresh, qqq_thresh in (("NVDA", -6.0, None), ("QQQ", None, -2.5)):
            dq = fetch_dual_quote(ext_sym)
            tele["extQuotes"][ext_sym] = dq
            if not dq:
                continue
            ext_px = dq.get("extPrice")
            ext_chg = dq.get("extChangePct")
            ext_sess = dq.get("extSession")
            ext_epoch = dq.get("extEpoch")
            if ext_px is None or ext_chg is None or not ext_sess:
                continue
            if not ignore_age and (not ext_epoch or (now_epoch - int(ext_epoch)) > 10 * 3600):
                continue
            ext_chg_f = float(ext_chg)
            sess_zh = ext_session_label_zh(ext_sess)
            if ext_sym == "NVDA":
                has_catalyst = tele.get("blackSwanHeadlines", 0) >= 1 or float(dq.get("dayChangePct") or 0.0) <= -5.0
                if ext_chg_f <= base_thresh or (ext_chg_f <= -3.5 and has_catalyst):
                    hits.append((f"EXT_{ext_sym}", f"NVDA{sess_zh}重挫({ext_px}, {ext_chg_f:+.1f}%)"))
            elif ext_sym == "QQQ" and qqq_thresh is not None and ext_chg_f <= qqq_thresh:
                hits.append((f"EXT_{ext_sym}", f"QQQ{sess_zh}急殺({ext_px}, {ext_chg_f:+.1f}%)"))

    # Suppress non-catastrophic alerts within 12h before scheduled Wed/Sun 20:05 AI re-audit
    if is_near_scheduled_reaudit(now_tw) and not ignore_age:
        non_cat = [h for h in hits if h[0] not in CATASTROPHIC_CATEGORIES]
        if non_cat:
            tele["suppressedPreScheduled"] = True
        hits = [h for h in hits if h[0] in CATASTROPHIC_CATEGORIES]

    return hits, tele


def main() -> int:
    parser = argparse.ArgumentParser(description="0-Quota Storm & Opportunity Trigger Detector")
    parser.add_argument("--state-file", default=str(DEFAULT_STATE_FILE))
    parser.add_argument("--dry-run", action="store_true", help="Print diagnostic summary without updating cooldown state")
    parser.add_argument("--ignore-age", action="store_true", help="Include extended/overnight bars regardless of weekend age (dry-run diagnostics)")
    args = parser.parse_args()

    now_tw = datetime.now(TZ_TW)
    now_epoch = int(time.time())
    state_path = Path(args.state_file)
    state = load_json_safe(state_path)
    last_global = int(state.get("lastGlobalEpoch") or 0)
    cat_epochs: dict = state.get("categoryEpochs") or {}

    hits, tele = evaluate_all_conditions(now_tw, ignore_age=args.ignore_age)

    if args.dry_run:
        print(f"[DRY-RUN] now={now_tw.strftime('%Y-%m-%d %H:%M TWT')} activeMarket={tele['activeMarket']} usSession={tele.get('usSession')} pulseAge={tele.get('pulseAgeSec')}s newsBlackSwan={tele.get('blackSwanHeadlines')}")
        for k, v in tele["quotes"].items():
            if v:
                print(f"  quote {k:8s}: {v['price']} ({v['chg']:+.2f}%, 20MA_bias={v['bias20']:+.1f}%)")
        for k, v in (tele.get("extQuotes") or {}).items():
            if v and v.get("extPrice") is not None:
                print(f"  ext   {k:8s}: reg={v['price']} ({v['dayChangePct']:+.2f}%) -> {v['extSession']} {v['extPrice']} ({v['extChangePct']:+.2f}%, {v.get('extTimeEt')})")
        if hits:
            print("  MATCHED:", " | ".join(f"[{k}] {d}" for k, d in hits))
        else:
            print("  MATCHED: NONE (calm)")
        return 0

    # Global 24h cooldown check
    if now_epoch - last_global < GLOBAL_COOLDOWN_SEC:
        return 0

    # Per-category 72h dedup check (prevents repeating flat level triggers daily)
    fresh_hits = [
        (k, d) for k, d in hits
        if (now_epoch - int(cat_epochs.get(k) or 0)) >= CATEGORY_COOLDOWN_SEC
    ]
    if not fresh_hits:
        return 0

    # Record cooldown state & emit trigger reason to stdout
    state["lastGlobalEpoch"] = now_epoch
    state["lastTriggeredAt"] = now_tw.strftime("%Y-%m-%d %H:%M:%S TWT")
    for k, _ in fresh_hits:
        cat_epochs[k] = now_epoch
    state["categoryEpochs"] = cat_epochs
    state_path.parent.mkdir(parents=True, exist_ok=True)
    state_path.write_text(json.dumps(state, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    print(" | ".join(d for _, d in fresh_hits))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
