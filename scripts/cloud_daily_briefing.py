#!/usr/bin/env python3
"""
云端每日投资简报生成器与 SMTP 自动投递脚本（V2 升级版）：
  1. 0 基础分 + 5年历史 PE/PB/EV-EBIT 分位 + 股东回报率（分红+净回购-增发扣分）
  2. 6 大经典高位逃顶/跑路图形预警（双顶M头破位、二次破位、高位巨量长阴、顶背离、机构连续派发、高位死叉）
  3. Substack & YouTube 严格近 14 天过滤（超两周未更新自动折叠为底部一行，不刷屏旧文）
  4. 10 只主动 ETF 每日持仓表抓取 + 自动对比昨日快照，重点突出「真实增减仓/新进/清仓调仓」
"""

import datetime
import email.utils
import html
import json
import os
import pathlib
import re
import smtplib
import ssl
import sys
import urllib.request
import xml.etree.ElementTree as ET
from concurrent.futures import ThreadPoolExecutor
from email.header import Header
from email.mime.text import MIMEText
from email.utils import formataddr

REPO_DIR = pathlib.Path(__file__).resolve().parent.parent
DATA_DIR = REPO_DIR / "data"
SNAP_PATH = DATA_DIR / "watchlist_latest.json"
ETF_SNAP_PATH = DATA_DIR / "etf_holdings_snapshot.json"
PUBLIC_URL = os.environ.get("PUBLIC_SITE_URL", "https://yicheng3-prog.github.io/daily-briefing/chart_report.html").rstrip("/")

HEADERS = {
    "User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36",
    "Accept": "*/*",
}

SUBSTACK_AUTHORS = [
    ("jingshu (Value Guinea)", "https://jingshu.substack.com/", "https://jingshu.substack.com/feed"),
    ("NickFox (Nick Hu)", "https://nickfox11.substack.com/", "https://nickfox11.substack.com/feed"),
    ("FUNDA (FundaAI)", "https://fundaai.substack.com/", "https://fundaai.substack.com/feed"),
    ("M. V. Cunha", "https://mvcinvesting.substack.com/", "https://mvcinvesting.substack.com/feed"),
    ("YoungHamilton", "https://substack.com/@yhamiltonblog", "https://yhamiltonblog.substack.com/feed"),
    ("TJ Terwilliger (Compounding Dividends)", "https://www.compoundingdividends.net/", "https://www.compoundingdividends.net/feed"),
    ("Compounding Quality", "https://www.compoundingquality.net/", "https://www.compoundingquality.net/feed"),
    ("Baldwin Capital", "https://baldwincapital.substack.com/", "https://baldwincapital.substack.com/feed"),
    ("Emerging Value", "https://emergingvalue.substack.com/", "https://emergingvalue.substack.com/feed"),
    ("The Bear Cave", "https://thebearcave.substack.com/", "https://thebearcave.substack.com/feed"),
]

ACTIVE_ETFS = [
    ("AGIX", "KraneShares AI & Tech", "KraneShares / Etai Friedman", "https://kraneshares.com/"),
    ("WAGN", "Pabrai Wagons", "Mohnish Pabrai", "https://www.wagonsetf.com/"),
    ("ORR", "Militia Long/Short", "David Orr", "https://militiaetf.com/"),
    ("COPY", "Tweedy Insider+Value", "Tweedy, Browne", "https://www.tweedyetfs.com/"),
    ("DFNL", "Davis Select Financial", "Chris Davis", "https://davisetfs.com/"),
    ("DINT", "Davis Select Intl", "Danton Goei", "https://davisetfs.com/"),
    ("IVAL", "Alpha Architect Intl Val", "Alpha Architect", "https://funds.alphaarchitect.com/documents/"),
    ("QMOM", "Alpha Architect US Mom", "Alpha Architect", "https://funds.alphaarchitect.com/documents/"),
    ("GVAL", "Cambria Global Value", "Meb Faber", "https://www.cambriafunds.com/"),
    ("ZIG", "The Acquirers Fund", "Tobias Carlisle", "https://acquirersfund.com/"),
]

YOUTUBE_CREATORS = [
    ("小Lin说", "https://www.youtube.com/@xiao_lin_shuo"),
    ("硅谷101", "https://www.youtube.com/@TheValley101"),
    ("睡前消息", "https://www.youtube.com/@ProletariatsBishop"),
    ("王志安", "https://www.youtube.com/@wangzhian"),
    ("Asianometry", "https://www.youtube.com/@Asianometry"),
    ("PolyMatter", "https://www.youtube.com/@PolyMatter"),
    ("Wendover Productions", "https://www.youtube.com/@Wendoverproductions"),
    ("Bloomberg Originals", "https://www.youtube.com/@business"),
    ("小岛大浪吹", "https://www.youtube.com/@xiaodaodalang"),
]


def http_get(url: str, timeout: int = 12) -> str:
    req = urllib.request.Request(url, headers=HEADERS)
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return resp.read().decode("utf-8", "replace")


def clean_html_text(s: str, max_len: int = 150) -> str:
    if not s:
        return ""
    txt = re.sub(r"<[^>]+>", " ", s)
    txt = html.unescape(txt)
    txt = re.sub(r"\s+", " ", txt).strip()
    return (txt[:max_len].rstrip() + "…") if len(txt) > max_len else txt


def slink(code: str, label: str) -> str:
    return (
        f'<a href="{PUBLIC_URL}#stock={code}" '
        f'style="color:#1d4ed8;text-decoration:none;border-bottom:1px dashed #93c5fd;font-weight:700;">'
        f"{html.escape(label)}</a>"
    )


def fetch_indices():
    targets = [
        ("标普500", "usfqkline", "us.INX"),
        ("纳斯达克综合", "usfqkline", "us.IXIC"),
        ("道琼斯工业", "usfqkline", "us.DJI"),
        ("恒生指数", "hkfqkline", "hkHSI"),
        ("恒生科技", "hkfqkline", "hkHSTECH"),
        ("沪深300", "fqkline", "sh000300"),
        ("上证指数", "fqkline", "sh000001"),
    ]
    rows = []
    for name, ep, sym in targets:
        try:
            u = (
                f"https://proxy.finance.qq.com/ifzqgtimg/appstock/app/newfqkline/get?param={sym},day,,,5,qfq"
                if ep == "fqkline"
                else f"https://web.ifzq.gtimg.cn/appstock/app/{ep}/get?param={sym},day,,,5,qfq"
            )
            j = json.loads(http_get(u, timeout=10))
            inner = (j.get("data") or {}).get(sym) or {}
            bars = inner.get("qfqday") or inner.get("day") or []
            if len(bars) >= 2:
                c, p = float(bars[-1][2]), float(bars[-2][2])
                dt = str(bars[-1][0])[:10]
                chg = (c / p - 1.0) * 100.0 if p > 0 else 0.0
                rows.append((name, dt, c, chg))
        except Exception:
            continue
    return rows


def parse_num(s: str):
    s = (s or "").replace(",", "").replace("%", "").strip()
    try:
        return float(s)
    except ValueError:
        return None


def fetch_etf_full(ticker: str):
    """Fetch quote + official holdings table (date, symbol, name, weight%, shares)."""
    quote = None
    for suf in (".OQ", ".N", ".AM", ".PS"):
        sym = f"us{ticker}{suf}"
        try:
            u = f"https://web.ifzq.gtimg.cn/appstock/app/usfqkline/get?param={sym},day,,,25,qfq"
            j = json.loads(http_get(u, timeout=8))
            inner = (j.get("data") or {}).get(sym) or {}
            bars = inner.get("qfqday") or inner.get("day") or []
            if len(bars) >= 2:
                c, p = float(bars[-1][2]), float(bars[-2][2])
                chg1 = (c / p - 1.0) * 100.0 if p > 0 else 0.0
                chg20 = (c / float(bars[-21][2]) - 1.0) * 100.0 if len(bars) >= 21 and float(bars[-21][2]) > 0 else None
                quote = {"date": str(bars[-1][0])[:10], "close": c, "chg1": chg1, "chg20": chg20}
                break
        except Exception:
            continue

    holdings = {}
    updated = ""
    try:
        eb = http_get(f"https://stockanalysis.com/etf/{ticker.lower()}/holdings/", timeout=12)
        upd = re.search(r'Last updated:</span>\s*<span[^>]*>([^<]+)<', eb)
        updated = upd.group(1).strip() if upd else ""
        for tr in re.findall(r'<tr[^>]*>.*?</tr>', eb, re.S):
            tds = [re.sub(r'<[^>]+>', '', td).strip() for td in re.findall(r'<td[^>]*>(.*?)</td>', tr, re.S)]
            if len(tds) >= 5 and tds[0].isdigit():
                sym, name, wt_s, sh_s = tds[1], tds[2], tds[3], tds[4]
                up_name = name.upper()
                if sym == "n/a" and any(k in up_name for k in ("FWD", "CASH", "TREASURY", "SWAP", "MARGIN", "USD", "MONEY MARKET", "OTHER ASSETS", "DOLLARS")):
                    continue
                wt = parse_num(wt_s)
                sh = parse_num(sh_s)
                key = sym if (sym and sym != "n/a") else name[:24]
                holdings[key] = {"sym": sym, "name": name, "weight": wt, "shares": sh}
    except Exception:
        pass

    return {"quote": quote, "updated": updated, "holdings": holdings}


def diff_etf_holdings(prev_h: dict, cur_h: dict):
    """Detect real rebalancing: new entries, exits, and share-count changes >= 3% (or weight diff >= 0.4%)."""
    if not prev_h:
        return None  # First baseline day
    adds, cuts, news, exits = [], [], [], []
    for k, cur in cur_h.items():
        if k not in prev_h:
            if (cur.get("weight") or 0) >= 0.5:
                news.append((cur.get("weight") or 0, f"🟢新进 {k}({cur['name'][:14]}) {cur['weight']:.2f}%"))
        else:
            pr = prev_h[k]
            sh0, sh1 = pr.get("shares"), cur.get("shares")
            w0, w1 = pr.get("weight") or 0, cur.get("weight") or 0
            if sh0 and sh1 and sh0 > 0:
                sh_chg = (sh1 / sh0 - 1.0) * 100.0
                if sh_chg >= 3.0:
                    adds.append((abs(sh_chg), f"📈加仓 {k} 股数{sh_chg:+.1f}% (权重{w0:.2f}%→{w1:.2f}%)"))
                elif sh_chg <= -3.0:
                    cuts.append((abs(sh_chg), f"📉减仓 {k} 股数{sh_chg:+.1f}% (权重{w0:.2f}%→{w1:.2f}%)"))
            elif abs(w1 - w0) >= 0.5:
                if w1 > w0:
                    adds.append((w1 - w0, f"📈增重 {k} ({w0:.2f}%→{w1:.2f}%)"))
                else:
                    cuts.append((w0 - w1, f"📉减重 {k} ({w0:.2f}%→{w1:.2f}%)"))
    for k, pr in prev_h.items():
        if k not in cur_h and (pr.get("weight") or 0) >= 0.8:
            exits.append((pr.get("weight") or 0, f"🔴退出前排/清仓 {k} (原{pr['weight']:.2f}%)"))

    news.sort(reverse=True); exits.sort(reverse=True); adds.sort(reverse=True); cuts.sort(reverse=True)
    changes = [x[1] for x in news[:3] + exits[:3] + adds[:3] + cuts[:3]]
    return changes


def fetch_substack(author_tuple, now_ts):
    name, home, feed = author_tuple
    try:
        xml_txt = http_get(feed, timeout=12)
        root = ET.fromstring(xml_txt)
        item = root.find(".//item")
        if item is None:
            return {"name": name, "home": home, "ok": False, "recent": False, "age_days": 999, "date": "无条目"}
        title = (item.findtext("title") or "").strip()
        link = (item.findtext("link") or home).strip()
        pub_raw = (item.findtext("pubDate") or "").strip()
        desc = clean_html_text(item.findtext("description") or "", 140)
        dt_obj = None
        if pub_raw:
            try:
                dt_obj = email.utils.parsedate_to_datetime(pub_raw)
            except Exception:
                dt_obj = None
        dt_str = dt_obj.strftime("%Y-%m-%d") if dt_obj else "未知"
        ts = dt_obj.timestamp() if dt_obj else 0
        age_days = (now_ts - ts) / 86400.0 if ts > 0 else 999
        return {
            "name": name, "home": home, "ok": True, "recent": age_days <= 14.0,
            "age_days": age_days, "title": title, "link": link, "date": dt_str, "ts": ts, "desc": desc,
        }
    except Exception:
        return {"name": name, "home": home, "ok": False, "recent": False, "age_days": 999, "ts": 0, "date": "订阅受限"}


def fetch_youtube(creator_tuple, now_ts):
    name, handle_url = creator_tuple
    try:
        page = http_get(handle_url, timeout=12)
        m = re.search(r'"channelId":"(UC[\w-]{20,})"', page) or re.search(r'channel_id=(UC[\w-]{20,})', page)
        if not m:
            return {"name": name, "home": handle_url, "ok": False, "recent": False, "ts": 0, "last_date": "未解析"}
        cid = m.group(1)
        xml_txt = http_get(f"https://www.youtube.com/feeds/videos.xml?channel_id={cid}", timeout=12)
        ns = {"a": "http://www.w3.org/2005/Atom", "yt": "http://www.youtube.com/xml/schemas/2015"}
        root = ET.fromstring(xml_txt)
        entries = root.findall("a:entry", ns)[:3]
        recent_vids = []
        latest_ts, latest_dt = 0, "无"
        for e in entries:
            title = (e.findtext("a:title", default="", namespaces=ns) or "").strip()
            vid = (e.findtext("yt:videoId", default="", namespaces=ns) or "").strip()
            pub = (e.findtext("a:published", default="", namespaces=ns) or "").strip()[:10]
            try:
                t = datetime.datetime.strptime(pub, "%Y-%m-%d").replace(tzinfo=datetime.timezone.utc).timestamp()
            except Exception:
                t = 0
            if t > latest_ts:
                latest_ts, latest_dt = t, pub
            if t > 0 and (now_ts - t) <= 14.0 * 86400.0:
                vurl = f"https://www.youtube.com/watch?v={vid}" if vid else handle_url
                recent_vids.append((pub, title, vurl))
        return {"name": name, "home": handle_url, "ok": True, "recent": bool(recent_vids), "ts": latest_ts, "last_date": latest_dt, "videos": recent_vids[:2]}
    except Exception:
        return {"name": name, "home": handle_url, "ok": False, "recent": False, "ts": 0, "last_date": "抓取超时"}


def fetch_hk_buyback_news():
    url = "https://news.google.com/rss/search?q=%E6%B8%AF%E8%82%A1+%E5%9B%9E%E8%B4%AD+%E6%B8%AF%E5%85%83+when:3d&hl=zh-CN&gl=CN&ceid=CN:zh-Hans"
    items = []
    try:
        root = ET.fromstring(http_get(url, timeout=12))
        for it in root.findall(".//item"):
            title = (it.findtext("title") or "").strip()
            link = (it.findtext("link") or "").strip()
            pub = (it.findtext("pubDate") or "").strip()
            if "雪球" in title or "xueqiu" in (title + link).lower():
                continue
            dt_str = ""
            try:
                dt_str = email.utils.parsedate_to_datetime(pub).strftime("%m-%d")
            except Exception:
                pass
            items.append((dt_str, title, link))
            if len(items) >= 7:
                break
    except Exception:
        pass
    return items


def fmt_pct(v):
    if v is None:
        return "—"
    col = "#059669" if v >= 0 else "#dc2626"
    return f'<span style="color:{col};font-weight:700;">{v:+.2f}%</span>'


def fmt_score(s):
    col = "#166534" if s >= 50 else ("#0369a1" if s >= 15 else "#dc2626")
    return f'<strong style="color:{col};">{"+" if s > 0 else ""}{s}分</strong>'


def build_email_html(snap, indices, substacks, etf_data, etf_diffs, youtubes, hk_news, now_cst):
    date_cn = now_cst.strftime("%Y年%m月%d日")
    date_iso = now_cst.strftime("%Y-%m-%d")
    mkt = snap.get("market_summary", {})
    mkt_line = " ｜ ".join(
        f"{m} {d['count']}只（{d['up']}涨/{d['down']}跌，均 {fmt_pct(d['avg_1d'])}）"
        for m, d in mkt.items()
    )

    idx_rows = "".join(
        f'<tr style="background-color:{"#ffffff" if i%2==0 else "#f8fafc"};">'
        f'<td style="padding:5px 8px;border-bottom:1px solid #e2e8f0;"><strong>{html.escape(n)}</strong></td>'
        f'<td style="padding:5px 8px;border-bottom:1px solid #e2e8f0;color:#64748b;">{dt}</td>'
        f'<td style="padding:5px 8px;border-bottom:1px solid #e2e8f0;font-weight:700;">{c:,.2f}</td>'
        f'<td style="padding:5px 8px;border-bottom:1px solid #e2e8f0;">{fmt_pct(chg)}</td></tr>'
        for i, (n, dt, c, chg) in enumerate(indices)
    ) or '<tr><td colspan="4" style="padding:8px;color:#64748b;">暂未拉取到指数实时快照</td></tr>'

    # High-score buy list (0 base score, 5Y historical PE/PB percentile + absolute PE/PB + Shareholder Yield)
    buy_lines = []
    for i, r in enumerate(snap.get("buy_signals", [])[:10], 1):
        pb_txt = f"PB <strong>{r['pb']:.2f}x</strong>" + (f"(5年{r['pb_pct']:.0f}%分位)" if r.get("pb_pct") is not None else "") if r.get("pb") is not None else ""
        pe_txt = f"PE <strong>{r['pe']:.1f}x</strong>" + (f"(5年{r['pe_pct']:.0f}%分位)" if r.get("pe_pct") is not None else "") if r.get("pe") is not None else ""
        sh_txt = f"股东回报 <strong>{r['shareholder_yield']:+.1f}%</strong>" if r.get("shareholder_yield") is not None else ""
        metrics = " · ".join(x for x in [pb_txt, pe_txt, sh_txt, f"UD {r['ud_vol_ratio']}x"] if x)
        ind = f" — {html.escape(r['industry'])}" if r.get("industry") else ""
        buy_lines.append(
            f'<div style="margin-bottom:5px;">{i}. {slink(r["code"], r["name"] + " (" + r["code"] + ")")} '
            f'<span style="color:#64748b;font-size:11px;">[{r["market"]}]</span> {fmt_score(r["score"])}<br>'
            f'<span style="font-size:11.2px;color:#334155;">{metrics}{ind}</span></div>'
        )
    buy_html = "".join(buy_lines) or '<div style="color:#64748b;">今日无达到高分共振门槛的标的</div>'

    # Classic Top / Exit Breakdown Alerts
    exit_lines = []
    for i, r in enumerate(snap.get("sell_alerts", [])[:10], 1):
        tags_html = " ".join(
            f'<span style="background-color:#fee2e2;color:#991b1b;padding:1px 5px;border-radius:4px;font-size:10.8px;font-weight:700;">{html.escape(t)}</span>'
            for t in (r.get("exit_tags") or ["⚠️ 高位过热"])[:2]
        )
        c20 = f"{r['chg_20d']:+.1f}%" if r.get("chg_20d") is not None else "—"
        ind = f" — {html.escape(r['industry'])}" if r.get("industry") else ""
        exit_lines.append(
            f'<div style="margin-bottom:6px;">{i}. {slink(r["code"], r["name"] + " (" + r["code"] + ")")} '
            f'<span style="color:#64748b;font-size:11px;">[{r["market"]}]</span> {fmt_score(r["score"])} ({fmt_pct(r["chg_1d"])}｜20日{c20})<br>'
            f'{tags_html}<span style="font-size:11px;color:#64748b;">{ind}</span></div>'
        )
    exit_html = "".join(exit_lines) or '<div style="color:#64748b;">今日无触发经典高位逃顶/破位图形的标的</div>'

    def render_movers(arr):
        return "".join(
            f'<div style="margin-bottom:3.5px;">{i}. {slink(r["code"], r["name"] + " (" + r["code"] + ")")} '
            f'<span style="color:#64748b;font-size:10.8px;">[{r["market"]}]</span> {fmt_pct(r["chg_1d"])} '
            f'({r["close"]}｜{fmt_score(r["score"])})'
            f'<span style="color:#64748b;font-size:11px;">{" — "+html.escape(r["industry"]) if r.get("industry") else ""}</span></div>'
            for i, r in enumerate(arr[:8], 1)
        ) or '<div style="color:#64748b;">暂无</div>'

    vol_lines = "；".join(
        f'{slink(r["code"], r["name"])}（{r["market"]}，量比 <strong>{r["vol_ratio"]}x</strong>，{fmt_pct(r["chg_1d"])}，{fmt_score(r["score"])}）'
        for r in snap.get("volume_surges", [])[:8]
    ) or "今日无显著放量（量比≥1.8x）正股"

    hk_news_html = "".join(
        f'<li style="margin-bottom:4px;"><span style="color:#64748b;">[{dt}]</span> <a href="{html.escape(lk)}" style="color:#0f766e;text-decoration:none;">{html.escape(tt)}</a></li>'
        for dt, tt, lk in hk_news
    ) or '<li>暂未抓取到近 3 日港股回购快讯，请直查 <a href="https://www1.hkexnews.hk/search/titlesearch.xhtml?lang=zh" style="color:#0f766e;">港交所披露易《翌日披露报表》</a>。</li>'

    # Substack: ONLY show <= 14 days! Fold stale authors into one clean footer line!
    recent_subs = sorted([s for s in substacks if s.get("recent")], key=lambda x: x.get("ts", 0), reverse=True)
    stale_subs = [s for s in substacks if not s.get("recent")]
    if recent_subs:
        sub_rows = "".join(
            f'<tr style="background-color:{"#faf5ff" if i<=2 else ("#ffffff" if i%2==0 else "#f8fafc")};">'
            f'<td style="padding:6px 8px;border-bottom:1px solid #e2e8f0;vertical-align:top;width:24%;"><strong>{html.escape(s["name"])}</strong><br><span style="color:#059669;font-weight:700;">{s["date"]}</span></td>'
            f'<td style="padding:6px 8px;border-bottom:1px solid #e2e8f0;vertical-align:top;"><strong><a href="{html.escape(s["link"])}" style="color:#5b21b6;">{html.escape(s["title"])}</a></strong>'
            f'<div style="color:#475569;font-size:11.5px;margin-top:2px;">{html.escape(s["desc"])}</div></td></tr>'
            for i, s in enumerate(recent_subs, 1)
        )
        sub_table = f'<table width="100%" cellpadding="0" cellspacing="0" border="0" style="border-collapse:collapse;font-size:12px;margin-bottom:8px;border:1px solid #e2e8f0;"><tbody>{sub_rows}</tbody></table>'
    else:
        sub_table = '<p style="font-size:12px;color:#64748b;margin:0 0 8px 0;">近 14 天内 10 位关注作者暂无公开新文章。</p>'
    stale_sub_note = (
        '<div style="font-size:11.3px;color:#94a3b8;margin-bottom:16px;">已自动折叠近 14 天无更新作者：'
        + "、".join(f'<a href="{html.escape(s["home"])}" style="color:#94a3b8;">{html.escape(s["name"].split(" (")[0])}</a>({s["date"]})' for s in stale_subs)
        + "</div>"
    ) if stale_subs else ""

    # Active ETFs: Highlight REAL rebalancing diffs first, then top holdings briefly!
    etf_rows = []
    for i, (tk, fname, mgr, url) in enumerate(ACTIVE_ETFS):
        ed = etf_data.get(tk) or {}
        q = ed.get("quote")
        upd = ed.get("updated") or "待更新"
        hdict = ed.get("holdings") or {}
        diff = etf_diffs.get(tk)

        qtxt = f'<strong>${q["close"]:.2f}</strong> ({fmt_pct(q["chg1"])})<br><span style="color:#64748b;font-size:10.8px;">20日 {fmt_pct(q["chg20"])}</span>' if q else '<span style="color:#94a3b8;">—</span>'

        if diff is None:
            rebal_html = '<span style="color:#0369a1;font-weight:600;">📌 今日首次建立精确股数基准，明日起自动报出每笔显著增减仓/新进/清仓</span>'
        elif len(diff) == 0:
            rebal_html = '<span style="color:#64748b;">与上一快照对比：暂无显著调仓（单只股数变动均 &lt;3%）</span>'
        else:
            rebal_html = "<strong style='color:#b45309;'>🔥 检测到调仓变动：</strong>" + " ｜ ".join(html.escape(x) for x in diff)

        top4 = sorted(hdict.values(), key=lambda x: x.get("weight") or 0, reverse=True)[:4]
        top4_txt = "、".join(f"{x['sym'] if x['sym']!='n/a' else x['name'][:10]}({x['weight']:.1f}%)" for x in top4 if x.get("weight")) if top4 else "请查阅官网最新持仓"

        etf_rows.append(
            f'<tr style="background-color:{"#fffbeb" if (diff and len(diff)>0) else ("#ffffff" if i%2==0 else "#f8fafc")};">'
            f'<td style="padding:6px 7px;border-bottom:1px solid #e2e8f0;vertical-align:top;width:15%;"><strong>{tk}</strong><br><span style="color:#64748b;font-size:10.5px;">{html.escape(mgr)}</span><br><a href="{url}" style="color:#0369a1;font-size:10.5px;">官网</a></td>'
            f'<td style="padding:6px 7px;border-bottom:1px solid #e2e8f0;vertical-align:top;width:18%;">{qtxt}<br><span style="color:#94a3b8;font-size:10.3px;">披露:{html.escape(upd)}</span></td>'
            f'<td style="padding:6px 7px;border-bottom:1px solid #e2e8f0;vertical-align:top;"><div>{rebal_html}</div>'
            f'<div style="color:#64748b;font-size:11.1px;margin-top:2px;">当前前排持仓：{html.escape(top4_txt)}</div></td></tr>'
        )

    # YouTube: ONLY expand <= 14 days! Fold stale creators!
    recent_yts = sorted([y for y in youtubes if y.get("recent")], key=lambda x: x.get("ts", 0), reverse=True)
    stale_yts = [y for y in youtubes if not y.get("recent")]
    if recent_yts:
        yt_rows = "".join(
            f'<tr style="background-color:{"#fff5f5" if i<=2 else ("#ffffff" if i%2==0 else "#f8fafc")};">'
            f'<td style="padding:6px 8px;border-bottom:1px solid #e2e8f0;vertical-align:top;width:22%;"><strong>{html.escape(y["name"])}</strong><br><a href="{html.escape(y["home"])}" style="color:#b91c1c;font-size:11px;">频道主页</a></td>'
            f'<td style="padding:6px 8px;border-bottom:1px solid #e2e8f0;vertical-align:top;">'
            + "<br>".join(f'<span style="color:#64748b;">[{pub}]</span> <a href="{html.escape(vurl)}" style="color:#b91c1c;font-weight:600;text-decoration:none;">{html.escape(title)}</a>' for pub, title, vurl in y["videos"])
            + "</td></tr>"
            for i, y in enumerate(recent_yts, 1)
        )
        yt_table = f'<table width="100%" cellpadding="0" cellspacing="0" border="0" style="border-collapse:collapse;font-size:12px;margin-bottom:8px;border:1px solid #e2e8f0;"><tbody>{yt_rows}</tbody></table>'
    else:
        yt_table = '<p style="font-size:12px;color:#64748b;margin:0 0 8px 0;">近 14 天内暂无公开新视频。</p>'
    stale_yt_note = (
        '<div style="font-size:11.3px;color:#94a3b8;margin-bottom:8px;">已自动折叠近 14 天无更新频道：'
        + "、".join(f'<a href="{html.escape(y["home"])}" style="color:#94a3b8;">{html.escape(y["name"])}</a>(最近 {y["last_date"]})' for y in stale_yts)
        + "</div>"
    ) if stale_yts else ""

    return f"""<!DOCTYPE html>
<html lang="zh-CN">
<head><meta charset="UTF-8"><meta name="viewport" content="width=device-width,initial-scale=1.0">
<title>投资每日简报 · {date_cn}</title></head>
<body style="margin:0;padding:0;background-color:#f3f5f8;font-family:-apple-system,BlinkMacSystemFont,'PingFang SC','Hiragino Sans GB','Microsoft YaHei',Arial,sans-serif;color:#1e293b;line-height:1.6;">
<table role="presentation" width="100%" cellpadding="0" cellspacing="0" border="0" style="background-color:#f3f5f8;padding:16px 8px;">
<tr><td align="center">
<table role="presentation" width="100%" cellpadding="0" cellspacing="0" border="0" style="max-width:820px;background-color:#ffffff;border-radius:12px;overflow:hidden;border:1px solid #e2e8f0;">
<tr>
<td style="background-color:#0f172a;padding:22px 26px 18px 26px;color:#ffffff;">
<div style="font-size:11.2px;letter-spacing:1.3px;color:#94a3b8;margin-bottom:5px;">CLOUD DAILY INVESTMENT BRIEFING V2 · {date_iso}</div>
<h1 style="margin:0 0 7px 0;font-size:21px;font-weight:700;color:#ffffff;">投资每日简报 · {date_cn}（0基础分 + 5年历史PE/PB分位 + 股东回报 + 高位逃顶预警）</h1>
<p style="margin:0;font-size:12.4px;color:#cbd5e1;">仅保留近 14 天新更新 · 主动 ETF 真实调仓对比 · 352 股全扫描直达公网 K 线柱状图</p>
<div style="margin-top:11px;padding-top:9px;border-top:1px solid #334155;font-size:11.8px;color:#94a3b8;">
刷新时间：{html.escape(snap.get("generated_at", date_iso))} ｜ 已覆盖 <strong>{snap.get("fundamentals_covered", 0)}/{snap.get("equity_count", 0)}</strong> 只正股 5 年历史 PE/PB 分位与股东回报率<br>
🌐 <a href="{PUBLIC_URL}" style="color:#60a5fa;font-weight:700;">打开 352 股公网交互 K 线柱状图面板</a> ｜ 📖 <a href="{PUBLIC_URL}#rules" style="color:#93c5fd;font-weight:700;">查看 0 基础分公式与 6 大逃顶图形说明</a>
</div>
</td>
</tr>
<tr><td style="padding:20px 26px;">

<h2 style="margin:0 0 10px 0;padding-bottom:6px;border-bottom:2px solid #1d4ed8;font-size:16.8px;color:#0f172a;">一、350+ 自选股 0 基础分扫描 &amp; 高位逃顶图形警报</h2>
<table width="100%" cellpadding="0" cellspacing="0" border="0" style="border-collapse:collapse;font-size:11.9px;margin-bottom:10px;border:1px solid #e2e8f0;">
<thead><tr style="background-color:#eff6ff;color:#1e3a8a;text-align:left;">
<th style="padding:5px 8px;border-bottom:1px solid #cbd5e1;">主要指数</th>
<th style="padding:5px 8px;border-bottom:1px solid #cbd5e1;">交易日</th>
<th style="padding:5px 8px;border-bottom:1px solid #cbd5e1;">最新点位</th>
<th style="padding:5px 8px;border-bottom:1px solid #cbd5e1;">日涨跌</th>
</tr></thead>
<tbody>{idx_rows}</tbody>
</table>

<div style="background-color:#eff6ff;border:1px solid #bfdbfe;border-radius:8px;padding:8px 12px;margin-bottom:12px;font-size:11.9px;color:#1e3a8a;">
<strong>📊 五大市场自选正股广度：</strong>{mkt_line}<br>
<span style="font-size:11.2px;color:#2563eb;">💡 评分已彻底删除基础分（0 起步，负分=危险，高分=历史低估+高股东回报+吸筹）；点击任意公司名直达公网 K 线图与 M 头颈线/破位标注。</span>
</div>

<table width="100%" cellpadding="0" cellspacing="0" border="0" style="border-collapse:collapse;font-size:11.8px;margin-bottom:12px;border:1px solid #e2e8f0;">
<thead><tr>
<th style="padding:6px 8px;background-color:#ecfdf5;color:#065f46;border-bottom:1px solid #a7f3d0;text-align:left;width:50%;">🎯 高分买点关注（5年历史低PE/PB + 高股东回报 + 吸筹）</th>
<th style="padding:6px 8px;background-color:#fef2f2;color:#991b1b;border-bottom:1px solid #fecaca;text-align:left;width:50%;">🚨 高位逃顶 / 跑路图形预警（双顶破位 / 二次破位 / 主力派发）</th>
</tr></thead>
<tbody><tr>
<td style="padding:7px 8px;vertical-align:top;border-right:1px solid #e2e8f0;">{buy_html}</td>
<td style="padding:7px 8px;vertical-align:top;">{exit_html}</td>
</tr></tbody>
</table>

<table width="100%" cellpadding="0" cellspacing="0" border="0" style="border-collapse:collapse;font-size:11.7px;margin-bottom:10px;border:1px solid #e2e8f0;">
<thead><tr>
<th style="padding:5px 8px;background-color:#f0fdf4;color:#166534;border-bottom:1px solid #bbf7d0;text-align:left;width:50%;">📈 全自选正股涨幅 Top 8</th>
<th style="padding:5px 8px;background-color:#fef2f2;color:#991b1b;border-bottom:1px solid #fecaca;text-align:left;width:50%;">📉 全自选正股跌幅 Top 8</th>
</tr></thead>
<tbody><tr>
<td style="padding:6px 8px;vertical-align:top;border-right:1px solid #e2e8f0;">{render_movers(snap.get("top_gainers_equities", []))}</td>
<td style="padding:6px 8px;vertical-align:top;">{render_movers(snap.get("top_losers_equities", []))}</td>
</tr></tbody>
</table>

<div style="background-color:#f8fafc;border:1px solid #e2e8f0;border-radius:7px;padding:8px 12px;margin-bottom:18px;font-size:11.8px;color:#334155;">
<strong>🔥 今日放量异动（量比 ≥ 1.8x）：</strong>{vol_lines}
</div>

<h2 style="margin:18px 0 9px 0;padding-bottom:6px;border-bottom:2px solid #0f766e;font-size:16.8px;color:#0f172a;">二、港股回购近 3 日快讯与披露易直达</h2>
<ul style="margin:0 0 16px 0;padding-left:18px;font-size:12px;color:#334155;">{hk_news_html}</ul>

<h2 style="margin:18px 0 9px 0;padding-bottom:6px;border-bottom:2px solid #7c3aed;font-size:16.8px;color:#0f172a;">三、Substack 投资人最新文章（仅展示近 14 天新更新）</h2>
{sub_table}{stale_sub_note}

<h2 style="margin:18px 0 9px 0;padding-bottom:6px;border-bottom:2px solid #0369a1;font-size:16.8px;color:#0f172a;">四、10 只主动美股 ETF 真实调仓监控（增减仓优先 + 核心持仓）</h2>
<table width="100%" cellpadding="0" cellspacing="0" border="0" style="border-collapse:collapse;font-size:11.8px;margin-bottom:16px;border:1px solid #e2e8f0;">
<tbody>{"".join(etf_rows)}</tbody>
</table>

<h2 style="margin:18px 0 9px 0;padding-bottom:6px;border-bottom:2px solid #dc2626;font-size:16.8px;color:#0f172a;">五、YouTube 关注博主最新视频（仅展示近 14 天新更新）</h2>
{yt_table}{stale_yt_note}

</td></tr>
<tr><td style="background-color:#f8fafc;padding:13px 26px;border-top:1px solid #e2e8f0;font-size:11.2px;color:#64748b;">
<strong>说明：</strong>本简报由 GitHub Actions 云端自动生成，所有 5 年历史 PE/PB 分位、股东回报率与逃顶图形均基于公开财报与行情实时运算，仅供个人研究参考，不构成投资建议。
</td></tr>
</table>
</td></tr></table>
</body></html>"""


def send_smtp(subject: str, html_body: str):
    host = os.environ.get("SMTP_HOST", "smtp.qq.com")
    port = int(os.environ.get("SMTP_PORT", "465"))
    user = os.environ.get("SMTP_USER", "")
    password = os.environ.get("SMTP_PASS", "")
    rcpts = [r.strip() for r in os.environ.get("RECIPIENTS", "").split(",") if r.strip()]
    if not user or not password or not rcpts:
        raise RuntimeError("Missing SMTP_USER / SMTP_PASS / RECIPIENTS in environment secrets.")

    msg = MIMEText(html_body, "html", "utf-8")
    msg["From"] = formataddr((str(Header("投资每日简报", "utf-8")), user))
    msg["To"] = ", ".join(rcpts)
    msg["Subject"] = Header(subject, "utf-8")

    ctx = ssl.create_default_context()
    if port == 465:
        with smtplib.SMTP_SSL(host, port, context=ctx, timeout=30) as s:
            s.login(user, password)
            s.sendmail(user, rcpts, msg.as_string())
    else:
        with smtplib.SMTP(host, port, timeout=30) as s:
            s.ehlo()
            s.starttls(context=ctx)
            s.ehlo()
            s.login(user, password)
            s.sendmail(user, rcpts, msg.as_string())
    print(f"SUCCESS: Sent '{subject}' to {len(rcpts)} recipients via {host}:{port}.")


def main() -> int:
    if not SNAP_PATH.exists():
        print("ERROR: data/watchlist_latest.json not found.")
        return 1
    snap = json.loads(SNAP_PATH.read_text(encoding="utf-8"))
    prev_etf_snap = {}
    if ETF_SNAP_PATH.exists():
        try:
            prev_etf_snap = json.loads(ETF_SNAP_PATH.read_text(encoding="utf-8"))
        except Exception:
            prev_etf_snap = {}

    cst = datetime.timezone(datetime.timedelta(hours=8))
    now_cst = datetime.datetime.now(cst)
    now_ts = now_cst.timestamp()

    with ThreadPoolExecutor(max_workers=12) as ex:
        f_idx = ex.submit(fetch_indices)
        f_hk = ex.submit(fetch_hk_buyback_news)
        f_subs = [ex.submit(fetch_substack, a, now_ts) for a in SUBSTACK_AUTHORS]
        f_etfs = {tk: ex.submit(fetch_etf_full, tk) for tk, *_ in ACTIVE_ETFS}
        f_yts = [ex.submit(fetch_youtube, c, now_ts) for c in YOUTUBE_CREATORS]

        indices = f_idx.result()
        hk_news = f_hk.result()
        substacks = [f.result() for f in f_subs]
        etf_data = {tk: f.result() for tk, f in f_etfs.items()}
        youtubes = [f.result() for f in f_yts]

    etf_diffs = {}
    new_etf_snap = {}
    for tk, *_ in ACTIVE_ETFS:
        cur_h = (etf_data.get(tk) or {}).get("holdings") or {}
        prev_h = (prev_etf_snap.get(tk) or {}).get("holdings") or {}
        etf_diffs[tk] = diff_etf_holdings(prev_h, cur_h)
        new_etf_snap[tk] = {
            "updated": (etf_data.get(tk) or {}).get("updated", ""),
            "saved_date": now_cst.strftime("%Y-%m-%d"),
            "holdings": cur_h if cur_h else prev_h,
        }
    ETF_SNAP_PATH.write_text(json.dumps(new_etf_snap, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")

    html_body = build_email_html(snap, indices, substacks, etf_data, etf_diffs, youtubes, hk_news, now_cst)
    if "雪球" in html_body or "xueqiu" in html_body.lower():
        html_body = re.sub(r"雪球|xueqiu", "", html_body, flags=re.I)

    (DATA_DIR / "latest_email_preview.html").write_text(html_body, encoding="utf-8")
    print(f"Built cloud email V2 HTML: {len(html_body.encode('utf-8'))/1024:.1f} KB")

    subject = f"投资每日简报 · {now_cst.strftime('%Y年%m月%d日')}（0基础分历史PE/PB分位 + 高位逃顶预警 + ETF调仓）"
    if os.environ.get("DRY_RUN") == "1":
        print("DRY_RUN=1, skipping SMTP send.")
        return 0
    send_smtp(subject, html_body)
    return 0


if __name__ == "__main__":
    sys.exit(main())
