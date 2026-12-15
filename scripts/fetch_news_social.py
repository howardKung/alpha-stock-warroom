#!/usr/bin/env python3
"""
Zero-Cost Multi-Source News & Social Intelligence Engine (`fetch_news_social.py`).
Every single news item, social post, and executive takeaway includes:
- Real publisher `source` (unwrapped from Bing/Google RSS + domain mapping, never generic placeholders)
- Clean direct `url` (unwrapping Bing `apiclick.aspx` redirect wrappers)
"""

import html
import json
import re
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from datetime import datetime, timezone, timedelta
from pathlib import Path

TZ_TW = timezone(timedelta(hours=8))
ROOT = Path(__file__).resolve().parent.parent
OUT_JSON = ROOT / "news_feed.json"
IDEA_COPY = Path("/home/antigravity/idea-team/stock-division/data/news_feed_latest.json")

UA = "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36"

DOMAIN_SOURCE_MAP = [
    ("money.udn.com", "經濟日報"),
    ("udn.com", "聯合新聞網"),
    ("ctee.com.tw", "工商時報"),
    ("chinatimes.com", "中時新聞網"),
    ("tw.stock.yahoo.com", "Yahoo奇摩股市"),
    ("yahoo.com", "Yahoo奇摩財經"),
    ("cnyes.com", "鉅亨網"),
    ("cna.com.tw", "中央社 CNA"),
    ("ec.ltn.com.tw", "自由財經"),
    ("ltn.com.tw", "自由時報"),
    ("technews.tw", "科技新報 TechNews"),
    ("ithome.com.tw", "iThome"),
    ("bnext.com.tw", "數位時代"),
    ("inside.com.tw", "INSIDE 硬塞"),
    ("moneydj.com", "MoneyDJ理財網"),
    ("wealth.com.tw", "財訊"),
    ("businessweekly.com.tw", "商業周刊"),
    ("cw.com.tw", "天下雜誌"),
    ("ettoday.net", "ETtoday財經雲"),
    ("newtalk.tw", "Newtalk新聞"),
    ("storm.mg", "風傳媒"),
    ("setn.com", "三立新聞網"),
    ("tvbs.com.tw", "TVBS新聞網"),
    ("msn.com", "MSN 財經"),
    ("reuters.com", "Reuters 路透社"),
    ("bloomberg.com", "Bloomberg 彭博"),
    ("wsj.com", "WSJ 華爾街日報"),
    ("cnbc.com", "CNBC"),
]

BULL_WORDS = ["漲停", "噴", "創高", "大漲", "買超", "利多", "看好", "軋空", "突破", "史高", "大爆買", "翻多", "強彈"]
BEAR_WORDS = ["跌停", "崩", "大跌", "賣超", "利空", "逃命", "腰斬", "套牢", "破底", "跳水", "斷頭", "恐慌", "空頭"]
PORTFOLIO_KEYWORDS = [
    ("3661.TW", ["世芯", "3661"]),
    ("3017.TW", ["奇鋐", "3017"]),
    ("8299.TWO", ["群聯", "8299"]),
    ("0050.TW", ["0050", "台灣50", "台積電", "2330"]),
    ("META", ["Meta", "META", "祖克柏"]),
    ("TLT", ["美債", "殖利率", "聯準會", "Fed", "降息", "升息", "通膨"]),
    ("PLTR", ["Palantir", "PLTR"]),
    ("1560.TW", ["中砂", "1560"]),
    ("3711.TW", ["日月光", "3711"]),
    ("3665.TW", ["貿聯", "3665"]),
    ("2454.TW", ["聯發科", "2454"]),
    # 大 Boss 常態追蹤台股 10 檔
    ("00991A.TW", ["00991A", "復華未來50", "未來50"]),
    ("1527.TW", ["鑽全", "1527"]),
    ("2329.TW", ["華泰", "2329"]),
    ("2420.TW", ["新巨", "2420"]),
    ("2428.TW", ["興勤", "2428"]),
    ("2449.TW", ["京元電", "京元電子", "2449"]),
    ("3037.TW", ["欣興", "3037"]),
    ("8110.TW", ["華東", "8110"]),
    ("8112.TW", ["至上", "8112"]),
    ("8422.TW", ["可寧衛", "8422"]),
]

SURGE_TRIGGER_WORDS = ["漲停", "亮燈", "噴出", "強攻", "逆勢", "暴衝", "點火", "飆漲", "創高", "大漲", "爆量", "題材發威", "漲價潮"]

# 14 大跨市場主流與新興題材自動偵測詞庫（0 AI 額度，每日 4 次自動掃描新聞＋PTT＋Reddit）
THEME_SURGE_CATALOG = [
    ("pqc_ai_cybersecurity", "🛡️ 後量子密碼(PQC)＆AI資安", ["後量子", "PQC", "資安", "網攻", "駭客", "力旺", "3529", "億而得", "6423", "資通", "2471", "中華資安", "7765", "資拓宏宇", "安碁", "關貿", "訊連", "CrowdStrike", "Palo Alto", "cybersecurity", "post-quantum"]),
    ("leo_satellite_space_ai", "🛰️ 低軌衛星＆太空AI運算", ["低軌衛星", "太空法", "SpaceX", "Starmind", "Starlink", "星艦", "昇達科", "3491", "穩懋", "3105", "啟碁", "6285", "華通", "2313", "Rocket Lab", "RKLB", "ASTS", "satellite"]),
    ("drone_defense_supply_chain", "✈️ 無人機＆國防軍工", ["無人機", "軍工", "航太", "雷虎", "8033", "亞航", "2630", "正達", "3149", "漢翔", "2634", "中光電", "國防", "教召", "AVAV", "Kratos", "drone", "defense"]),
    ("silicon_photonics_cpo", "💡 矽光子＆CPO光通訊", ["矽光子", "CPO", "光通訊", "光焱", "聯亞", "3081", "上詮", "波若威", "華星光", "光聖", "Co-Packaged", "photonics"]),
    ("memory_dram_price_hike", "💾 記憶體/DRAM/儲存漲價潮", ["DRAM", "HBM", "記憶體", "NAND", "缺貨", "漲價潮", "美光", "Micron", "群聯", "8299", "南亞科", "華邦電", "威剛", "十銓"]),
    ("physical_ai_robotics", "🤖 物理AI＆人形機器人", ["機器人", "人形機器人", "物理AI", "Optimus", "研華", "2395", "上銀", "2049", "大銀微", "所羅門", "直得", "robotics", "humanoid"]),
    ("quantum_computing", "⚛️ 量子電腦", ["量子電腦", "量子晶片", "Willow", "QTUM", "IONQ", "QBTS", "RGTI", "quantum computing"]),
    ("nuclear_ai_power_grid", "⚡ 核能/SMR/AI電力基建", ["核能", "SMR", "重電", "電網", "電力", "變壓器", "華城", "中興電", "士電", "OKLO", "CEG", "VST", "nuclear"]),
    ("custom_asic_ip", "🧠 CSP自研ASIC＆矽智財IP", ["ASIC", "TPU", "自研晶片", "矽智財", "世芯", "3661", "創意", "3443", "智原", "聯發科", "2454", "博通", "Broadcom", "AVGO"]),
    ("liquid_cooling_power", "🧊 液冷散熱＆48V高壓電源", ["液冷", "水冷", "散熱", "奇鋐", "3017", "雙鴻", "台達電", "2308", "光寶科", "Vertiv", "VRT"]),
    ("passive_wafer_price_hike", "🔌 被動元件/矽晶圓/載板漲價", ["被動元件", "MLCC", "國巨", "華新科", "矽晶圓", "玻纖布", "ABF", "欣興", "3037", "南電", "景碩", "庫藏股"]),
    ("smart_glasses_edge_ai", "🕶️ 智慧眼鏡＆邊緣AI", ["智慧眼鏡", "AI眼鏡", "AI耳機", "邊緣AI", "Edge AI", "蘋果眼鏡", "Meta眼鏡"]),
    ("biotech_pharma", "🧬 生技新藥＆醫療AI", ["生技", "新藥", "藥華藥", "北極星", "保瑞", "美時", "FDA", "biotech"]),
    ("shipping_aviation_oil", "🚢 航運/航空/原油受惠", ["油價破底", "航空", "長榮航", "華航", "貨櫃", "散裝", "油輪", "運價", "停火"]),
]


# 各大題材對應之台美核心供應鏈藍圖（供 0-額度自動立案追蹤引擎直接抓取報價與均線，大 Boss 若有異議可加入 boss_watchlist.json 的 dismissedThemes 移除）
THEME_SUPPLY_CHAIN_BLUEPRINTS: dict[str, dict] = {
    "silicon_photonics_cpo": {
        "croRule": "矽光子/CPO 具長線高速傳輸剛性需求，但中小型光通訊股常出現連續漲停與 >15% 正乖離；嚴禁追高，優先鎖定站穩月/年線且乖離 <15% 之龍頭（聯亞、上詮、光聖、COHR）。",
        "tickers": [
            ("3081.TWO", "聯亞", "矽光子雷射磊晶片(LD)上游龍頭"),
            ("3363.TWO", "上詮", "台積電 CPO 光纖陣列封裝核心夥伴"),
            ("6442.TW", "光聖", "美系資料中心光被動元件主力"),
            ("3163.TWO", "波若威", "CPO 光纖套件與分波多工器"),
            ("4979.TWO", "華星光", "800G/1.6T 光收發模組代工"),
            ("6530.TWO", "創威", "工業與 AI 光收發模組"),
            ("COHR", "Coherent", "美股高速光模組與雷射晶片龍頭"),
            ("LITE", "Lumentum", "美股資料中心雷射光源大廠"),
        ],
    },
    "memory_dram_price_hike": {
        "croRule": "AI 算力排擠傳統 DRAM/NAND 產能引爆漲價循環，但記憶體屬強景氣循環股；嚴守右側突破與 >15% 反 FOMO 乖離紅線，優先看站穩三線之龍頭（美光 MU、群聯、南亞科）。",
        "tickers": [
            ("8299.TWO", "群聯", "NAND 控制 IC 與企業級 AI SSD 龍頭"),
            ("2408.TW", "南亞科", "台股利基型 DRAM 製造指標"),
            ("2344.TW", "華邦電", "NOR Flash 與客製化 DRAM (CUBE)"),
            ("3260.TWO", "威剛", "記憶體模組大廠（低價庫存受惠）"),
            ("4967.TW", "十銓", "高頻電競與 AI PC 記憶體模組"),
            ("MU", "Micron Technology", "美股 HBM3E/DRAM 記憶體霸主"),
            ("WDC", "Western Digital", "美股資料中心大容量儲存龍頭"),
        ],
    },
    "nuclear_ai_power_grid": {
        "croRule": "AI 資料中心缺電帶動核能 SMR 與重電電網長週期訂單，但重電與核能股波動大；嚴禁追高，等量縮回測 20MA 支撐再介入。",
        "tickers": [
            ("1519.TW", "華城", "外銷北美變壓器重電龍頭"),
            ("1513.TW", "中興電", "台灣 GIS 氣體絕緣開關霸主"),
            ("1503.TW", "士電", "重電設備與綠能變壓器大廠"),
            ("CEG", "Constellation Energy", "美股最大核電營運商（AI 資料中心供電）"),
            ("VST", "Vistra Corp", "美股 AI 電力與核能發電龍頭"),
            ("OKLO", "Oklo Inc.", "美股小型模組化核反應爐(SMR)新星"),
        ],
    },
    "custom_asic_ip": {
        "croRule": "CSP 加速自研 ASIC 與 AI 客製化晶片，優先鎖定大客戶量產能見度高且站穩均線之龍頭（世芯-KY、創意、AVGO、MRVL）。",
        "tickers": [
            ("3661.TW", "世芯-KY", "AWS/雲端巨頭 AI ASIC 設計服務龍頭"),
            ("3443.TW", "創意", "台積電轉投資 ASIC 與 HBM 封裝設計"),
            ("2454.TW", "聯發科", "AI 手機晶片與雲端 ASIC 新勢力"),
            ("AVGO", "Broadcom", "美股客製化 AI ASIC(TPU) 與網通霸主"),
            ("MRVL", "Marvell Technology", "美股雲端 ASIC 與光互連晶片大廠"),
        ],
    },
    "liquid_cooling_power": {
        "croRule": "AI 伺服器功耗飆升推動液冷與 48V 電源升級，嚴禁追高 >15% 正乖離，等站回 20MA 右側確認。",
        "tickers": [
            ("3017.TW", "奇鋐", "AI 伺服器 3D VC 與水冷板散熱龍頭"),
            ("3324.TWO", "雙鴻", "液冷散熱模組與分歧管主力"),
            ("2308.TW", "台達電", "AI 電源與液冷系統整合霸主"),
            ("VRT", "Vertiv Holdings", "美股資料中心液冷與電力基建龍頭"),
        ],
    },
    "passive_wafer_price_hike": {
        "croRule": "高階 MLCC/被動元件與矽晶圓具漲價與營收創高支撐，優先鎖定站穩月/年線且基本面驗證者（國巨、華新科、欣興）。",
        "tickers": [
            ("2327.TW", "國巨", "全球被動元件與高規 AI 電容龍頭"),
            ("2492.TW", "華新科", "被動元件與車用/AI MLCC 主力"),
            ("3037.TW", "欣興", "AI 伺服器高階 ABF 載板龍頭"),
            ("6488.TWO", "環球晶", "全球矽晶圓前三大廠"),
        ],
    },
    "smart_glasses_edge_ai": {
        "croRule": "智慧眼鏡與邊緣 AI 屬新品催化題材，短線易受發表會消息波動，嚴守反 FOMO 乖離紅線。",
        "tickers": [
            ("3008.TW", "大立光", "高階光學鏡頭與智慧眼鏡光學龍頭"),
            ("3406.TW", "玉晶光", "蘋果光學與 AR/VR 鏡片主力"),
            ("2498.TW", "宏達電", "XR/AI 智慧眼鏡軟硬體生態"),
            ("META", "Meta Platforms", "AI 智慧眼鏡(Ray-Ban Meta)領航者"),
            ("AAPL", "Apple Inc.", "2027 智慧眼鏡與裝置端 AI 生態霸主"),
        ],
    },
    "biotech_pharma": {
        "croRule": "生技新藥受 FDA 藥證與臨床數據二元風險極高，嚴禁重壓單一新藥股，僅能小倉位嚴守停損。",
        "tickers": [
            ("6446.TW", "藥華藥", "台灣罕見血癌新藥商業化龍頭"),
            ("6472.TW", "保瑞", "CDMO 藥品代工併購成長王"),
            ("1795.TW", "美時", "血癌學名藥與戒毒藥獲利王"),
            ("LLY", "Eli Lilly", "美股減重藥與 AI 製藥巨頭"),
        ],
    },
    "shipping_aviation_oil": {
        "croRule": "航運與航空高度受油價、運價與地緣停火消息左右，僅於趨勢轉強且乖離健康時短波段操作。",
        "tickers": [
            ("2618.TW", "長榮航", "油價破底受惠之航空雙雄龍頭"),
            ("2610.TW", "華航", "客貨運與低油價受惠航空股"),
            ("2603.TW", "長榮", "全球貨櫃海運獲利指標"),
            ("2606.TW", "裕民", "散裝航運與戰後重建運價受惠"),
        ],
    },
}


def _fetch_yahoo_ma_snapshot(symbol: str) -> dict | None:
    """Fetches 1y daily Yahoo Finance OHLCV to compute real price, 20/50/200MA, bias20 and volume ratio."""
    for host in ("query1.finance.yahoo.com", "query2.finance.yahoo.com"):
        url = f"https://{host}/v8/finance/chart/{urllib.parse.quote(symbol)}?range=1y&interval=1d"
        try:
            data = json.loads(http_get(url, extra_headers={"User-Agent": "Mozilla/5.0"}, timeout=8))
            res = (data.get("chart", {}).get("result") or [None])[0]
            if not res:
                continue
            q = (res.get("indicators", {}).get("quote") or [{}])[0]
            closes = [float(c) for c in (q.get("close") or []) if c is not None]
            vols = [float(v) for v in (q.get("volume") or []) if v is not None]
            if len(closes) < 20:
                continue
            p = round(closes[-1], 2)
            ma20 = round(sum(closes[-20:]) / 20.0, 2)
            ma50 = round(sum(closes[-50:]) / 50.0, 2) if len(closes) >= 50 else ma20
            ma200 = round(sum(closes[-200:]) / 200.0, 2) if len(closes) >= 200 else 0.0
            bias20 = round(((p / ma20) - 1.0) * 100.0, 2) if ma20 > 0 else 0.0
            ret1d = round(((p / closes[-2]) - 1.0) * 100.0, 2) if len(closes) >= 2 and closes[-2] > 0 else 0.0
            vr = round(vols[-1] / (sum(vols[-21:-1]) / 20.0), 2) if len(vols) >= 21 and sum(vols[-21:-1]) > 0 else 1.0
            return {"lastPrice": p, "ma20": ma20, "ma50": ma50, "ma200": ma200, "bias20": bias20, "ret1d": ret1d, "vr": vr}
        except Exception:
            continue
    return None


def _build_cro_watch_trigger(snap: dict) -> str:
    p, m20, m50, m200 = snap["lastPrice"], snap["ma20"], snap["ma50"], snap["ma200"]
    b20, r1d, vr = snap["bias20"], snap["ret1d"], snap["vr"]
    if b20 > 15.0:
        return f"🚨 報 {p} 正乖離達 {b20:+.1f}%（超標 >15% 反 FOMO 紅線！），今日 {r1d:+.1f}% / 量比 {vr:.1f}x，嚴禁追高，等量縮回測月線 {m20}"
    if p > m20 and p > m50 and (m200 <= 0 or p > m200):
        return f"🟢 報 {p} ({r1d:+.1f}%) 站穩 20/50/200MA 三線且乖離 {b20:+.1f}% 健康（紅線內！），列多頭優先追蹤"
    if p > m20:
        return f"🟡 報 {p} ({r1d:+.1f}%) 站上月線 {m20} (乖離 {b20:+.1f}%)，待突破季線 {m50}" + (f" / 年線 {m200}" if m200 > 0 else "")
    return f"⚪ 報 {p} ({r1d:+.1f}%) 壓在月線 {m20} 下方整理，暫觀望不接刀"


def auto_track_surging_themes(results: list[dict], ts_str: str) -> list[dict]:
    """
    Auto-onboards newly surging untracked themes directly into boss_watchlist.json (0 AI quota).
    Respects `themeWatchlists.dismissedThemes` so Boss objections are permanently honored.
    """
    bw_path = ROOT / "boss_watchlist.json"
    if not bw_path.exists():
        return []
    try:
        bw = json.loads(bw_path.read_text(encoding="utf-8"))
    except Exception:
        return []

    tw = bw.setdefault("themeWatchlists", {"updatedAt": "", "themes": []})
    existing_ids = {t.get("id") for t in tw.get("themes", []) if t.get("id")}
    dismissed_ids = set(tw.get("dismissedThemes") or [])

    newly_tracked: list[dict] = []
    for r in results:
        tid = r["id"]
        if tid in existing_ids or tid in dismissed_ids:
            continue
        # Trigger auto-tracking when heat >= 8 (and at least 1 surge hit OR heat >= 12)
        if not (r["score"] >= 12 or (r["score"] >= 8 and r["surgeHits"] >= 1)):
            continue
        bp = THEME_SUPPLY_CHAIN_BLUEPRINTS.get(tid)
        if not bp:
            continue

        built_tickers = []
        healthy_picks = []
        overheated_picks = []
        for sym, name, role in bp["tickers"]:
            snap = _fetch_yahoo_ma_snapshot(sym)
            if not snap:
                continue
            trig = _build_cro_watch_trigger(snap)
            built_tickers.append({
                "symbol": sym,
                "name": name,
                "role": role,
                "lastPrice": snap["lastPrice"],
                "ma20": snap["ma20"],
                "ma50": snap["ma50"],
                "ma200": snap["ma200"],
                "watchTrigger": trig,
            })
            if trig.startswith("🟢"):
                healthy_picks.append(f"{name}({sym.split('.')[0]},乖離{snap['bias20']:+.1f}%)")
            elif trig.startswith("🚨"):
                overheated_picks.append(f"{name}({sym.split('.')[0]},乖離{snap['bias20']:+.1f}%)")

        if not built_tickers:
            continue

        tw["themes"].append({
            "id": tid,
            "name": r["name"],
            "autoTrackedAt": ts_str,
            "croRule": bp["croRule"],
            "tickers": built_tickers,
        })
        existing_ids.add(tid)
        r["tracked"] = True
        r["newThemeAlert"] = False
        r["autoTrackedNow"] = True
        newly_tracked.append({
            "id": tid,
            "name": r["name"],
            "score": r["score"],
            "surgeHits": r["surgeHits"],
            "tickerCount": len(built_tickers),
            "healthyPicks": healthy_picks[:3],
            "overheatedPicks": overheated_picks[:3],
            "topHeadline": (r["topHeadlines"][0]["title"] if r.get("topHeadlines") else ""),
        })

    if newly_tracked:
        tw["updatedAt"] = f"{ts_str[:16]} (自動雷達新立案 +{len(newly_tracked)} 題材)"
        bw["themeWatchlists"] = tw
        bw_path.write_text(json.dumps(bw, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    return newly_tracked


def detect_hot_themes(all_items: list[dict], ptt_posts: list[dict], reddit_tickers: list[dict], ts_str: str = "") -> dict:
    """Zero-cost cross-source surging theme detector + automatic tracker into boss_watchlist.json."""
    tracked_ids: set[str] = set()
    bw_path = ROOT / "boss_watchlist.json"
    if bw_path.exists():
        try:
            bw = json.loads(bw_path.read_text(encoding="utf-8"))
            for t in (bw.get("themeWatchlists") or {}).get("themes", []):
                if t.get("id"):
                    tracked_ids.add(t["id"])
        except Exception:
            pass

    results = []
    for tid, tname, kws in THEME_SURGE_CATALOG:
        kws_lower = [k.lower() for k in kws]
        news_hits = []
        ptt_hits = []
        surge_hits = 0
        seen_t = set()

        for it in all_items:
            txt = f"{it.get('title', '')} {it.get('summary', '')}"
            tl = txt.lower()
            if any(k in tl for k in kws_lower):
                tk = it.get("title", "")[:24]
                if tk in seen_t:
                    continue
                seen_t.add(tk)
                is_surge = any(sw in txt for sw in SURGE_TRIGGER_WORDS)
                if is_surge:
                    surge_hits += 1
                news_hits.append({
                    "title": it.get("title", ""),
                    "source": it.get("source", "財經媒體"),
                    "url": it.get("url", ""),
                    "time": it.get("time", ""),
                    "isSurge": is_surge,
                })

        for p in ptt_posts:
            title = p.get("title", "")
            tl = title.lower()
            if any(k in tl for k in kws_lower):
                is_surge = any(sw in title for sw in SURGE_TRIGGER_WORDS)
                if is_surge:
                    surge_hits += 1
                ptt_hits.append({
                    "title": title,
                    "push": p.get("push", "0"),
                    "url": p.get("url", ""),
                    "isSurge": is_surge,
                })

        reddit_bonus = 0
        for r in reddit_tickers:
            sym = str(r.get("ticker", "")).lower()
            if sym and sym in kws_lower:
                reddit_bonus += 3

        score = len(news_hits) * 2 + len(ptt_hits) * 3 + surge_hits * 4 + reddit_bonus
        if score <= 0:
            continue

        tracked = tid in tracked_ids
        is_new_alert = (not tracked) and (score >= 6 or surge_hits >= 1)
        if surge_hits >= 2 or score >= 12:
            heat_badge = "🔥🔥 極熱噴出"
        elif surge_hits >= 1 or score >= 6:
            heat_badge = "🔥 升溫點火"
        else:
            heat_badge = "👀 零星提及"

        results.append({
            "id": tid,
            "name": tname,
            "score": score,
            "newsCount": len(news_hits),
            "pttCount": len(ptt_hits),
            "surgeHits": surge_hits,
            "tracked": tracked,
            "newThemeAlert": is_new_alert,
            "autoTrackedNow": False,
            "heatBadge": heat_badge,
            "topHeadlines": (
                sorted(news_hits, key=lambda x: (not x["isSurge"],))[:3]
                + [{"title": f"[PTT {p['push']}推] {p['title']}", "source": "PTT Stock 股版", "url": p["url"], "time": "", "isSurge": p["isSurge"]} for p in ptt_hits[:2]]
            )[:3],
        })

    results.sort(key=lambda x: (x["score"], x["surgeHits"]), reverse=True)
    # Auto-onboard newly surging themes directly into boss_watchlist.json & record for Boss notification
    newly_auto_tracked = auto_track_surging_themes(results, ts_str)
    untracked_alerts = [r for r in results if r["newThemeAlert"]]
    return {
        "totalDetected": len(results),
        "untrackedAlertCount": len(untracked_alerts),
        "newlyAutoTracked": newly_auto_tracked,
        "hotThemes": results[:8],
        "untrackedAlerts": untracked_alerts[:4],
    }


def http_get(url: str, extra_headers: dict | None = None, timeout: int = 10) -> str:
    headers = {"User-Agent": UA, **(extra_headers or {})}
    req = urllib.request.Request(url, headers=headers)
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read().decode("utf-8", errors="ignore")


def clean_html(raw: str) -> str:
    if not raw:
        return ""
    txt = html.unescape(re.sub(r"<[^>]+>", " ", raw))
    return re.sub(r"\s+", " ", txt).strip()


def unwrap_redirect_url(raw_url: str) -> str:
    """Unwraps Bing News apiclick.aspx wrapper into the direct original article URL."""
    if not raw_url:
        return ""
    try:
        parsed = urllib.parse.urlparse(raw_url)
        if "bing.com" in parsed.netloc and "apiclick.aspx" in parsed.path:
            qs = urllib.parse.parse_qs(parsed.query)
            if "url" in qs and qs["url"]:
                return qs["url"][0]
    except Exception:
        pass
    return raw_url


def infer_source_from_url_or_text(article_url: str, summary: str = "", fallback: str = "國際財經媒體") -> str:
    try:
        host = urllib.parse.urlparse(article_url).netloc.lower()
        if host.startswith("www."):
            host = host[4:]
        for dom, label in DOMAIN_SOURCE_MAP:
            if host == dom or host.endswith("." + dom):
                return label
        # Check leading publisher name in summary (e.g. "Newtalk新聞 ...")
        for _dom, label in DOMAIN_SOURCE_MAP:
            short = label.split()[0]
            if summary.startswith(short):
                return label
        if host and "google.com" not in host and "bing.com" not in host:
            return host
    except Exception:
        pass
    return fallback


def match_portfolio_tags(text: str) -> list[str]:
    matched = []
    for sym, kws in PORTFOLIO_KEYWORDS:
        if any(k.lower() in text.lower() for k in kws):
            matched.append(sym)
    return matched[:3]


def fetch_cnyes_category(cat: str, limit: int = 8) -> list[dict]:
    url = f"https://api.cnyes.com/media/api/v1/newslist/category/{cat}?limit={limit}"
    try:
        data = json.loads(http_get(url))
        rows = data.get("items", {}).get("data", [])
        out = []
        for item in rows:
            nid = item.get("newsId")
            title = clean_html(item.get("title", ""))
            summary = clean_html(item.get("summary", ""))[:140]
            pub_ts = item.get("publishAt", 0)
            pub_str = (
                datetime.fromtimestamp(pub_ts, TZ_TW).strftime("%m-%d %H:%M")
                if pub_ts
                else ""
            )
            if not title or not nid:
                continue
            tags = match_portfolio_tags(title + " " + summary)
            out.append({
                "title": title,
                "summary": summary,
                "url": f"https://news.cnyes.com/news/id/{nid}",
                "source": "鉅亨網 cnyes",
                "time": pub_str,
                "tags": tags,
            })
        return out
    except Exception:
        return []


def fetch_rss_items(url: str, default_source: str, limit: int = 8) -> list[dict]:
    try:
        xml_str = http_get(url)
        root = ET.fromstring(xml_str)
        out = []
        for item in root.findall(".//item")[:limit]:
            raw_title = clean_html(item.findtext("title") or "")
            raw_link = (item.findtext("link") or "").strip()
            link = unwrap_redirect_url(raw_link)
            desc = clean_html(item.findtext("description") or "")[:130]
            pub = (item.findtext("pubDate") or "")[:22]

            # Check standard <source> and Bing <News:Source> namespace tags
            src = ""
            for child in item:
                tag_lower = child.tag.lower()
                if tag_lower.endswith("source") and child.text and clean_html(child.text):
                    src = clean_html(child.text)
                    break

            if " - " in raw_title and not src:
                parts = raw_title.rsplit(" - ", 1)
                if 1 < len(parts[1].strip()) <= 24:
                    raw_title, src = parts[0].strip(), parts[1].strip()

            if not src or src in ("MSN", "Bing"):
                src = infer_source_from_url_or_text(link, desc, default_source)

            if not raw_title or not link:
                continue
            out.append({
                "title": raw_title,
                "summary": desc if desc and desc != raw_title else "",
                "url": link,
                "source": src,
                "time": pub,
                "tags": match_portfolio_tags(raw_title + " " + desc),
            })
        return out
    except Exception:
        return []


def fetch_ptt_stock(pages: int = 3) -> dict:
    posts = []
    next_url = "https://www.ptt.cc/bbs/Stock/index.html"
    bull_hits = 0
    bear_hits = 0

    for _ in range(pages):
        try:
            page_html = http_get(next_url, {"Cookie": "over18=1"})
        except Exception:
            break

        prev_m = re.search(r'<a class="btn wide" href="(/bbs/Stock/index\d+\.html)">‹ 上頁</a>', page_html)
        blocks = page_html.split('<div class="r-ent">')[1:]
        for blk in blocks:
            if "本文已被刪除" in blk:
                continue
            nrec_m = re.search(r'<div class="nrec">(.*?)</div>', blk, re.S)
            push_raw = clean_html(nrec_m.group(1)) if nrec_m else ""
            title_m = re.search(r'<div class="title">\s*<a href="([^"]+)">([^<]+)</a>', blk)
            date_m = re.search(r'<div class="date">\s*([^<]+)</div>', blk)
            if not title_m:
                continue
            href, title = title_m.group(1), clean_html(title_m.group(2))
            if any(skip in title for skip in ["[公告]", "盤中閒聊", "盤後閒聊"]):
                continue

            score = 100 if push_raw == "爆" else (-20 if push_raw.startswith("X") else (int(push_raw) if push_raw.isdigit() else 0))
            for w in BULL_WORDS:
                if w in title:
                    bull_hits += 1
            for w in BEAR_WORDS:
                if w in title:
                    bear_hits += 1

            posts.append({
                "push": push_raw or "0",
                "score": score,
                "title": title,
                "url": f"https://www.ptt.cc{href}",
                "source": "PTT Stock 股版",
                "date": (date_m.group(1).strip() if date_m else ""),
                "tags": match_portfolio_tags(title),
            })

        if prev_m:
            next_url = f"https://www.ptt.cc{prev_m.group(1)}"
        else:
            break

    posts.sort(key=lambda x: x["score"], reverse=True)
    total_tone = max(1, bull_hits + bear_hits)
    bull_pct = round((bull_hits / total_tone) * 100)
    if bull_pct >= 72:
        mood = f"🔥 散戶極度亢奮 ({bull_pct}% 偏多) · CRO 警示：留意追高反指標！"
    elif bull_pct <= 35:
        mood = f"🥶 散戶恐慌悲觀 ({bull_pct}% 偏多) · 往往對應短線清洗浮額低點"
    else:
        mood = f"⚖️ 散戶多空分歧 ({bull_pct}% 偏多) · 籌碼換手震盪期"

    return {
        "sourceName": "批踢踢實業坊 PTT Stock 股版",
        "sourceUrl": "https://www.ptt.cc/bbs/Stock/index.html",
        "sentimentBullPct": bull_pct,
        "sentimentLabel": mood,
        "hotPosts": posts[:12],
    }


def fetch_reddit_apewisdom() -> list[dict]:
    try:
        data = json.loads(http_get("https://apewisdom.io/api/v1.0/filter/all-stocks/page/1"))
        out = []
        for row in data.get("results", [])[:10]:
            mentions = int(row.get("mentions") or 0)
            m24 = int(row.get("mentions_24h_ago") or 0)
            delta_pct = round(((mentions - m24) / max(1, m24)) * 100) if m24 else 100
            ticker = row.get("ticker", "")
            out.append({
                "rank": row.get("rank"),
                "ticker": ticker,
                "name": clean_html(row.get("name", "")),
                "mentions": mentions,
                "upvotes": int(row.get("upvotes") or 0),
                "momentum24hPct": delta_pct,
                "source": "Reddit (r/wallstreetbets · r/stocks)",
                "url": f"https://www.reddit.com/search/?q=%24{urllib.parse.quote(ticker)}&sort=hot",
            })
        return out
    except Exception:
        return []


def fetch_hacker_news() -> list[dict]:
    try:
        data = json.loads(http_get("https://hn.algolia.com/api/v1/search?tags=front_page&hitsPerPage=12"))
        out = []
        for hit in data.get("hits", [])[:10]:
            title = hit.get("title") or ""
            if not title:
                continue
            oid = hit.get("objectID")
            hn_url = f"https://news.ycombinator.com/item?id={oid}"
            url = hit.get("url") or hn_url
            host = urllib.parse.urlparse(url).netloc.lower().replace("www.", "")
            src_label = f"Hacker News ({host})" if host and "ycombinator.com" not in host else "Hacker News"
            out.append({
                "title": title,
                "points": int(hit.get("points") or 0),
                "comments": int(hit.get("num_comments") or 0),
                "source": src_label,
                "url": url,
                "hnCommentsUrl": hn_url,
            })
        return out
    except Exception:
        return []


def build_sourced_takeaways(
    market_ai: list[dict],
    macro_geo: list[dict],
    ai_indie: list[dict],
    ptt: dict,
    reddit: list[dict],
    hn: list[dict],
) -> list[dict]:
    """Builds 5 concise executive takeaways where EVERY item carries verified source + direct URL."""
    items: list[dict] = []

    if market_ai:
        m0 = market_ai[0]
        items.append({
            "icon": "📈",
            "category": "台美股與供應鏈焦點",
            "text": m0["title"] + (f" — {m0['summary'][:68]}..." if m0.get("summary") else ""),
            "source": m0.get("source", "鉅亨網 cnyes"),
            "url": m0["url"],
            "time": m0.get("time", ""),
        })

    if macro_geo:
        g0 = macro_geo[0]
        items.append({
            "icon": "🌐",
            "category": "國際總經與政策風向",
            "text": g0["title"] + (f" — {g0['summary'][:68]}..." if g0.get("summary") else ""),
            "source": g0.get("source", "鉅亨網 cnyes"),
            "url": g0["url"],
            "time": g0.get("time", ""),
        })

    if ptt.get("hotPosts"):
        p0 = ptt["hotPosts"][0]
        items.append({
            "icon": "💬",
            "category": "PTT 股版散戶情緒",
            "text": f"{ptt['sentimentLabel']}｜最熱貼文 ({p0['push']}推)：{p0['title']}",
            "source": "PTT Stock 股版",
            "url": p0["url"],
            "time": p0.get("date", ""),
        })

    if reddit:
        r0 = reddit[0]
        r1_txt = f"、#{reddit[1]['rank']} ${reddit[1]['ticker']} ({reddit[1]['mentions']}則)" if len(reddit) > 1 else ""
        items.append({
            "icon": "👽",
            "category": "美股散戶社群熱度",
            "text": f"熱榜冠軍 #{r0['rank']} ${r0['ticker']} {r0['name']}（{r0['mentions']} 則討論，24h {r0['momentum24hPct']:+}%{r1_txt}）",
            "source": "Reddit WSB / r/stocks (ApeWisdom)",
            "url": r0["url"],
            "time": "24h 即時",
        })

    if ai_indie:
        a0 = ai_indie[0]
        items.append({
            "icon": "🤖",
            "category": "AI 科技與變現情報",
            "text": a0["title"],
            "source": a0.get("source", "科技新報 TechNews"),
            "url": a0["url"],
            "time": a0.get("time", ""),
        })
    elif hn:
        h0 = hn[0]
        items.append({
            "icon": "⚡",
            "category": "矽谷創投熱榜",
            "text": f"{h0['title']} ({h0['points']} pts / {h0['comments']} 則討論)",
            "source": h0.get("source", "Hacker News"),
            "url": h0["url"],
            "time": "即時熱榜",
        })

    return items


def main() -> None:
    now_tw = datetime.now(TZ_TW)
    ts_str = now_tw.strftime("%Y-%m-%d %H:%M:%S (台灣時間)")

    tw_stock = fetch_cnyes_category("tw_stock", 8)
    us_stock = fetch_cnyes_category("us_stock", 8)
    macro_geo = fetch_cnyes_category("wd_macro", 8)
    headlines = fetch_cnyes_category("headline", 6)
    crypto_comm = fetch_cnyes_category("bc", 8)
    coindesk_rss = fetch_rss_items("https://www.coindesk.com/arc/outboundfeeds/rss/", "CoinDesk", 6)
    cointelegraph_rss = fetch_rss_items("https://cointelegraph.com/rss", "Cointelegraph", 6)
    bing_crypto_zh = fetch_rss_items(
        "https://www.bing.com/news/search?q="
        + urllib.parse.quote("比特幣 以太幣 加密貨幣 ETF 穩定幣")
        + "&format=rss&mkt=zh-TW",
        "加密貨幣快訊",
        6,
    )
    seen_crypto = set()
    crypto_intel = []
    for item in crypto_comm[:5] + bing_crypto_zh[:4] + coindesk_rss[:4] + cointelegraph_rss[:4]:
        ck = item["title"][:20].lower()
        if ck and ck not in seen_crypto:
            seen_crypto.add(ck)
            crypto_intel.append(item)

    tw_general = fetch_rss_items(
        "https://news.google.com/rss?hl=zh-TW&gl=TW&ceid=TW:zh-Hant",
        "Google 新聞台灣",
        8,
    )
    technews_tw = fetch_rss_items("https://technews.tw/feed/", "科技新報 TechNews", 6)
    ithome_tw = fetch_rss_items("https://www.ithome.com.tw/rss", "iThome", 5)
    bing_ai = fetch_rss_items(
        "https://www.bing.com/news/search?q="
        + urllib.parse.quote("AI OpenAI 人工智慧")
        + "&format=rss&mkt=zh-TW",
        "Bing 科技新聞",
        6,
    )
    ai_indie = (technews_tw[:4] + ithome_tw[:4] + bing_ai[:4])[:10]

    x_threads_buzz = fetch_rss_items(
        "https://www.bing.com/news/search?q="
        + urllib.parse.quote("馬斯克 黃仁勳 川普 股市")
        + "&format=rss&mkt=zh-TW",
        "財經新聞彙整",
        8,
    )
    portfolio_news = fetch_rss_items(
        "https://www.bing.com/news/search?q="
        + urllib.parse.quote("台積電 輝達 散熱 半導體")
        + "&format=rss&mkt=zh-TW",
        "財經新聞彙整",
        6,
    )
    # 主動題材挖掘爬蟲：專門掃描台股漲停族群、逆勢抗跌主流、PQC資安、低軌衛星、無人機軍工、矽光子CPO、記憶體漲價潮
    tw_limit_up_themes = fetch_rss_items(
        "https://news.google.com/rss/search?q="
        + urllib.parse.quote("台股 漲停 題材 族群")
        + "&hl=zh-TW&gl=TW&ceid=TW:zh-Hant",
        "台股強勢題材快訊",
        10,
    )
    emerging_tech_themes = fetch_rss_items(
        "https://news.google.com/rss/search?q="
        + urllib.parse.quote("資安 OR 後量子 OR 低軌衛星 OR 無人機 OR 軍工 台股")
        + "&hl=zh-TW&gl=TW&ceid=TW:zh-Hant",
        "新興題材供應鏈",
        10,
    )
    cpo_mem_themes = fetch_rss_items(
        "https://news.google.com/rss/search?q="
        + urllib.parse.quote("矽光子 OR CPO OR 記憶體漲價 OR 機器人 OR 核能 概念股")
        + "&hl=zh-TW&gl=TW&ceid=TW:zh-Hant",
        "科技趨勢題材",
        8,
    )

    ptt = fetch_ptt_stock(pages=4)
    reddit = fetch_reddit_apewisdom()
    hn = fetch_hacker_news()

    # Merge & deduplicate Market + AI Supply Chain section (prioritize fresh cnyes + verified publishers)
    seen_titles = set()
    market_ai = []
    for item in tw_stock[:5] + us_stock[:4] + portfolio_news + headlines[:3]:
        key = item["title"][:18]
        if key not in seen_titles:
            seen_titles.add(key)
            market_ai.append(item)

    seen_theme_t = set()
    surging_theme_news = []
    for item in tw_limit_up_themes + emerging_tech_themes + cpo_mem_themes:
        tk = item["title"][:20]
        if tk and tk not in seen_theme_t:
            seen_theme_t.add(tk)
            surging_theme_news.append(item)

    all_news_pool = (
        tw_stock + us_stock + headlines + macro_geo + ai_indie
        + portfolio_news + surging_theme_news + x_threads_buzz
    )
    theme_radar = detect_hot_themes(all_news_pool, ptt.get("hotPosts", []), reddit, ts_str=ts_str)

    # Preserve curated div2StockImpact / div1CashflowIdea if present, while refreshing live sourced takeaways!
    prev_impact_div2 = "自動監測百萬模擬倉核心持股、7 檔右側條件單與大 Boss 台股 10 檔供應鏈新聞與法人風向。"
    prev_idea_div1 = "持續從 Hacker News、TechNews 與 iThome 捕捉開發者高痛點 API 與自動化變現靈感。"
    if OUT_JSON.exists():
        try:
            old_brief = json.loads(OUT_JSON.read_text(encoding="utf-8")).get("executiveBrief", {})
            if old_brief.get("div2StockImpact"):
                prev_impact_div2 = old_brief["div2StockImpact"]
            if old_brief.get("div1CashflowIdea"):
                prev_idea_div1 = old_brief["div1CashflowIdea"]
        except Exception:
            pass

    takeaway_items = build_sourced_takeaways(market_ai, macro_geo, ai_indie, ptt, reddit, hn)
    if theme_radar.get("hotThemes"):
        top_th = theme_radar["hotThemes"][0]
        top_hl = top_th["topHeadlines"][0] if top_th.get("topHeadlines") else {}
        untracked_note = "【🚨未建檔新題材！】" if top_th.get("newThemeAlert") else ""
        takeaway_items.insert(
            1,
            {
                "icon": "🔥",
                "category": "二部自動題材雷達",
                "text": (
                    f"{top_th['heatBadge']} {top_th['name']}{untracked_note}"
                    f"（熱度 {top_th['score']}｜漲停/強攻關鍵字 {top_th['surgeHits']} 則）"
                    + (f" — {top_hl.get('title', '')[:65]}" if top_hl.get("title") else "")
                ),
                "source": top_hl.get("source", "跨媒體題材雷達"),
                "url": top_hl.get("url", "https://howardkung.github.io/alpha-stock-warroom/"),
                "time": top_hl.get("time", "即時偵測"),
            },
        )
    plain_takeaways = [
        f"{t['icon']} 【{t['category']}】{t['text']}（來源：{t['source']}）"
        for t in takeaway_items
    ]

    top_item = market_ai[0] if market_ai else {"title": "台美股盤後資訊整理中", "source": "鉅亨網 cnyes", "url": "https://news.cnyes.com/"}
    top_ptt_obj = ptt["hotPosts"][0] if ptt["hotPosts"] else {"title": "股版熱議整理中", "url": "https://www.ptt.cc/bbs/Stock/index.html"}
    top_reddit = (
        f"${reddit[0]['ticker']} ({reddit[0]['mentions']} 則討論 / 24h {reddit[0]['momentum24hPct']:+}%)"
        if reddit
        else "美股社群整理中"
    )

    auto_brief = {
        "updatedAt": ts_str,
        "takeawayItems": takeaway_items,
        "boss3MinTakeaways": plain_takeaways,
        "div2StockImpact": prev_impact_div2,
        "div1CashflowIdea": prev_idea_div1,
        "livePulse": {
            "topMarketHeadline": top_item["title"],
            "topMarketSource": top_item.get("source", "鉅亨網 cnyes"),
            "topMarketUrl": top_item.get("url", "https://news.cnyes.com/"),
            "pttSentiment": ptt["sentimentLabel"],
            "topPttPost": top_ptt_obj["title"],
            "topPttUrl": top_ptt_obj["url"],
            "topRedditTicker": top_reddit,
        },
    }

    payload = {
        "lastUpdated": ts_str,
        "sourcesRegistry": [
            {"name": "鉅亨網 cnyes", "url": "https://news.cnyes.com/"},
            {"name": "Google 新聞台灣 (經濟/工商/中央社/漲停題材)", "url": "https://news.google.com/?hl=zh-TW&gl=TW&ceid=TW:zh-Hant"},
            {"name": "科技新報 TechNews", "url": "https://technews.tw/"},
            {"name": "iThome 科技新聞", "url": "https://www.ithome.com.tw/"},
            {"name": "CoinDesk Crypto News", "url": "https://www.coindesk.com/"},
            {"name": "Cointelegraph", "url": "https://cointelegraph.com/"},
            {"name": "PTT Stock 股版", "url": "https://www.ptt.cc/bbs/Stock/index.html"},
            {"name": "Reddit WSB / r/stocks (ApeWisdom)", "url": "https://apewisdom.io/"},
            {"name": "Hacker News (Y Combinator)", "url": "https://news.ycombinator.com/"},
        ],
        "executiveBrief": auto_brief,
        "themeRadar": theme_radar,
        "sections": {
            "marketAndAi": market_ai[:12],
            "surgingThemes": surging_theme_news[:12],
            "globalMacroTariff": macro_geo[:8],
            "aiToolsCashflow": ai_indie[:8],
            "twTrendingCrypto": (tw_general[:5] + crypto_intel[:4]),
            "cryptoIntel": crypto_intel[:12],
            "xThreadsBuzz": x_threads_buzz[:8],
        },
        "social": {
            "pttStock": ptt,
            "redditHotTickers": reddit,
            "hackerNews": hn,
        },
    }

    OUT_JSON.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    if IDEA_COPY.parent.exists():
        IDEA_COPY.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    top_th_names = ", ".join(f"{t['name']}({t['score']})" for t in theme_radar.get("hotThemes", [])[:3])
    print(
        f"[NEWS-RADAR] Updated {ts_str} | Market={len(market_ai)} | SurgingThemes={len(surging_theme_news)} "
        f"| HotThemes=[{top_th_names}] | UntrackedAlerts={theme_radar['untrackedAlertCount']} "
        f"| PTT={len(ptt['hotPosts'])} | Reddit={len(reddit)} | HN={len(hn)}"
    )


if __name__ == "__main__":
    main()
