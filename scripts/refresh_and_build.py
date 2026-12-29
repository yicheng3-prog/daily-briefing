#!/usr/bin/env python3
"""
云端 & 本机通用：刷新 watchlist.csv 全部 350+ 标的、融合 5 年历史 PE/PB 分位、股东回报率与
6 大经典高位逃顶图形，采用「零基础分（0 起步）」透明打分，并回算 1 周前（5交易日前）与
1 日前（昨日）全池排名及净分变动，生成公网交互式 K 线柱状图网页。
"""

import ast
import csv
import datetime
import json
import pathlib
import re
import subprocess
import sys
import urllib.request
from concurrent.futures import ThreadPoolExecutor, as_completed

REPO_DIR = pathlib.Path(__file__).resolve().parent.parent
WATCHLIST_CSV = REPO_DIR / "watchlist.csv"
DATA_DIR = REPO_DIR / "data"
DOCS_DIR = REPO_DIR / "docs"
LATEST_SNAP = DATA_DIR / "watchlist_latest.json"
FUND_CACHE_PATH = DATA_DIR / "fundamentals_cache.json"
FETCH_FUND_PY = REPO_DIR / "scripts" / "fetch_fundamentals.py"

HEADERS = {
    "User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36",
    "Accept": "*/*",
}

SPECIAL_TX = {
    ".IXIC": ("us.IXIC", "指数/宏观", "INDEX", "tx_us"),
    ".SPX": ("us.INX", "指数/宏观", "INDEX", "tx_us"),
    ".HXC": ("usHXC.OQ", "指数/宏观", "INDEX", "tx_us"),
    "000300": ("sh000300", "指数/宏观", "INDEX", "tx_cn"),
    "399006": ("sz399006", "指数/宏观", "INDEX", "tx_cn"),
}

SKIP_CODES = {
    "NASDAQ", "811143", "800716", "LIST2510", "LIST2211", "LIST2093",
    "GHLmain", "ACFmain", "BTCmain", "GCmain", "MGCmain", "CLmain",
    "HGmain", "ALImain", "10Ymain", ".SOX", ".TYX", ".VIX", ".N225", ".KOSPI",
    "BTC", "HYPE", "XAUUSD", "USDindex",
}

HK_ETF_PREFIXES = ("028", "030", "031", "034", "072", "073", "075", "077")
US_ETFS = {
    "PKW", "WAGN", "ORR", "AGIX", "QQQ", "SOXL", "SOXS", "TQQQ", "SQQQ", "DRAM",
    "RAMZ", "SOXX", "EWT", "EWY", "FXI", "KWEB", "YINN", "YANG", "TLT", "TLTW",
    "USHY", "DVY", "NOBL", "IAK", "ITB", "GDX", "GDXU", "GDXD", "GLL", "DUST",
    "NUGT", "UCO", "BOIL", "PSQ", "SPXU", "VXX", "IGV", "REMX", "URNM", "COAL",
    "EIDO", "ECNS", "XLP", "SPYI", "QQQI", "NFXL", "TSLL", "BWET", "KORU", "XTAI",
    "LAZR", "MEME", "LENS", "SBIT", "GVAL", "COPY", "DFNL", "DINT", "IVAL", "QMOM", "ZIG",
}


def http_get_text(url: str, timeout: int = 12) -> str:
    req = urllib.request.Request(url, headers=HEADERS)
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return resp.read().decode("utf-8", "replace")


def parse_float(val):
    if val is None:
        return None
    s = str(val).strip().replace(",", "").replace("%", "").replace("+", "")
    if not s or s in ("-", "亏损", "N/A", "nan"):
        return None
    try:
        return float(s)
    except ValueError:
        return None


def classify_row(row: dict, row_idx: int):
    code = (row.get("代码") or "").strip()
    name = (row.get("名称") or "").strip()
    industry = (row.get("所属行业") or "").strip()
    if industry == "-":
        industry = ""

    if code in SPECIAL_TX:
        return SPECIAL_TX[code]
    if code in SKIP_CODES:
        return None, "指数/期货/宏观", "SKIP", "none"

    is_etf_name = any(
        k in name.upper()
        for k in (
            "ETF", "ETN", "PROSHARES", "DIREXION", "ISHARES", "VANECK", "ROUNDHILL",
            "SPDR", "POWERSHARES", "SPROTT", "NEOS", "GLOBALX", "南方两倍", "南方东英",
            "南方恒生", "南方科创", "南方创业", "南方国指", "安硕", "华夏恒生", "恒生高息", "恒生富时",
        )
    )

    has_cn = (row.get("沪深300相关性", "-") != "-") or (row.get("富时中国A50指数相关性", "-") != "-")
    has_jp = (row.get("日经225相关性", "-") != "-") or (row.get("TOPIX指数相关性", "-") != "-")
    has_sg = row.get("富时海峡指数相关性", "-") != "-"
    has_ca = row.get("TSX相关性", "-") != "-"
    has_au = row.get("ASX200相关性", "-") != "-"

    if code in ("000660", "005935", "005930") or (re.fullmatch(r"\d{6}", code) and not has_cn and row_idx >= 384):
        return code, "韩股", "EQUITY", "naver_kr"
    if re.fullmatch(r"\d{5}", code):
        asset_type = "ETF" if (is_etf_name or code.startswith(HK_ETF_PREFIXES) or not industry) else "EQUITY"
        return f"hk{code}", "港股", asset_type, "tx_hk"
    if re.fullmatch(r"\d{6}", code):
        prefix = "sh" if code.startswith(("5", "6", "9")) else "sz"
        asset_type = "ETF" if (is_etf_name or code.startswith(("51", "56", "58", "15", "16")) or not industry) else "EQUITY"
        return f"{prefix}{code}", "A股", asset_type, "tx_cn"
    if has_jp or re.fullmatch(r"\d{3}[0-9A-Z]", code):
        return f"{code}.T", "日股", "ETF" if is_etf_name else "EQUITY", "naver_jp"
    if has_au:
        return f"{code}.AX", "澳股", "EQUITY", "none"
    if has_sg:
        return f"{code}.SI", "新加坡", "EQUITY", "none"
    if has_ca:
        return f"{code}.TO", "加拿大", "EQUITY", "none"

    asset_type = "ETF" if (is_etf_name or code in US_ETFS) else "EQUITY"
    return code, "美股", asset_type, "tx_us"


def parse_tx_bars(raw_bars):
    bars = []
    seen_dt = set()
    for row in raw_bars:
        if len(row) < 6:
            continue
        dt = str(row[0])[:10]
        if dt in seen_dt:
            continue
        try:
            o, c, h, l, v = float(row[1]), float(row[2]), float(row[3]), float(row[4]), float(row[5])
        except Exception:
            continue
        if c <= 0 or h <= 0 or l <= 0:
            continue
        seen_dt.add(dt)
        bars.append((dt, round(o, 4), round(h, 4), round(l, 4), round(c, 4), int(v)))
    bars.sort(key=lambda x: x[0])
    return bars


def fetch_tx_kline(endpoint: str, symbol: str):
    if endpoint == "fqkline":
        url = f"https://proxy.finance.qq.com/ifzqgtimg/appstock/app/newfqkline/get?param={symbol},day,,,280,qfq"
    else:
        url = f"https://web.ifzq.gtimg.cn/appstock/app/{endpoint}/get?param={symbol},day,,,280,qfq"
    try:
        j = json.loads(http_get_text(url, timeout=12))
        data = j.get("data") or {}
        if not isinstance(data, dict) or not data:
            return None
        inner = data.get(symbol) or next(iter(data.values()), None)
        if not isinstance(inner, dict):
            return None
        raw = inner.get("qfqday") or inner.get("day") or []
        bars = parse_tx_bars(raw)
        if len(bars) >= 5:
            return bars
    except Exception:
        return None
    return None


def resolve_us_tx_symbol(code: str):
    if code.startswith("us"):
        return [code]
    cands = []
    try:
        txt = http_get_text(f"https://smartbox.gtimg.cn/s3/?v=2&q={code}&t=us", timeout=8)
        m = re.search(r'v_hint="([^"]+)"', txt)
        if m and m.group(1) != "N":
            for entry in m.group(1).split("^"):
                parts = entry.split("~")
                if len(parts) >= 2 and parts[0] == "us":
                    sym = parts[1].upper()
                    base = sym.split(".")[0] if sym.count(".") == 1 else sym.rsplit(".", 1)[0]
                    if base == code.upper():
                        cands.append("us" + sym)
    except Exception:
        pass
    for suf in (".OQ", ".N", ".AM", ".PS", ""):
        cand = f"us{code}{suf}"
        if cand not in cands:
            cands.append(cand)
    return cands


def fetch_naver_kr(code: str, start_ymd: str, end_ymd: str):
    url = f"https://api.finance.naver.com/siseJson.naver?symbol={code}&requestType=1&startTime={start_ymd}&endTime={end_ymd}&timeframe=day"
    try:
        rows = ast.literal_eval(http_get_text(url, timeout=12).strip())
        bars = []
        for row in rows[1:]:
            if len(row) < 6:
                continue
            d = str(row[0]).strip()
            dt = f"{d[:4]}-{d[4:6]}-{d[6:8]}"
            o, h, l, c, v = float(row[1]), float(row[2]), float(row[3]), float(row[4]), int(row[5])
            if c > 0:
                bars.append((dt, round(o, 4), round(h, 4), round(l, 4), round(c, 4), v))
        return bars if len(bars) >= 5 else None
    except Exception:
        return None


def fetch_naver_jp(sym: str, start_ymd: str, end_ymd: str):
    url = f"https://api.stock.naver.com/chart/foreign/item/{sym}/day?startDateTime={start_ymd}0000&endDateTime={end_ymd}0000"
    try:
        rows = json.loads(http_get_text(url, timeout=12))
        bars = []
        for row in rows:
            d = str(row.get("localDate", ""))
            if len(d) != 8:
                continue
            dt = f"{d[:4]}-{d[4:6]}-{d[6:8]}"
            o = float(row.get("openPrice") or 0)
            h = float(row.get("highPrice") or 0)
            l = float(row.get("lowPrice") or 0)
            c = float(row.get("closePrice") or 0)
            v = int(row.get("accumulatedTradingVolume") or 0)
            if c > 0:
                bars.append((dt, round(o, 4), round(h, 4), round(l, 4), round(c, 4), v))
        bars.sort(key=lambda x: x[0])
        return bars if len(bars) >= 5 else None
    except Exception:
        return None


def calc_rsi_series(closes, period=14):
    n = len(closes)
    out = [50.0] * n
    for i in range(period, n):
        g, l = 0.0, 0.0
        for j in range(i - period + 1, i + 1):
            d = closes[j] - closes[j - 1]
            if d > 0:
                g += d
            else:
                l -= d
        out[i] = 100.0 - 100.0 / (1.0 + (g / l)) if l > 0 else 100.0
    return out


def detect_exit_patterns(bars, closes, highs, lows, vols, ma5_arr, ma20_arr, ma60_arr, rsi_arr, pos_52w, chg_20d, avg_vol_20):
    n = len(bars)
    patterns = []
    markers = {"neckline": None, "support_break": None, "double_top_pts": []}
    if n < 30:
        return patterns, markers

    c = closes[-1]
    is_elevated = (pos_52w >= 65) or (chg_20d is not None and chg_20d >= 20)

    # 1. 双顶 / M 头检测
    win = min(75, n)
    w_start = n - win
    swing_highs = []
    for i in range(w_start + 3, n - 2):
        h = highs[i]
        if h >= max(highs[i - 3:i]) and h >= max(highs[i + 1:min(n, i + 4)]):
            swing_highs.append((i, h))

    mtop_found = False
    if len(swing_highs) >= 2:
        top_cands = sorted(swing_highs, key=lambda x: x[1], reverse=True)[:5]
        for a_idx in range(len(top_cands)):
            for b_idx in range(a_idx + 1, len(top_cands)):
                i1, h1 = top_cands[a_idx]
                i2, h2 = top_cands[b_idx]
                if i1 > i2:
                    i1, h1, i2, h2 = i2, h2, i1, h1
                if i2 - i1 < 10:
                    continue
                if abs(h1 - h2) / max(h1, h2) <= 0.055 and max(h1, h2) >= max(highs[w_start:]) * 0.94:
                    neckline = min(lows[i1:i2 + 1])
                    dip_pct = (max(h1, h2) - neckline) / max(h1, h2) * 100.0
                    if dip_pct >= 5.0 and (n - 1 - i2) <= 30:
                        markers["neckline"] = round(neckline, 3)
                        markers["double_top_pts"] = [bars[i1][0], bars[i2][0]]
                        if c < neckline * 0.995:
                            patterns.append({
                                "tag": "🚨 双顶(M头)跌破颈线", "severity": "high", "penalty": -18,
                                "detail": f"双顶高点 {h1:.2f}（{bars[i1][0][5:]}）与 {h2:.2f}（{bars[i2][0][5:]}），现价 {c:.2f} 已有效跌破颈线 {neckline:.2f}，经典顶部反转跑路形态！",
                            })
                            mtop_found = True
                        elif c <= neckline * 1.04 and c < h2 * 0.95:
                            patterns.append({
                                "tag": "⚠️ 疑似双顶(M头)逼近颈线", "severity": "med", "penalty": -9,
                                "detail": f"右顶 {h2:.2f}（{bars[i2][0][5:]}）受阻回落，现价 {c:.2f} 逼近颈线支撑 {neckline:.2f}，一旦放量跌破颈线需果断离场。",
                            })
                            mtop_found = True
                        break
            if mtop_found:
                break

    # 2. 二次破位 / 放量失守60日生命线
    ma20_breaks = [i for i in range(max(20, n - 25), n) if closes[i] < ma20_arr[i] and closes[i - 1] >= ma20_arr[i - 1]]
    recent_2nd_low_break = False
    if n >= 35:
        prior_low = min(lows[n - 30:n - 6])
        if c < prior_low * 0.992 and max(closes[n - 12:n - 2]) > prior_low * 1.04 and pos_52w >= 45:
            recent_2nd_low_break = True
            markers["support_break"] = round(prior_low, 3)

    if len(ma20_breaks) >= 2 and c < ma20_arr[-1] and (n - 1 - ma20_breaks[-1]) <= 4 and pos_52w >= 50:
        patterns.append({
            "tag": "🚨 二次跌破20日线破位", "severity": "high", "penalty": -14,
            "detail": f"近 25 日内已第 {len(ma20_breaks)} 次跌破 MA20（{ma20_arr[-1]:.2f}），反抽失败二次破位，上升趋势明显转弱。",
        })
    elif recent_2nd_low_break:
        patterns.append({
            "tag": "🚨 二次破位跌穿前低支撑", "severity": "high", "penalty": -14,
            "detail": f"反抽无力后现价 {c:.2f} 跌穿近月关键低点支撑 {markers['support_break']:.2f}，形成破位下行结构。",
        })
    elif n >= 62 and closes[-1] < ma60_arr[-1] * 0.99 and closes[-4] >= ma60_arr[-4] and vols[-1] > avg_vol_20 * 1.2:
        patterns.append({
            "tag": "🚨 放量失守60日生命线", "severity": "high", "penalty": -12,
            "detail": f"现价 {c:.2f} 放量有效跌破 MA60 生命线（{ma60_arr[-1]:.2f}），中期多头趋势破坏。",
        })

    # 3. 高位巨量长阴 / 墓碑线
    if is_elevated:
        for i in range(n - 5, n):
            o, h, l, cl, v = bars[i][1], bars[i][2], bars[i][3], bars[i][4], bars[i][5]
            day_ret = (cl / closes[i - 1] - 1.0) * 100.0
            body = abs(cl - o)
            upper_wick = h - max(o, cl)
            vr = v / avg_vol_20 if avg_vol_20 > 0 else 1.0
            if vr >= 1.75 and day_ret <= -3.5:
                patterns.append({
                    "tag": "🚨 高位巨量长阴出货", "severity": "high", "penalty": -12,
                    "detail": f"{bars[i][0]} 处于高位出现 {day_ret:+.1f}% 放量大阴线（成交量达均量 {vr:.1f} 倍），典型主力集中派发信号！",
                })
                break
            elif vr >= 1.75 and upper_wick > max(body * 1.6, cl * 0.025) and day_ret <= 1.0:
                patterns.append({
                    "tag": "⚠️ 高位放量长上影/墓碑线", "severity": "med", "penalty": -9,
                    "detail": f"{bars[i][0]} 冲高回落收出放量长上影线（量比 {vr:.1f}x），上方抛压沉重、谨防见顶。",
                })
                break

    # 4. 高位价升 RSI / 量能顶背离
    if n >= 40 and pos_52w >= 70:
        recent_hi_i = max(range(n - 12, n), key=lambda i: highs[i])
        prior_hi_i = max(range(n - 40, n - 12), key=lambda i: highs[i])
        if highs[recent_hi_i] > highs[prior_hi_i] * 1.015:
            if rsi_arr[recent_hi_i] <= rsi_arr[prior_hi_i] - 5.5:
                patterns.append({
                    "tag": "⚠️ 高位 RSI 顶背离", "severity": "med", "penalty": -8,
                    "detail": f"股价创阶段新高（{highs[recent_hi_i]:.2f} > {highs[prior_hi_i]:.2f}），但 RSI 走低（{rsi_arr[recent_hi_i]:.1f} < {rsi_arr[prior_hi_i]:.1f}），动能衰竭。",
                })
            elif vols[recent_hi_i] < vols[prior_hi_i] * 0.65 and vols[prior_hi_i] > avg_vol_20:
                patterns.append({
                    "tag": "⚠️ 高位价升量缩顶背离", "severity": "med", "penalty": -7,
                    "detail": "股价创新高但成交量明显萎缩（不足前高量能 65%），缺乏增量大资金接力。",
                })

    # 5. 欧奈尔机构连续派发日
    if pos_52w >= 60 or (chg_20d is not None and chg_20d >= 15):
        dist_days = sum(
            1 for i in range(max(1, n - 20), n)
            if (closes[i] / closes[i - 1] - 1.0) * 100.0 <= -0.5 and vols[i] > vols[i - 1] and vols[i] >= avg_vol_20 * 0.9
        )
        if dist_days >= 4:
            patterns.append({
                "tag": f"🚨 机构连续派发({dist_days}日放量跌)", "severity": "high", "penalty": -10,
                "detail": f"近 20 个交易日处于高位且累计出现 {dist_days} 个放量下跌派发日（≥4 日为欧奈尔经典见顶警戒线）。",
            })

    # 6. 高位均线死叉或极端乖离
    if n >= 25 and pos_52w >= 72:
        if ma5_arr[-1] < ma20_arr[-1] and ma5_arr[-4] >= ma20_arr[-4]:
            patterns.append({
                "tag": "⚠️ 高位MA5/MA20死叉", "severity": "med", "penalty": -6,
                "detail": f"高位区域 5 日线（{ma5_arr[-1]:.2f}）下穿 20 日线（{ma20_arr[-1]:.2f}），短线趋势转空。",
            })
        elif ma60_arr[-1] > 0 and (c / ma60_arr[-1] - 1.0) * 100.0 >= 38:
            bias = (c / ma60_arr[-1] - 1.0) * 100.0
            patterns.append({
                "tag": f"⚠️ 极端正乖离(+{bias:.0f}%)", "severity": "med", "penalty": -6,
                "detail": f"现价偏离 60 日均线高达 +{bias:.1f}%，短期拉升过急、回撤压力大。",
            })

    return patterns, markers


def reestimate_hist_pct(val, min_v, max_v, base_val, base_pct):
    """Estimate historical percentile when price shifts by a ratio (for T-1 / T-5 lookback)."""
    if val is None or base_pct is None or base_val is None or base_val <= 0:
        return base_pct
    if min_v is not None and max_v is not None and max_v > min_v:
        if val <= min_v:
            return 0.0
        if val >= max_v:
            return 100.0
        # Smooth adjustment relative to historical span
        delta_pct = (val - base_val) / (max_v - min_v) * 100.0
        return round(max(0.0, min(100.0, base_pct + delta_pct)), 1)
    return base_pct


def evaluate_snapshot(item: dict, bars: list, fund: dict, price_ratio: float = 1.0):
    """Evaluate zero-base-score & all metrics on any bars slice (T, T-1, or T-5)."""
    closes = [b[4] for b in bars]
    highs = [b[2] for b in bars]
    lows = [b[3] for b in bars]
    vols = [b[5] for b in bars]
    n = len(bars)

    last_dt = bars[-1][0]
    c = closes[-1]
    prev = closes[-2] if n >= 2 else c
    chg_1d = (c / prev - 1.0) * 100.0 if prev > 0 else 0.0
    chg_5d = (c / closes[-6] - 1.0) * 100.0 if n >= 6 and closes[-6] > 0 else None
    chg_20d = (c / closes[-21] - 1.0) * 100.0 if n >= 21 and closes[-21] > 0 else None
    chg_60d = (c / closes[-61] - 1.0) * 100.0 if n >= 61 and closes[-61] > 0 else None

    ma5_arr = [sum(closes[max(0, i - 4):i + 1]) / min(i + 1, 5) for i in range(n)]
    ma20_arr = [sum(closes[max(0, i - 19):i + 1]) / min(i + 1, 20) for i in range(n)]
    ma60_arr = [sum(closes[max(0, i - 59):i + 1]) / min(i + 1, 60) for i in range(n)]
    rsi_arr = calc_rsi_series(closes, 14)

    ma20, ma60 = ma20_arr[-1], ma60_arr[-1]
    ma120 = sum(closes[-120:]) / 120.0 if n >= 120 else ma60
    rsi14 = rsi_arr[-1]

    hi_52w = max(highs[-250:])
    lo_52w = min(lows[-250:])
    pos_52w = ((c - lo_52w) / (hi_52w - lo_52w) * 100.0) if hi_52w > lo_52w else 50.0

    # 3个月（91自然日）与 1年（365自然日）区间高低点回撤/涨幅统计
    try:
        d_last = datetime.date.fromisoformat(last_dt[:10])
        cut_3m = (d_last - datetime.timedelta(days=91)).strftime("%Y-%m-%d")
        cut_1y = (d_last - datetime.timedelta(days=365)).strftime("%Y-%m-%d")
        bars_3m = [b for b in bars if b[0] >= cut_3m] or bars[-63:]
        bars_1y = [b for b in bars if b[0] >= cut_1y] or bars[-252:]
    except Exception:
        bars_3m = bars[-63:]
        bars_1y = bars[-252:]

    b_hi_3m = max(bars_3m, key=lambda b: b[2])
    b_lo_3m = min(bars_3m, key=lambda b: b[3])
    hi_3m, hi_3m_dt = b_hi_3m[2], b_hi_3m[0]
    lo_3m, lo_3m_dt = b_lo_3m[3], b_lo_3m[0]
    dd_3m_hi = ((c / hi_3m - 1.0) * 100.0) if hi_3m > 0 else 0.0
    up_3m_lo = ((c / lo_3m - 1.0) * 100.0) if lo_3m > 0 else 0.0

    b_hi_1y = max(bars_1y, key=lambda b: b[2])
    b_lo_1y = min(bars_1y, key=lambda b: b[3])
    hi_1y, hi_1y_dt = b_hi_1y[2], b_hi_1y[0]
    lo_1y, lo_1y_dt = b_lo_1y[3], b_lo_1y[0]
    dd_1y_hi = ((c / hi_1y - 1.0) * 100.0) if hi_1y > 0 else 0.0
    up_1y_lo = ((c / lo_1y - 1.0) * 100.0) if lo_1y > 0 else 0.0

    avg_vol_20 = sum(vols[-21:-1]) / max(1, len(vols[-21:-1])) if n >= 21 else (sum(vols) / max(1, n))
    vol_ratio = (vols[-1] / avg_vol_20) if avg_vol_20 > 0 else 1.0

    up_vol, dn_vol = 0.0, 0.0
    for i in range(max(1, n - 20), n):
        if closes[i] >= closes[i - 1]:
            up_vol += vols[i]
        else:
            dn_vol += vols[i]
    ud_ratio = (up_vol / dn_vol) if dn_vol > 0 else (2.0 if up_vol > 0 else 1.0)

    f = fund or {}
    pe_base = f.get("pe") if f.get("pe") is not None else item.get("csv_pe_ttm")
    pb_base = f.get("pb") if f.get("pb") is not None else item.get("csv_pb")
    pe = round(pe_base * price_ratio, 2) if (pe_base is not None and pe_base > 0) else pe_base
    pb = round(pb_base * price_ratio, 2) if (pb_base is not None and pb_base > 0) else pb_base
    pe_pct = reestimate_hist_pct(pe, f.get("pe_min"), f.get("pe_max"), pe_base, f.get("pe_pct")) if price_ratio != 1.0 else f.get("pe_pct")
    pb_pct = reestimate_hist_pct(pb, f.get("pb_min"), f.get("pb_max"), pb_base, f.get("pb_pct")) if price_ratio != 1.0 else f.get("pb_pct")

    div_y = f.get("div_yield") if f.get("div_yield") is not None else item.get("csv_div_yield")
    bb_y = f.get("buyback_yield")
    sh_y = f.get("shareholder_yield")
    if sh_y is None and div_y is not None:
        sh_y = round(div_y, 2)

    reasons = []

    # 支柱 1：PE/PB 自身5年历史相对估值 + 绝对估值辅助（正向最高 +30）
    s_val = 0.0
    if pb_pct is not None:
        if pb_pct <= 10:
            s_val += 14
            reasons.append({"pillar": "PE/PB估值", "delta": 14, "kind": "pos", "text": f"PB={pb}x 处于自身5年历史倒数 {pb_pct:.0f}%（≤10%极低位，历史区间 {f.get('pb_min')}–{f.get('pb_max')}x）"})
        elif pb_pct <= 25:
            s_val += 9
            reasons.append({"pillar": "PE/PB估值", "delta": 9, "kind": "pos", "text": f"PB={pb}x 处于自身5年历史 {pb_pct:.0f}% 低位区（历史区间 {f.get('pb_min')}–{f.get('pb_max')}x）"})
        elif pb_pct <= 40:
            s_val += 4
            reasons.append({"pillar": "PE/PB估值", "delta": 4, "kind": "pos", "text": f"PB={pb}x 处于自身5年历史 {pb_pct:.0f}% 偏低区"})
        elif pb_pct >= 85:
            s_val -= 7
            reasons.append({"pillar": "PE/PB估值", "delta": -7, "kind": "neg", "text": f"PB={pb}x 处于自身5年历史 {pb_pct:.0f}% 高估区（≥85%）"})
        else:
            reasons.append({"pillar": "PE/PB估值", "delta": 0, "kind": "neu", "text": f"PB={pb}x（自身5年历史 {pb_pct:.0f}% 分位，中性）"})

    if pe_pct is not None:
        if pe_pct <= 10:
            s_val += 12
            reasons.append({"pillar": "PE/PB估值", "delta": 12, "kind": "pos", "text": f"PE={pe}x 处于自身5年历史倒数 {pe_pct:.0f}%（≤10%极低位，历史区间 {f.get('pe_min')}–{f.get('pe_max')}x）"})
        elif pe_pct <= 25:
            s_val += 7
            reasons.append({"pillar": "PE/PB估值", "delta": 7, "kind": "pos", "text": f"PE={pe}x 处于自身5年历史 {pe_pct:.0f}% 低位区（历史区间 {f.get('pe_min')}–{f.get('pe_max')}x）"})
        elif pe_pct <= 40:
            s_val += 3
            reasons.append({"pillar": "PE/PB估值", "delta": 3, "kind": "pos", "text": f"PE={pe}x 处于自身5年历史 {pe_pct:.0f}% 偏低区"})
        elif pe_pct >= 85:
            s_val -= 7
            reasons.append({"pillar": "PE/PB估值", "delta": -7, "kind": "neg", "text": f"PE={pe}x 处于自身5年历史 {pe_pct:.0f}% 高估区（≥85%）"})
        else:
            reasons.append({"pillar": "PE/PB估值", "delta": 0, "kind": "neu", "text": f"PE={pe}x（自身5年历史 {pe_pct:.0f}% 分位，中性）"})

    if pe is not None and 0 < pe <= 15:
        s_val += 2
        reasons.append({"pillar": "PE/PB估值", "delta": 2, "kind": "pos", "text": f"绝对 PE-TTM = {pe:.1f}x（≤15x，绝对估值便宜）"})
    elif (pe is not None and pe > 60) or item.get("csv_pe_loss"):
        s_val -= 5
        reasons.append({"pillar": "PE/PB估值", "delta": -5, "kind": "neg", "text": f"当前绝对 PE {'亏损' if item.get('csv_pe_loss') else f'{pe:.1f}x（>60x偏贵）'}，缺乏盈利估值保护"})

    if pb is not None and 0 < pb <= 1.5:
        s_val += 2
        reasons.append({"pillar": "PE/PB估值", "delta": 2, "kind": "pos", "text": f"绝对 PB = {pb:.2f}x（≤1.5x，低市净率安全边际）"})
    s_val = round(s_val, 1)

    # 支柱 2：股东回报率（正向最高 +20，增发扣分）
    s_sh = 0.0
    if sh_y is not None:
        div_txt = f"分红 {div_y:.2f}%" if div_y is not None else "分红 0%"
        bb_txt = f"净回购 {bb_y:+.2f}%" if bb_y is not None else "回购未披露"
        if sh_y >= 8.0:
            s_sh += 20
            reasons.append({"pillar": "股东回报率", "delta": 20, "kind": "pos", "text": f"总股东回报率高达 {sh_y:+.2f}%（{div_txt}，{bb_txt}）——顶级现金回馈能力！"})
        elif sh_y >= 5.0:
            s_sh += 15
            reasons.append({"pillar": "股东回报率", "delta": 15, "kind": "pos", "text": f"总股东回报率 {sh_y:+.2f}%（{div_txt}，{bb_txt}）——优秀股东回馈"})
        elif sh_y >= 3.0:
            s_sh += 10
            reasons.append({"pillar": "股东回报率", "delta": 10, "kind": "pos", "text": f"总股东回报率 {sh_y:+.2f}%（{div_txt}，{bb_txt}）——稳健分红/回购"})
        elif sh_y >= 1.0:
            s_sh += 5
            reasons.append({"pillar": "股东回报率", "delta": 5, "kind": "pos", "text": f"总股东回报率 {sh_y:+.2f}%（{div_txt}，{bb_txt}）"})
        else:
            reasons.append({"pillar": "股东回报率", "delta": 0, "kind": "neu", "text": f"总股东回报率 {sh_y:+.2f}%（{div_txt}，{bb_txt}）"})

    if bb_y is not None:
        if bb_y <= -5.0:
            s_sh -= 10
            reasons.append({"pillar": "股东回报率", "delta": -10, "kind": "neg", "text": f"⚠️ 存在大幅增发/股权稀释（净回购率 {bb_y:.2f}% ≤ -5%，摊薄老股东权益）"})
        elif bb_y <= -2.0:
            s_sh -= 5
            reasons.append({"pillar": "股东回报率", "delta": -5, "kind": "neg", "text": f"⚠️ 存在持续增发/激励稀释（净回购率 {bb_y:.2f}%，扣分警示）"})
    s_sh = round(s_sh, 1)

    # 支柱 3：价格高低位（正向最高 +20）
    s_pos = 0.0
    if pos_52w <= 20:
        s_pos += 12
        reasons.append({"pillar": "价格高低位", "delta": 12, "kind": "pos", "text": f"52 周价格分位仅 {pos_52w:.1f}%（≤20% 极低位区）"})
    elif pos_52w <= 35:
        s_pos += 8
        reasons.append({"pillar": "价格高低位", "delta": 8, "kind": "pos", "text": f"52 周价格分位 {pos_52w:.1f}%（20%–35% 底部区间）"})
    elif pos_52w <= 55:
        s_pos += 4
        reasons.append({"pillar": "价格高低位", "delta": 4, "kind": "pos", "text": f"52 周价格分位 {pos_52w:.1f}%（中低位安全区）"})
    elif pos_52w >= 88:
        s_pos -= 8
        reasons.append({"pillar": "价格高低位", "delta": -8, "kind": "neg", "text": f"52 周价格分位高达 {pos_52w:.1f}%（≥88% 贴近一年最高点）"})

    if chg_20d is not None:
        if -25 <= chg_20d <= -5:
            s_pos += 8
            reasons.append({"pillar": "价格高低位", "delta": 8, "kind": "pos", "text": f"近 20 日回踩 {chg_20d:+.1f}%（消化浮筹、提升买点赔率）"})
        elif chg_20d >= 35:
            s_pos -= 8
            reasons.append({"pillar": "价格高低位", "delta": -8, "kind": "neg", "text": f"近 20 日暴涨 {chg_20d:+.1f}%（≥+35% 短期涨太多警惕回吐）"})
    s_pos = round(s_pos, 1)

    # 支柱 4：筹码面 + 6 大逃顶图形（正向最高 +30，逃顶重罚）
    s_chip = 0.0
    if ud_ratio >= 1.8:
        s_chip += 15
        reasons.append({"pillar": "筹码与图形", "delta": 15, "kind": "pos", "text": f"20 日涨跌量比 = {ud_ratio:.2f}x（≥1.8x，上涨放量/下跌缩量，大资金强吸筹）"})
    elif ud_ratio >= 1.3:
        s_chip += 10
        reasons.append({"pillar": "筹码与图形", "delta": 10, "kind": "pos", "text": f"20 日涨跌量比 = {ud_ratio:.2f}x（1.3–1.8x，大资金温和吸筹）"})
    elif ud_ratio >= 1.1:
        s_chip += 5
        reasons.append({"pillar": "筹码与图形", "delta": 5, "kind": "pos", "text": f"20 日涨跌量比 = {ud_ratio:.2f}x（买盘略占优）"})
    elif ud_ratio < 0.75:
        s_chip -= 10
        reasons.append({"pillar": "筹码与图形", "delta": -10, "kind": "neg", "text": f"20 日涨跌量比仅 {ud_ratio:.2f}x（<0.75x，下跌放量/大资金明显出货）"})

    if c >= ma20 and c >= ma60 * 0.95:
        s_chip += 8
        reasons.append({"pillar": "筹码与图形", "delta": 8, "kind": "pos", "text": f"现价 {c:.2f} 站稳 MA20（{ma20:.2f}）与 MA60（{ma60:.2f}）上方，多头结构良好"})

    if 35 <= rsi14 <= 65:
        s_chip += 7
        reasons.append({"pillar": "筹码与图形", "delta": 7, "kind": "pos", "text": f"RSI-14 = {rsi14:.1f}（35–65 健康蓄势区，无过热风险）"})
    elif rsi14 >= 78:
        s_chip -= 6
        reasons.append({"pillar": "筹码与图形", "delta": -6, "kind": "neg", "text": f"RSI-14 = {rsi14:.1f}（≥78 严重超买，随时回调）"})

    exit_patterns, chart_markers = detect_exit_patterns(
        bars, closes, highs, lows, vols, ma5_arr, ma20_arr, ma60_arr, rsi_arr, pos_52w, chg_20d, avg_vol_20
    )
    for ep in exit_patterns:
        s_chip += ep["penalty"]
        reasons.append({"pillar": "高位逃顶警报", "delta": ep["penalty"], "kind": "neg", "text": f"{ep['tag']}：{ep['detail']}"})

    s_chip = round(s_chip, 1)
    total_score = round(s_val + s_sh + s_pos + s_chip, 1)
    high_sev_exits = [p for p in exit_patterns if p["severity"] == "high"]
    exit_tags = [p["tag"] for p in exit_patterns]

    signal = "中性观察"
    advice = "当前既无明显历史低估+吸筹买点，也未触发明确逃顶破位图形，建议维持观察。"
    if high_sev_exits:
        signal = "🚨 高位破位/逃顶预警"
        advice = f"已触发经典逃顶/跑路图形（{'；'.join(exit_tags[:3])}）！操作参考：切忌恋战或高位抄底，持仓者应优先按纪律分批减仓/止盈离场。"
    elif exit_patterns or (chg_20d is not None and chg_20d >= 35 and rsi14 >= 72):
        signal = "⚠️ 高位警惕/谨防见顶"
        advice = f"高位过热或出现滞涨背离信号（{'；'.join(exit_tags[:3]) if exit_tags else '短期涨幅过大+RSI超买'}）。操作参考：严禁追高！持仓者建议上移止盈线至 5 日/10 日线或双顶颈线。"
    elif total_score >= 58 and ud_ratio >= 1.2 and pos_52w <= 60:
        signal = "🎯 历史低估+吸筹买点"
        advice = "同时满足「自身5年历史 PE/PB 低分位 / 股东回报优 / 低位大资金吸筹」多维共振！操作参考：可重点观察回踩 MA20 不破或温和放量突破整理平台时分批建仓。"
    elif total_score >= 42 and ud_ratio >= 1.1:
        signal = "✅ 价值+筹码偏强"
        advice = "相对历史估值、股东回报与资金流向整体占优，适合纳入核心观察池逢回踩跟踪。"
    elif ud_ratio < 0.72 and chg_20d is not None and chg_20d <= -10:
        signal = "🛑 资金派发·规避接刀"
        advice = "近 20 日下跌放量（大资金持续流出），即使估值看似便宜也切忌盲目接飞刀，须等待放量止跌筑底。"

    return {
        "code": item["code"],
        "name": item["name"],
        "market": item["market"],
        "asset_type": item["asset_type"],
        "industry": item["industry"],
        "last_date": last_dt,
        "close": round(c, 3),
        "chg_1d": round(chg_1d, 2),
        "chg_5d": round(chg_5d, 2) if chg_5d is not None else None,
        "chg_20d": round(chg_20d, 2) if chg_20d is not None else None,
        "chg_60d": round(chg_60d, 2) if chg_60d is not None else None,
        "vol_ratio": round(vol_ratio, 2),
        "ud_vol_ratio": round(ud_ratio, 2),
        "pos_52w": round(pos_52w, 1),
        "hi_52w": round(hi_52w, 3),
        "lo_52w": round(lo_52w, 3),
        "hi_3m": round(hi_3m, 3), "hi_3m_dt": hi_3m_dt,
        "lo_3m": round(lo_3m, 3), "lo_3m_dt": lo_3m_dt,
        "dd_3m_hi": round(dd_3m_hi, 2),
        "up_3m_lo": round(up_3m_lo, 2),
        "hi_1y": round(hi_1y, 3), "hi_1y_dt": hi_1y_dt,
        "lo_1y": round(lo_1y, 3), "lo_1y_dt": lo_1y_dt,
        "dd_1y_hi": round(dd_1y_hi, 2),
        "up_1y_lo": round(up_1y_lo, 2),
        "ma20": round(ma20, 3),
        "ma60": round(ma60, 3),
        "ma120": round(ma120, 3),
        "rsi14": round(rsi14, 1),
        "pe": pe, "pe_pct": pe_pct,
        "pb": pb, "pb_pct": pb_pct,
        "div_yield": div_y, "buyback_yield": bb_y, "shareholder_yield": sh_y,
        "score": total_score,
        "score_val": s_val,
        "score_sh": s_sh,
        "score_pos": s_pos,
        "score_chip": s_chip,
        "exit_tags": exit_tags,
        "has_high_exit": bool(high_sev_exits),
        "signal": signal,
        "reasons": reasons,
        "advice": advice,
        "markers": chart_markers,
    }


def explain_weekly_change(now: dict, prev1w: dict) -> str:
    """Plain-Chinese explanation of WHY a stock's score/rank jumped or plunged vs 1 week ago."""
    if not prev1w:
        return "新上市/样本不足一周"
    parts = []
    # Exit alert flip
    if prev1w["exit_tags"] and not now["exit_tags"]:
        parts.append("✅ 高位逃顶警报已解除")
    elif now["exit_tags"] and not prev1w["exit_tags"]:
        parts.append(f"新触发{now['exit_tags'][0]}")
    elif len(now["exit_tags"]) > len(prev1w["exit_tags"]):
        parts.append(f"新增{now['exit_tags'][0]}")

    # UD volume ratio shift (smart money burying / distributing)
    du = now["ud_vol_ratio"] - prev1w["ud_vol_ratio"]
    if du >= 0.45 and now["score_chip"] > prev1w["score_chip"]:
        parts.append(f"大资金放量埋伏(UD {prev1w['ud_vol_ratio']:.2f}→{now['ud_vol_ratio']:.2f}x)")
    elif du <= -0.45 and now["score_chip"] < prev1w["score_chip"]:
        parts.append(f"筹码转弱出货(UD {prev1w['ud_vol_ratio']:.2f}→{now['ud_vol_ratio']:.2f}x)")

    # Valuation shift
    dv = now["score_val"] - prev1w["score_val"]
    if dv >= 3:
        parts.append(f"估值跌出更低分位(估值+{dv:.0f})")
    elif dv <= -3:
        parts.append(f"上涨致估值变贵(估值{dv:+.0f})")

    # Price position shift
    dp = now["score_pos"] - prev1w["score_pos"]
    if dp >= 4:
        parts.append(f"回踩低位更安全(位置+{dp:.0f})")
    elif dp <= -4:
        parts.append(f"短线拉高逼近高位(位置{dp:+.0f})")

    # Trend reclaim / break
    dc = now["score_chip"] - prev1w["score_chip"]
    if not parts:
        if dc >= 6:
            parts.append(f"均线/筹码结构转强(图形+{dc:.0f})")
        elif dc <= -6:
            parts.append(f"均线/强弱结构转弱(图形{dc:+.0f})")
        else:
            ds = now["score"] - prev1w["score"]
            parts.append(f"综合净分较上周 {ds:+.1f} 分")

    return "；".join(parts[:2])


def compute_with_lookbacks(item: dict, bars: list, fund: dict):
    now = evaluate_snapshot(item, bars, fund, price_ratio=1.0)
    prev1d = None
    prev1w = None
    if len(bars) >= 10:
        r1d = bars[-2][4] / bars[-1][4] if bars[-1][4] > 0 else 1.0
        prev1d = evaluate_snapshot(item, bars[:-1], fund, price_ratio=r1d)
    if len(bars) >= 15:
        r1w = bars[-6][4] / bars[-1][4] if bars[-1][4] > 0 else 1.0
        prev1w = evaluate_snapshot(item, bars[:-5], fund, price_ratio=r1w)

    now["score_1d_ago"] = prev1d["score"] if prev1d else None
    now["score_delta_1d"] = round(now["score"] - prev1d["score"], 1) if prev1d else 0.0
    now["score_1w_ago"] = prev1w["score"] if prev1w else None
    now["score_delta_1w"] = round(now["score"] - prev1w["score"], 1) if prev1w else 0.0
    now["had_exit_1w"] = bool(prev1w and prev1w["exit_tags"])
    now["exit_tags_1w"] = prev1w["exit_tags"] if prev1w else []
    now["change_reason_1w"] = explain_weekly_change(now, prev1w)
    now["bars"] = [list(b) for b in bars[-255:]]
    # Helper sort keys for historical ranking
    now["_sort_1d"] = (prev1d["score"], prev1d["shareholder_yield"] or 0, prev1d["ud_vol_ratio"]) if prev1d else None
    now["_sort_1w"] = (prev1w["score"], prev1w["shareholder_yield"] or 0, prev1w["ud_vol_ratio"]) if prev1w else None
    return now


def main() -> int:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    DOCS_DIR.mkdir(parents=True, exist_ok=True)
    if not WATCHLIST_CSV.exists():
        print(f"ERROR: {WATCHLIST_CSV} missing")
        return 1

    if FETCH_FUND_PY.exists():
        subprocess.run([sys.executable, str(FETCH_FUND_PY)], check=False)

    fund_cache = {}
    if FUND_CACHE_PATH.exists():
        try:
            fund_cache = json.loads(FUND_CACHE_PATH.read_text(encoding="utf-8"))
        except Exception:
            fund_cache = {}

    cst = datetime.timezone(datetime.timedelta(hours=8))
    now_cst = datetime.datetime.now(cst)
    today = now_cst.date()
    start_ymd = (today - datetime.timedelta(days=390)).strftime("%Y%m%d")
    end_ymd = (today + datetime.timedelta(days=1)).strftime("%Y%m%d")
    stale_cutoff = (today - datetime.timedelta(days=60)).strftime("%Y-%m-%d")

    items, seen = [], set()
    with WATCHLIST_CSV.open("r", encoding="utf-8-sig") as f:
        for idx, row in enumerate(csv.DictReader(f), start=2):
            code = (row.get("代码") or "").strip()
            if not code or code in seen:
                continue
            seen.add(code)
            sym, market, asset_type, provider = classify_row(row, idx)
            items.append({
                "row_idx": idx,
                "code": code,
                "name": (row.get("名称") or "").strip(),
                "yf_symbol": sym,
                "market": market,
                "asset_type": asset_type,
                "provider": provider,
                "industry": (row.get("所属行业") or "").strip().replace("-", ""),
                "csv_pe_ttm": parse_float(row.get("市盈率TTM")),
                "csv_pe_loss": (row.get("市盈率TTM") or "").strip() == "亏损",
                "csv_pb": parse_float(row.get("市净率")),
                "csv_div_yield": parse_float(row.get("股息率TTM")),
            })

    to_fetch = [it for it in items if it["provider"] != "none"]

    def worker(it):
        prov, sym = it["provider"], it["yf_symbol"]
        bars = None
        if prov == "tx_hk":
            bars = fetch_tx_kline("hkfqkline", sym)
        elif prov == "tx_cn":
            bars = fetch_tx_kline("fqkline", sym)
        elif prov == "tx_us":
            for cand in resolve_us_tx_symbol(sym):
                b = fetch_tx_kline("usfqkline", cand)
                if b and b[-1][0] >= stale_cutoff:
                    bars = b
                    break
        elif prov == "naver_kr":
            bars = fetch_naver_kr(sym, start_ymd, end_ymd)
        elif prov == "naver_jp":
            bars = fetch_naver_jp(sym, start_ymd, end_ymd)
        if not bars:
            return None
        return compute_with_lookbacks(it, bars, fund_cache.get(it["code"]))

    all_recs = []
    with ThreadPoolExecutor(max_workers=16) as ex:
        for fut in as_completed([ex.submit(worker, it) for it in to_fetch]):
            rec = fut.result()
            if rec:
                all_recs.append(rec)

    # Compute exact cross-sectional ranks across ALL equities at T, T-1, and T-5!
    equities = [r for r in all_recs if r["asset_type"] == "EQUITY"]
    etfs = [r for r in all_recs if r["asset_type"] == "ETF"]

    eq_sorted_now = sorted(equities, key=lambda x: (x["score"], x["shareholder_yield"] or 0, x["ud_vol_ratio"]), reverse=True)
    for idx, r in enumerate(eq_sorted_now, 1):
        r["rank_now"] = idx
        r["equity_total"] = len(equities)

    eq_1d = [r for r in equities if r["_sort_1d"] is not None]
    for idx, r in enumerate(sorted(eq_1d, key=lambda x: x["_sort_1d"], reverse=True), 1):
        r["rank_1d_ago"] = idx
    eq_1w = [r for r in equities if r["_sort_1w"] is not None]
    for idx, r in enumerate(sorted(eq_1w, key=lambda x: x["_sort_1w"], reverse=True), 1):
        r["rank_1w_ago"] = idx

    for r in all_recs:
        r.setdefault("rank_now", None)
        r.setdefault("equity_total", len(equities))
        r.setdefault("rank_1d_ago", None)
        r.setdefault("rank_1w_ago", None)
        r["rank_delta_1d"] = (r["rank_1d_ago"] - r["rank_now"]) if (r["rank_1d_ago"] and r["rank_now"]) else 0
        r["rank_delta_1w"] = (r["rank_1w_ago"] - r["rank_now"]) if (r["rank_1w_ago"] and r["rank_now"]) else 0
        r.pop("_sort_1d", None)
        r.pop("_sort_1w", None)

    mkt_summary = {}
    for r in equities:
        m = r["market"]
        d = mkt_summary.setdefault(m, {"count": 0, "up": 0, "down": 0, "avg_1d": 0.0})
        d["count"] += 1
        d["up"] += 1 if r["chg_1d"] > 0 else 0
        d["down"] += 1 if r["chg_1d"] < 0 else 0
        d["avg_1d"] += r["chg_1d"]
    for m, d in mkt_summary.items():
        d["avg_1d"] = round(d["avg_1d"] / max(1, d["count"]), 2)

    def strip_heavy(r):
        return {k: v for k, v in r.items() if k not in ("bars", "reasons", "advice", "markers")}

    eq_light = [strip_heavy(r) for r in equities]
    all_light = [strip_heavy(r) for r in all_recs]

    exit_alerts = sorted(
        [r for r in eq_light if r["exit_tags"] or (r["chg_20d"] is not None and r["chg_20d"] >= 35 and r["rsi14"] >= 72)],
        key=lambda x: (1 if x["has_high_exit"] else 0, len(x["exit_tags"]), -x["score"]),
        reverse=True,
    )[:15]

    buy_signals = sorted(
        [r for r in eq_light if not r["has_high_exit"] and r["score"] >= 35],
        key=lambda x: (x["score"], x["shareholder_yield"] or 0, x["ud_vol_ratio"]),
        reverse=True,
    )[:15]

    # NEW: 1-Week Biggest Rank Risers & Fallers + Cooled-Off Former Exit Alerts!
    rank_risers_1w = sorted(
        [r for r in eq_light if r["rank_delta_1w"] >= 15 and r["score_delta_1w"] >= 5],
        key=lambda x: (x["rank_delta_1w"], x["score_delta_1w"]),
        reverse=True,
    )[:12]
    rank_fallers_1w = sorted(
        [r for r in eq_light if r["rank_delta_1w"] <= -15 and r["score_delta_1w"] <= -5],
        key=lambda x: (x["rank_delta_1w"], x["score_delta_1w"]),
    )[:12]
    exit_cooled_1w = sorted(
        [r for r in eq_light if r["had_exit_1w"] and not r["exit_tags"]],
        key=lambda x: (x["score_delta_1w"], x["rank_delta_1w"]),
        reverse=True,
    )[:8]

    generated_at = now_cst.strftime("%Y-%m-%d %H:%M:%S (北京时间)")
    snapshot = {
        "generated_at": generated_at,
        "date": today.strftime("%Y-%m-%d"),
        "total_csv_rows": len(items),
        "fetched_count": len(all_recs),
        "equity_count": len(equities),
        "etf_count": len(etfs),
        "fundamentals_covered": sum(1 for r in eq_light if r["pe_pct"] is not None or r["pb_pct"] is not None),
        "market_summary": mkt_summary,
        "top_gainers_equities": sorted(eq_light, key=lambda x: x["chg_1d"], reverse=True)[:15],
        "top_losers_equities": sorted(eq_light, key=lambda x: x["chg_1d"])[:15],
        "drop_from_3m_high": sorted(eq_light, key=lambda x: x["dd_3m_hi"])[:15],
        "rise_from_3m_low": sorted(eq_light, key=lambda x: x["up_3m_lo"], reverse=True)[:15],
        "drop_from_1y_high": sorted(eq_light, key=lambda x: x["dd_1y_hi"])[:15],
        "rise_from_1y_low": sorted(eq_light, key=lambda x: x["up_1y_lo"], reverse=True)[:15],
        "volume_surges": sorted([r for r in eq_light if r["vol_ratio"] >= 1.8], key=lambda x: x["vol_ratio"], reverse=True)[:15],
        "buy_signals": buy_signals,
        "sell_alerts": exit_alerts,
        "rank_risers_1w": rank_risers_1w,
        "rank_fallers_1w": rank_fallers_1w,
        "exit_cooled_1w": exit_cooled_1w,
        "all_stocks": sorted(all_light, key=lambda x: (x["asset_type"], x["market"], -x["score"])),
    }

    LATEST_SNAP.write_text(json.dumps(snapshot, ensure_ascii=False, indent=2), encoding="utf-8")

    all_recs.sort(key=lambda x: (0 if x["asset_type"] == "EQUITY" else 1, -x["score"], -x["chg_1d"]))
    charts_payload = {
        "generated_at": generated_at,
        "date": today.strftime("%Y-%m-%d"),
        "market_summary": mkt_summary,
        "stocks": all_recs,
    }
    raw_safe = json.dumps(charts_payload, ensure_ascii=False, separators=(",", ":")).replace("</", "<\\/")

    tpl_path = REPO_DIR / "scripts" / "chart_template.html"
    html = tpl_path.read_text(encoding="utf-8").replace("__DATA_JSON__", raw_safe)
    (DOCS_DIR / "chart_report.html").write_text(html, encoding="utf-8")
    (DOCS_DIR / "index.html").write_text(html, encoding="utf-8")
    (DOCS_DIR / ".nojekyll").write_text("", encoding="utf-8")

    print(
        f"[{generated_at}] Built docs/chart_report.html ({len(html.encode('utf-8'))/1024:.1f} KB) "
        f"symbols={len(all_recs)} risers1w={len(rank_risers_1w)} fallers1w={len(rank_fallers_1w)} cooled={len(exit_cooled_1w)}"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
