#!/usr/bin/env python3
"""
云端 & 本机通用：刷新 watchlist.csv 全部 350+ 标的并生成公网交互式 K 线柱状图网页
输出：
  - data/watchlist_latest.json
  - docs/chart_report.html
  - docs/index.html (与 chart_report.html 相同，方便根路径直接访问)
  - docs/.nojekyll
"""

import ast
import csv
import datetime
import json
import pathlib
import re
import shutil
import sys
import urllib.request
from concurrent.futures import ThreadPoolExecutor, as_completed

REPO_DIR = pathlib.Path(__file__).resolve().parent.parent
WATCHLIST_CSV = REPO_DIR / "watchlist.csv"
DATA_DIR = REPO_DIR / "data"
DOCS_DIR = REPO_DIR / "docs"
LATEST_SNAP = DATA_DIR / "watchlist_latest.json"
CHARTS_DATA = DATA_DIR / "watchlist_charts_data.json"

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
            o = float(row[1])
            c = float(row[2])
            h = float(row[3])
            l = float(row[4])
            v = float(row[5])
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
        url = f"https://proxy.finance.qq.com/ifzqgtimg/appstock/app/newfqkline/get?param={symbol},day,,,260,qfq"
    else:
        url = f"https://web.ifzq.gtimg.cn/appstock/app/{endpoint}/get?param={symbol},day,,,260,qfq"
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


def fetch_naver_kr(code: str, end_ymd: str):
    url = f"https://api.finance.naver.com/siseJson.naver?symbol={code}&requestType=1&startTime=20250901&endTime={end_ymd}&timeframe=day"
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


def fetch_naver_jp(sym: str, end_ymd: str):
    url = f"https://api.stock.naver.com/chart/foreign/item/{sym}/day?startDateTime=202509010000&endDateTime={end_ymd}0000"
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


def compute_metrics_and_chart(item: dict, bars: list):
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

    ma20 = sum(closes[-20:]) / 20.0 if n >= 20 else sum(closes) / n
    ma60 = sum(closes[-60:]) / 60.0 if n >= 60 else ma20
    ma120 = sum(closes[-120:]) / 120.0 if n >= 120 else ma60

    hi_52w = max(highs[-250:])
    lo_52w = min(lows[-250:])
    pos_52w = ((c - lo_52w) / (hi_52w - lo_52w) * 100.0) if hi_52w > lo_52w else 50.0

    avg_vol_20 = sum(vols[-21:-1]) / max(1, len(vols[-21:-1])) if n >= 21 else (sum(vols) / max(1, n))
    vol_ratio = (vols[-1] / avg_vol_20) if avg_vol_20 > 0 else 1.0

    up_vol, dn_vol = 0.0, 0.0
    for i in range(max(1, n - 20), n):
        if closes[i] >= closes[i - 1]:
            up_vol += vols[i]
        else:
            dn_vol += vols[i]
    ud_ratio = (up_vol / dn_vol) if dn_vol > 0 else (2.0 if up_vol > 0 else 1.0)

    gains, losses = [], []
    for i in range(max(1, n - 14), n):
        diff = closes[i] - closes[i - 1]
        gains.append(max(diff, 0.0))
        losses.append(max(-diff, 0.0))
    avg_g = sum(gains) / max(1, len(gains))
    avg_l = sum(losses) / max(1, len(losses))
    rsi14 = 100.0 - (100.0 / (1.0 + avg_g / avg_l)) if avg_l > 0 else 100.0

    reasons = []
    pe = item.get("csv_pe_ttm")
    pb = item.get("csv_pb")
    val_score = 18.0
    reasons.append({"pillar": "价值估值", "delta": 18, "kind": "base", "text": "基础分 18 分（满分 35 分）"})
    if pe is not None and pe > 0:
        if pe <= 12:
            val_score += 10
            reasons.append({"pillar": "价值估值", "delta": 10, "kind": "pos", "text": f"市盈率 PE-TTM = {pe:.1f}x（≤12x，深度低估区间）"})
        elif pe <= 22:
            val_score += 6
            reasons.append({"pillar": "价值估值", "delta": 6, "kind": "pos", "text": f"市盈率 PE-TTM = {pe:.1f}x（12–22x，合理偏低估值）"})
        elif pe <= 35:
            val_score += 2
            reasons.append({"pillar": "价值估值", "delta": 2, "kind": "pos", "text": f"市盈率 PE-TTM = {pe:.1f}x（22–35x，成长合理区间）"})
        elif pe > 60:
            val_score -= 5
            reasons.append({"pillar": "价值估值", "delta": -5, "kind": "neg", "text": f"市盈率 PE-TTM = {pe:.1f}x（>60x，估值偏贵需警惕）"})
        else:
            reasons.append({"pillar": "价值估值", "delta": 0, "kind": "neu", "text": f"市盈率 PE-TTM = {pe:.1f}x（35–60x，中性区间）"})
    elif item.get("csv_pe_loss"):
        val_score -= 4
        reasons.append({"pillar": "价值估值", "delta": -4, "kind": "neg", "text": "当前处于亏损状态（无正 PE 估值保护）"})
    else:
        reasons.append({"pillar": "价值估值", "delta": 0, "kind": "neu", "text": "无 PE-TTM 数据（ETF 或未披露）"})

    if pb is not None and pb > 0:
        if pb <= 1.5:
            val_score += 7
            reasons.append({"pillar": "价值估值", "delta": 7, "kind": "pos", "text": f"市净率 PB = {pb:.2f}x（≤1.5x，低市净率/破净安全边际）"})
        elif pb <= 3.0:
            val_score += 4
            reasons.append({"pillar": "价值估值", "delta": 4, "kind": "pos", "text": f"市净率 PB = {pb:.2f}x（1.5–3.0x，估值稳健）"})
        elif pb > 10:
            val_score -= 3
            reasons.append({"pillar": "价值估值", "delta": -3, "kind": "neg", "text": f"市净率 PB = {pb:.2f}x（>10x，高溢价区）"})
        else:
            reasons.append({"pillar": "价值估值", "delta": 0, "kind": "neu", "text": f"市净率 PB = {pb:.2f}x（3–10x，中性区间）"})
    val_score = round(max(0.0, min(35.0, val_score)), 1)

    pos_score = 15.0
    reasons.append({"pillar": "高低位位置", "delta": 15, "kind": "base", "text": "基础分 15 分（满分 30 分）"})
    if pos_52w <= 35:
        pos_score += 10
        reasons.append({"pillar": "高低位位置", "delta": 10, "kind": "pos", "text": f"52 周价格分位仅 {pos_52w:.1f}%（≤35%，处于近一年底部低位区）"})
    elif pos_52w <= 60:
        pos_score += 6
        reasons.append({"pillar": "高低位位置", "delta": 6, "kind": "pos", "text": f"52 周价格分位 {pos_52w:.1f}%（35%–60%，中低位安全区）"})
    elif pos_52w >= 88:
        pos_score -= 8
        reasons.append({"pillar": "高低位位置", "delta": -8, "kind": "neg", "text": f"52 周价格分位高达 {pos_52w:.1f}%（≥88%，贴近一年最高点谨防追高）"})
    else:
        reasons.append({"pillar": "高低位位置", "delta": 0, "kind": "neu", "text": f"52 周价格分位 {pos_52w:.1f}%（60%–88%，中高位震荡区）"})

    if chg_20d is not None:
        if -25 <= chg_20d <= -5:
            pos_score += 5
            reasons.append({"pillar": "高低位位置", "delta": 5, "kind": "pos", "text": f"近 20 日回调 {chg_20d:+.1f}%（-25% 至 -5%，适度回踩消化浮筹）"})
        elif chg_20d >= 35:
            pos_score -= 8
            reasons.append({"pillar": "高低位位置", "delta": -8, "kind": "neg", "text": f"近 20 日暴涨 {chg_20d:+.1f}%（≥+35%，短期涨太多、获利回吐风险陡增）"})
        else:
            reasons.append({"pillar": "高低位位置", "delta": 0, "kind": "neu", "text": f"近 20 日涨跌幅 {chg_20d:+.1f}%（正常波动区间）"})
    pos_score = round(max(0.0, min(30.0, pos_score)), 1)

    chip_score = 15.0
    reasons.append({"pillar": "筹码与图形", "delta": 15, "kind": "base", "text": "基础分 15 分（满分 35 分）"})
    if ud_ratio >= 1.5:
        chip_score += 12
        reasons.append({"pillar": "筹码与图形", "delta": 12, "kind": "pos", "text": f"20 日涨跌量比 = {ud_ratio:.2f}x（≥1.5x，上涨放量/下跌缩量，大资金持续吸筹特征明显）"})
    elif ud_ratio >= 1.15:
        chip_score += 7
        reasons.append({"pillar": "筹码与图形", "delta": 7, "kind": "pos", "text": f"20 日涨跌量比 = {ud_ratio:.2f}x（1.15–1.5x，买盘承接偏强）"})
    elif ud_ratio < 0.75:
        chip_score -= 8
        reasons.append({"pillar": "筹码与图形", "delta": -8, "kind": "neg", "text": f"20 日涨跌量比仅 {ud_ratio:.2f}x（<0.75x，下跌放量/反弹无力，大资金派发出货迹象）"})
    else:
        reasons.append({"pillar": "筹码与图形", "delta": 0, "kind": "neu", "text": f"20 日涨跌量比 = {ud_ratio:.2f}x（0.75–1.15x，多空筹码均衡）"})

    if c >= ma20 and c >= ma60 * 0.95:
        chip_score += 5
        reasons.append({"pillar": "筹码与图形", "delta": 5, "kind": "pos", "text": f"现价 {c:.2f} 站稳 20 日线（{ma20:.2f}）且贴近/高于 60 日线（{ma60:.2f}），图形结构偏多"})
    else:
        reasons.append({"pillar": "筹码与图形", "delta": 0, "kind": "neu", "text": f"现价 {c:.2f} 尚未同时站稳 20 日线（{ma20:.2f}）与 60 日线（{ma60:.2f}），待右脚确认"})

    if 38 <= rsi14 <= 65:
        chip_score += 3
        reasons.append({"pillar": "筹码与图形", "delta": 3, "kind": "pos", "text": f"14 日强弱指标 RSI = {rsi14:.1f}（38–65 健康蓄势区，未过热）"})
    elif rsi14 >= 78:
        chip_score -= 6
        reasons.append({"pillar": "筹码与图形", "delta": -6, "kind": "neg", "text": f"14 日强弱指标 RSI = {rsi14:.1f}（≥78 严重超买，短线随时回调）"})
    else:
        reasons.append({"pillar": "筹码与图形", "delta": 0, "kind": "neu", "text": f"14 日强弱指标 RSI = {rsi14:.1f}（偏弱或偏热观察区）"})
    chip_score = round(max(0.0, min(35.0, chip_score)), 1)

    total_score = round(val_score + pos_score + chip_score, 1)

    signal = "中性观察"
    advice = "当前估值、高低位与量能信号均未出现极端偏离，建议继续放入观察池，等待低位缩量企稳或突破放量后再作决策。"
    if total_score >= 76 and ud_ratio >= 1.2 and pos_52w <= 65:
        signal = "吸筹低位·关注买点"
        advice = "低估值 + 52周低位 + 近20日上涨放量/下跌缩量（大资金吸筹特征）。操作参考：可重点观察回踩 20 日均线缩量不破或放量突破箱体上沿时分批低吸；若放量跌破近期底部低点则需止损。"
    elif total_score >= 72 and ud_ratio >= 1.15:
        signal = "价值+筹码偏强"
        advice = "基本面估值与筹码结构均占优。操作参考：可逢回调分批跟踪，关注后续成交量能否维持温和放大、股价沿 20 日/60 日线稳步抬升。"
    elif (chg_20d is not None and chg_20d >= 35 and rsi14 >= 72) or (pos_52w >= 92 and chg_1d <= -3.0 and vol_ratio >= 1.5):
        signal = "高位过热/放量警惕"
        advice = "短期涨幅巨大、RSI 过热或已出现高位放量回落。操作参考：严禁此时追高！已有持仓者建议分批锁定利润，或设置 5 日/10 日均线作为移动止盈线，一旦高位放巨量收阴应果断减仓。"
    elif ud_ratio < 0.72 and chg_20d is not None and chg_20d <= -12:
        signal = "资金派发·规避接刀"
        advice = "近 20 日持续回调且下跌量能明显大于上涨量能（大资金派发出货）。操作参考：切忌仅因“跌得多”就盲目抄底接飞刀，需等待下跌缩量、构筑阶段性底部平台后再考虑。"

    summary_rec = {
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
        "ma20": round(ma20, 3),
        "ma60": round(ma60, 3),
        "ma120": round(ma120, 3),
        "rsi14": round(rsi14, 1),
        "pe_ttm": pe,
        "pb": pb,
        "score": total_score,
        "score_val": val_score,
        "score_pos": pos_score,
        "score_chip": chip_score,
        "signal": signal,
    }

    chart_rec = dict(summary_rec)
    chart_rec["reasons"] = reasons
    chart_rec["advice"] = advice
    chart_rec["bars"] = [list(b) for b in bars[-120:]]
    return summary_rec, chart_rec


def main() -> int:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    DOCS_DIR.mkdir(parents=True, exist_ok=True)
    if not WATCHLIST_CSV.exists():
        print(f"ERROR: {WATCHLIST_CSV} missing")
        return 1

    # Asia/Shanghai date
    cst = datetime.timezone(datetime.timedelta(hours=8))
    now_cst = datetime.datetime.now(cst)
    today = now_cst.date()
    end_ymd = (today + datetime.timedelta(days=1)).strftime("%Y%m%d")
    stale_cutoff = (today - datetime.timedelta(days=60)).strftime("%Y-%m-%d")

    items = []
    seen = set()
    with WATCHLIST_CSV.open("r", encoding="utf-8-sig") as f:
        reader = csv.DictReader(f)
        for idx, row in enumerate(reader, start=2):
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
            })

    to_fetch = [it for it in items if it["provider"] != "none"]

    def worker(it):
        prov = it["provider"]
        sym = it["yf_symbol"]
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
            bars = fetch_naver_kr(sym, end_ymd)
        elif prov == "naver_jp":
            bars = fetch_naver_jp(sym, end_ymd)
        if not bars:
            return None
        return compute_metrics_and_chart(it, bars)

    results = []
    chart_records = []
    with ThreadPoolExecutor(max_workers=16) as ex:
        futs = [ex.submit(worker, it) for it in to_fetch]
        for fut in as_completed(futs):
            pair = fut.result()
            if pair:
                results.append(pair[0])
                chart_records.append(pair[1])

    equities = [r for r in results if r["asset_type"] == "EQUITY"]
    etfs = [r for r in results if r["asset_type"] == "ETF"]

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

    generated_at = now_cst.strftime("%Y-%m-%d %H:%M:%S (北京时间)")
    snapshot = {
        "generated_at": generated_at,
        "date": today.strftime("%Y-%m-%d"),
        "total_csv_rows": len(items),
        "fetched_count": len(results),
        "equity_count": len(equities),
        "etf_count": len(etfs),
        "market_summary": mkt_summary,
        "top_gainers_equities": sorted(equities, key=lambda x: x["chg_1d"], reverse=True)[:15],
        "top_losers_equities": sorted(equities, key=lambda x: x["chg_1d"])[:15],
        "top_gainers_etfs": sorted(etfs, key=lambda x: x["chg_1d"], reverse=True)[:8],
        "top_losers_etfs": sorted(etfs, key=lambda x: x["chg_1d"])[:8],
        "volume_surges": sorted([r for r in equities if r["vol_ratio"] >= 1.8], key=lambda x: x["vol_ratio"], reverse=True)[:15],
        "buy_signals": sorted([r for r in equities if r["ud_vol_ratio"] >= 1.15], key=lambda x: (x["score"], x["ud_vol_ratio"]), reverse=True)[:15],
        "sell_alerts": sorted(
            [r for r in equities if r["signal"] == "高位过热/放量警惕" or (r["chg_20d"] is not None and r["chg_20d"] >= 30 and r["pos_52w"] >= 85)],
            key=lambda x: (x["chg_20d"] or 0, x["pos_52w"]),
            reverse=True,
        )[:12],
        "all_stocks": sorted(results, key=lambda x: (x["asset_type"], x["market"], -x["chg_1d"])),
    }

    LATEST_SNAP.write_text(json.dumps(snapshot, ensure_ascii=False, indent=2), encoding="utf-8")

    chart_records.sort(key=lambda x: (0 if x["asset_type"] == "EQUITY" else 1, -x["score"], -x["chg_1d"]))
    charts_payload = {
        "generated_at": generated_at,
        "date": today.strftime("%Y-%m-%d"),
        "market_summary": mkt_summary,
        "stocks": chart_records,
    }
    raw_safe = json.dumps(charts_payload, ensure_ascii=False, separators=(",", ":")).replace("</", "<\\/")

    tpl_path = REPO_DIR / "scripts" / "chart_template.html"
    html = tpl_path.read_text(encoding="utf-8").replace("__DATA_JSON__", raw_safe)
    (DOCS_DIR / "chart_report.html").write_text(html, encoding="utf-8")
    (DOCS_DIR / "index.html").write_text(html, encoding="utf-8")
    (DOCS_DIR / ".nojekyll").write_text("", encoding="utf-8")

    print(f"[{generated_at}] Built docs/chart_report.html ({len(html.encode('utf-8'))/1024:.1f} KB) with {len(results)} symbols.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
