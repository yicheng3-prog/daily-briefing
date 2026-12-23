#!/usr/bin/env python3
"""
从 StockAnalysis 公开财报比率页批量抓取 273+ 只自选正股的近 5 年历史估值与股东回报指标：
  - 历史 PE 分位% + 当前绝对 PE
  - 历史 PB 分位% + 当前绝对 PB
  - 历史 EV/EBIT 分位% + 当前绝对 EV/EBIT（自动透视净现金与债务）
  - 股东回报率 = 股息率 (Dividend Yield) + 净回购率 (Buyback Yield；负值=增发稀释)
  - EV/市值比（判断净现金厚薄或高负债）
输出至 data/fundamentals_cache.json（每周自动刷新，平时秒级复用并按当日收盘价动态微调）。
"""

import csv
import datetime
import json
import pathlib
import re
import sys
import time
import urllib.request
from concurrent.futures import ThreadPoolExecutor, as_completed

REPO_DIR = pathlib.Path(__file__).resolve().parent.parent
WATCHLIST_CSV = REPO_DIR / "watchlist.csv"
DATA_DIR = REPO_DIR / "data"
CACHE_PATH = DATA_DIR / "fundamentals_cache.json"

HEADERS = {
    "User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36",
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
}

SKIP_CODES = {
    "NASDAQ", "811143", "800716", "LIST2510", "LIST2211", "LIST2093",
    "GHLmain", "ACFmain", "BTCmain", "GCmain", "MGCmain", "CLmain",
    "HGmain", "ALImain", "10Ymain", ".SOX", ".TYX", ".VIX", ".N225", ".KOSPI",
    ".IXIC", ".SPX", ".HXC", "000300", "399006", "BTC", "HYPE", "XAUUSD", "USDindex",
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


def sa_url(code: str, market: str, quarterly: bool = True) -> str:
    q = "?p=quarterly" if quarterly else ""
    if market == "美股":
        slug = code.lower().replace(".", "-")
        return f"https://stockanalysis.com/stocks/{slug}/financials/ratios/{q}"
    if market == "港股":
        num = str(int(code)) if code.isdigit() else code
        return f"https://stockanalysis.com/quote/hkg/{num}/financials/ratios/{q}"
    if market == "A股":
        ex = "sha" if code.startswith(("6", "9")) else "she"
        return f"https://stockanalysis.com/quote/{ex}/{code}/financials/ratios/{q}"
    if market == "日股":
        return f"https://stockanalysis.com/quote/tyo/{code}/financials/ratios/{q}"
    if market == "韩股":
        return f"https://stockanalysis.com/quote/krx/{code}/financials/ratios/{q}"
    return ""


def parse_js_num_array(body: str, key: str):
    m = re.search(rf'\b{re.escape(key)}:\[([^\]]*)\]', body)
    if not m:
        return []
    raw = m.group(1)
    out = []
    for tok in raw.split(","):
        tok = tok.strip()
        if not tok or tok in ("null", "undefined", "NaN"):
            out.append(None)
        else:
            try:
                out.append(float(tok))
            except ValueError:
                out.append(None)
    return out


def compute_hist_stats(arr, positive_only=True):
    """Returns (current, percentile_0_100, min_val, max_val, sample_count). Lower pct = cheaper!"""
    if not arr:
        return None, None, None, None, 0
    cur = arr[0]
    valid = [x for x in arr if x is not None and (not positive_only or x > 0)]
    if cur is None or (positive_only and cur <= 0) or len(valid) < 3:
        return cur, None, (min(valid) if valid else None), (max(valid) if valid else None), len(valid)
    # Percentile rank: fraction of historical observations strictly less than current
    less = sum(1 for x in valid if x < cur)
    eq = sum(1 for x in valid if x == cur)
    # Use midpoint rank scaled to 0..100; if cur is strictly the minimum, pct = 0.0
    if cur <= min(valid):
        pct = 0.0
    elif cur >= max(valid):
        pct = 100.0
    else:
        pct = round((less + 0.5 * (eq - 1)) / max(1, len(valid) - 1) * 100.0, 1)
    return round(cur, 2), max(0.0, min(100.0, pct)), round(min(valid), 2), round(max(valid), 2), len(valid)


def fetch_one_fundamental(code: str, market: str):
    for quarterly in (True, False):
        url = sa_url(code, market, quarterly=quarterly)
        if not url:
            return None
        try:
            req = urllib.request.Request(url, headers=HEADERS)
            with urllib.request.urlopen(req, timeout=12) as resp:
                body = resp.read().decode("utf-8", "replace")
        except Exception:
            continue

        pe_arr = parse_js_num_array(body, "pe")
        pb_arr = parse_js_num_array(body, "pb")
        evebit_arr = parse_js_num_array(body, "evebit")
        ev_arr = parse_js_num_array(body, "ev")
        mcap_arr = parse_js_num_array(body, "marketcap")
        px_arr = parse_js_num_array(body, "lastCloseRatios")
        bb_arr = parse_js_num_array(body, "buybackyield")
        div_arr = parse_js_num_array(body, "dividendyield")

        # If quarterly had almost no data, retry annual
        non_empty = max(len([x for x in pe_arr if x]), len([x for x in pb_arr if x]), len([x for x in evebit_arr if x]))
        if quarterly and non_empty < 3:
            continue

        pe_cur, pe_pct, pe_min, pe_max, pe_n = compute_hist_stats(pe_arr, True)
        pb_cur, pb_pct, pb_min, pb_max, pb_n = compute_hist_stats(pb_arr, True)
        eb_cur, eb_pct, eb_min, eb_max, eb_n = compute_hist_stats(evebit_arr, True)

        # Latest dividend yield (TTM or latest non-null within last 4 quarters)
        div_y = None
        for v in div_arr[:4]:
            if v is not None:
                div_y = round(v * 100.0, 2)
                break
        bb_y = None
        for v in bb_arr[:2]:
            if v is not None:
                bb_y = round(v * 100.0, 2)
                break

        sh_y = None
        if div_y is not None or bb_y is not None:
            sh_y = round((div_y or 0.0) + (bb_y or 0.0), 2)

        ev_mcap_ratio = None
        if ev_arr and mcap_arr and ev_arr[0] and mcap_arr[0] and mcap_arr[0] > 0:
            ev_mcap_ratio = round(ev_arr[0] / mcap_arr[0], 2)

        ref_px = px_arr[0] if (px_arr and px_arr[0] and px_arr[0] > 0) else None

        return {
            "fetched_date": datetime.date.today().strftime("%Y-%m-%d"),
            "period": "quarterly" if quarterly else "annual",
            "ref_price": ref_px,
            "pe": pe_cur, "pe_pct": pe_pct, "pe_min": pe_min, "pe_max": pe_max, "pe_n": pe_n,
            "pb": pb_cur, "pb_pct": pb_pct, "pb_min": pb_min, "pb_max": pb_max, "pb_n": pb_n,
            "evebit": eb_cur, "evebit_pct": eb_pct, "evebit_min": eb_min, "evebit_max": eb_max, "evebit_n": eb_n,
            "div_yield": div_y,
            "buyback_yield": bb_y,
            "shareholder_yield": sh_y,
            "ev_mcap_ratio": ev_mcap_ratio,
        }
    return None


def load_equities():
    items = []
    seen = set()
    with WATCHLIST_CSV.open("r", encoding="utf-8-sig") as f:
        for idx, row in enumerate(csv.DictReader(f), start=2):
            code = (row.get("代码") or "").strip()
            name = (row.get("名称") or "").strip()
            if not code or code in seen or code in SKIP_CODES:
                continue
            seen.add(code)
            ind = (row.get("所属行业") or "").strip()
            if ind == "-":
                ind = ""
            is_etf = any(k in name.upper() for k in (
                "ETF", "ETN", "PROSHARES", "DIREXION", "ISHARES", "VANECK", "ROUNDHILL",
                "SPDR", "POWERSHARES", "SPROTT", "NEOS", "GLOBALX", "南方两倍", "南方东英",
                "南方恒生", "南方科创", "南方创业", "南方国指", "安硕", "华夏恒生", "恒生高息", "恒生富时",
            ))
            has_cn = (row.get("沪深300相关性", "-") != "-") or (row.get("富时中国A50指数相关性", "-") != "-")
            has_jp = (row.get("日经225相关性", "-") != "-") or (row.get("TOPIX指数相关性", "-") != "-")

            if code in ("000660", "005935", "005930") or (re.fullmatch(r"\d{6}", code) and not has_cn and idx >= 384):
                mkt, at = "韩股", "EQUITY"
            elif re.fullmatch(r"\d{5}", code):
                mkt = "港股"
                at = "ETF" if (is_etf or code.startswith(HK_ETF_PREFIXES) or not ind) else "EQUITY"
            elif re.fullmatch(r"\d{6}", code):
                mkt = "A股"
                at = "ETF" if (is_etf or code.startswith(("51", "56", "58", "15", "16")) or not ind) else "EQUITY"
            elif has_jp or re.fullmatch(r"\d{3}[0-9A-Z]", code):
                mkt, at = "日股", ("ETF" if is_etf else "EQUITY")
            else:
                mkt = "美股"
                at = "ETF" if (is_etf or code in US_ETFS) else "EQUITY"
            if at == "EQUITY":
                items.append((code, mkt))
    return items


def main() -> int:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    cache = {}
    if CACHE_PATH.exists():
        try:
            cache = json.loads(CACHE_PATH.read_text(encoding="utf-8"))
        except Exception:
            cache = {}

    equities = load_equities()
    today = datetime.date.today()
    force = "--force" in sys.argv
    to_fetch = []
    for code, mkt in equities:
        old = cache.get(code)
        if not force and old and old.get("fetched_date"):
            try:
                age = (today - datetime.date.fromisoformat(old["fetched_date"])).days
                if age < 7:
                    continue
            except Exception:
                pass
        to_fetch.append((code, mkt))

    print(f"Equities={len(equities)}, cached_fresh={len(equities)-len(to_fetch)}, fetching={len(to_fetch)}")
    if not to_fetch:
        return 0

    ok = 0
    with ThreadPoolExecutor(max_workers=8) as ex:
        futs = {ex.submit(fetch_one_fundamental, c, m): c for c, m in to_fetch}
        for fut in as_completed(futs):
            c = futs[fut]
            res = fut.result()
            if res:
                cache[c] = res
                ok += 1

    CACHE_PATH.write_text(json.dumps(cache, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    print(f"DONE: fetched {ok}/{len(to_fetch)}, total cached={len(cache)} -> {CACHE_PATH}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
