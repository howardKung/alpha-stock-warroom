#!/usr/bin/env python3
"""
DST-Aware US 23/5 Market Clock & Dual-Track Quote Helper (`us_market_clock.py`).
Uses Python 3.12 stdlib only (0 cost, 0 AI quota).

Guarantees strict separation between:
1. Official Regular Session prices (`regularMarketPrice` + regular-session `dayHigh`/`dayLow`)
   used for Paper Fund order matching, stop-loss, and NAV settlement.
2. Extended / Pre / Post / 23-5 Overnight quotes (`includePrePost=true`)
   used strictly for alerts, tactical visibility, and high-threshold shock guards.
"""

from __future__ import annotations

import json
import urllib.parse
import urllib.request
from datetime import datetime
from zoneinfo import ZoneInfo

TZ_TW = ZoneInfo("Asia/Taipei")
TZ_ET = ZoneInfo("America/New_York")


def _to_et(dt: datetime) -> datetime:
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=TZ_TW)
    return dt.astimezone(TZ_ET)


def is_us_symbol(sym: str) -> bool:
    s = str(sym or "").strip().upper()
    if not s:
        return False
    if s.endswith(".TW") or s.endswith(".TWO"):
        return False
    if s.startswith("^") or "=" in s or "-USD" in s:
        return False
    return True


def get_us_session(dt: datetime) -> str:
    """
    Classify US 23/5 market session using America/New_York (auto EST/EDT):
    - WEEKEND     : Fri >= 20:00 ET, Sat all day, Sun < 21:00 ET
    - MAINTENANCE : Mon-Thu 20:00~20:59 ET (daily 1h clearing pause)
    - OVERNIGHT   : Sun >= 21:00 ET, Mon-Thu >= 21:00 ET, Mon-Fri 00:00~03:59 ET
    - PRE         : Mon-Fri 04:00~09:29 ET
    - REGULAR     : Mon-Fri 09:30~15:59 ET
    - POST        : Mon-Fri 16:00~19:59 ET
    """
    et = _to_et(dt)
    wd = et.weekday()  # 0=Mon .. 6=Sun
    hm = et.hour * 60 + et.minute

    if (wd == 4 and hm >= 1200) or wd == 5 or (wd == 6 and hm < 1260):
        return "WEEKEND"
    if 0 <= wd <= 3 and 1200 <= hm < 1260:
        return "MAINTENANCE"
    if (wd == 6 and hm >= 1260) or (0 <= wd <= 3 and hm >= 1260) or (0 <= wd <= 4 and hm < 240):
        return "OVERNIGHT"
    if 0 <= wd <= 4 and 240 <= hm < 570:
        return "PRE"
    if 0 <= wd <= 4 and 570 <= hm < 960:
        return "REGULAR"
    return "POST"


def is_us_regular_open(dt: datetime) -> tuple[bool, bool]:
    """
    Returns (is_open, is_preclose_decision_window) strictly for US Regular Session
    (Mon-Fri 09:30~16:00 ET, auto-DST; pre-close decision window 15:30~16:00 ET).
    """
    et = _to_et(dt)
    wd = et.weekday()
    hm = et.hour * 60 + et.minute
    if 0 <= wd <= 4 and 570 <= hm <= 960:
        return True, (930 <= hm <= 960)
    return False, False


def classify_et_timestamp(epoch_sec: int) -> tuple[str, str]:
    """Convert UTC epoch seconds to ET session ('PRE'|'REGULAR'|'POST'|'OVERNIGHT') and HH:MM ET."""
    et = datetime.fromtimestamp(int(epoch_sec), tz=TZ_ET)
    hm = et.hour * 60 + et.minute
    if 570 <= hm < 960:
        sess = "REGULAR"
    elif 240 <= hm < 570:
        sess = "PRE"
    elif 960 <= hm < 1200:
        sess = "POST"
    else:
        sess = "OVERNIGHT"
    return sess, et.strftime("%H:%M ET")


def fetch_dual_quote(symbol: str, timeout: int = 10) -> dict | None:
    """
    Fetch Yahoo Finance 1d/5m chart with `includePrePost=true` and return
    strictly separated regular-session metrics (`price`, `dayHigh`, `dayLow`, `dayChangePct`)
    plus optional extended-hours snapshot (`extPrice`, `extChangePct`, `extSession`, `extTimeEt`, `extEpoch`).
    """
    url = f"https://query1.finance.yahoo.com/v8/finance/chart/{urllib.parse.quote(symbol)}?range=1d&interval=5m&includePrePost=true"
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            d = json.loads(r.read().decode("utf-8"))
        res = d["chart"]["result"][0]
        meta = res.get("meta", {})
        timestamps = res.get("timestamp") or []
        q = (res.get("indicators") or {}).get("quote", [{}])[0]
        highs_raw = q.get("high") or []
        lows_raw = q.get("low") or []
        closes_raw = q.get("close") or []

        reg_period = (meta.get("currentTradingPeriod") or {}).get("regular") or {}
        reg_start = int(reg_period.get("start") or 0)
        reg_end = int(reg_period.get("end") or 0)
        reg_time = int(meta.get("regularMarketTime") or 0)

        reg_px = float(meta.get("regularMarketPrice") or 0)
        if reg_px <= 0:
            if reg_start > 0 and reg_end > 0 and timestamps:
                reg_closes = [
                    float(c)
                    for t, c in zip(timestamps, closes_raw)
                    if c is not None and reg_start <= int(t) <= reg_end
                ]
            else:
                reg_closes = [float(c) for c in closes_raw if c is not None]
            if reg_closes:
                reg_px = reg_closes[-1]
        if reg_px <= 0:
            return None

        prev_close = meta.get("previousClose") or meta.get("chartPreviousClose")
        prev = float(prev_close) if prev_close else reg_px

        if reg_start > 0 and reg_end > 0 and timestamps:
            reg_highs = [
                float(h)
                for t, h in zip(timestamps, highs_raw)
                if h is not None and reg_start <= int(t) <= reg_end
            ]
            reg_lows = [
                float(low_v)
                for t, low_v in zip(timestamps, lows_raw)
                if low_v is not None and reg_start <= int(t) <= reg_end
            ]
        else:
            reg_highs = [float(h) for h in highs_raw if h is not None]
            reg_lows = [float(low_v) for low_v in lows_raw if low_v is not None]

        recent_high = max(reg_highs) if reg_highs else float(meta.get("regularMarketDayHigh") or reg_px)
        recent_low = min(reg_lows) if reg_lows else float(meta.get("regularMarketDayLow") or reg_px)

        chg_pct = round(((reg_px - prev) / prev) * 100, 2) if prev else 0.0
        upper_wick_pct = round(((recent_high - reg_px) / reg_px) * 100, 2) if recent_high > reg_px else 0.0

        ext_px = None
        ext_chg = None
        ext_sess = None
        ext_time_et = None
        ext_epoch = None

        if is_us_symbol(symbol) and timestamps and closes_raw:
            valid_closes = [
                (int(t), float(c))
                for t, c in zip(timestamps, closes_raw)
                if c is not None and float(c) > 0
            ]
            if valid_closes:
                last_t, last_c = valid_closes[-1]
                outside_regular = (
                    (reg_start > 0 and last_t < reg_start)
                    or (reg_end > 0 and last_t > reg_end)
                    or (reg_time > 0 and last_t > reg_time + 60)
                )
                if outside_regular:
                    sess, et_hm_str = classify_et_timestamp(last_t)
                    if sess != "REGULAR":
                        ext_px = round(last_c, 2)
                        ext_chg = round(((ext_px - reg_px) / reg_px) * 100, 2) if reg_px > 0 else 0.0
                        ext_sess = sess
                        ext_time_et = et_hm_str
                        ext_epoch = last_t

        return {
            "symbol": symbol,
            "price": round(reg_px, 2),
            "prevClose": round(prev, 2),
            "dayHigh": round(float(recent_high), 2),
            "dayLow": round(float(recent_low), 2),
            "dayChangePct": chg_pct,
            "upperWickPct": upper_wick_pct,
            "extPrice": ext_px,
            "extChangePct": ext_chg,
            "extSession": ext_sess,
            "extTimeEt": ext_time_et,
            "extEpoch": ext_epoch,
        }
    except Exception:
        return None


def ext_session_label_zh(sess: str | None) -> str:
    return {"PRE": "盤前", "POST": "盤後", "OVERNIGHT": "夜盤"}.get(sess or "", "")


def format_ext_badge(q: dict | None, min_abs_pct: float = 0.3) -> str:
    if not q:
        return ""
    ext_px = q.get("extPrice")
    ext_sess = q.get("extSession")
    ext_chg = q.get("extChangePct")
    if ext_px is None or not ext_sess or ext_chg is None:
        return ""
    if abs(float(ext_chg)) < min_abs_pct:
        return ""
    label = ext_session_label_zh(ext_sess)
    return f"｜{label} ${float(ext_px):.2f} ({float(ext_chg):+.1f}%)"


if __name__ == "__main__":
    for test_sym in ("NVDA", "QQQ", "TSM", "2330.TW"):
        res = fetch_dual_quote(test_sym)
        print(test_sym, "->", res)
