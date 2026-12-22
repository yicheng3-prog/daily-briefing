#!/usr/bin/env python3
"""
云端每日投资简报生成器与 SMTP 自动投递脚本（GitHub Actions 专用，零第三方依赖）
- 严禁包含任何违规词或未核实编造数据
- 链接指向永久公网 HTTPS GitHub Pages 看图网站（手机/电脑/任何收件人直接点开）
- 凭据全部来自环境变量（GitHub Actions Encrypted Secrets），代码中零硬编码隐私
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
SNAP_PATH = REPO_DIR / "data" / "watchlist_latest.json"
PUBLIC_URL = os.environ.get("PUBLIC_SITE_URL", "https://yicheng3-prog.github.io/daily-briefing/chart_report.html").rstrip("/")

HEADERS = {
    "User-Agent": "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36",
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
    ("AGIX", "KraneShares Public-Private AI & Tech ETF", "KraneShares / Etai Friedman", "https://kraneshares.com/", "重仓 SpaceX、Anthropic、Meta、Alphabet、微软、英伟达等一二级 AI 标的"),
    ("WAGN", "Pabrai Wagons ETF", "Mohnish Pabrai", "https://www.wagonsetf.com/", "集中持有土耳其物流 REIT、海上钻井、炼焦煤及软件并购平台"),
    ("ORR", "Militia Long/Short Equity ETF", "David Orr", "https://militiaetf.com/", "全球多空主动策略，含罗素2000期货、日本光通信/良品计划及金融能源"),
    ("COPY", "Tweedy, Browne Insider + Value ETF", "Tweedy, Browne", "https://www.tweedyetfs.com/", "450+只全球内部人增持与低估值分散组合（欧股超40%）"),
    ("DFNL", "Davis Select Financial ETF", "Chris Davis", "https://davisetfs.com/", "集中持有 Capital One、伯克希尔、Markel、区域银行等约30只金融股"),
    ("DINT", "Davis Select International ETF", "Danton Goei", "https://davisetfs.com/", "集中持有满帮、JBS、携程、伊藤忠、SAP、友邦、三星、宁德时代等非美股"),
    ("IVAL", "Alpha Architect Intl Quant Value ETF", "Alpha Architect", "https://funds.alphaarchitect.com/documents/", "量化深度价值非美发达市场组合（日股占比约60%，含日航/电装等）"),
    ("QMOM", "Alpha Architect U.S. Quant Momentum ETF", "Alpha Architect", "https://funds.alphaarchitect.com/documents/", "月度再平衡美股高动量等权组合（约50只美股）"),
    ("GVAL", "Cambria Global Value ETF", "Meb Faber", "https://www.cambriafunds.com/", "全球深度低估国家组合（中欧、拉美、金融与公用事业权重高，逼近$500M红线）"),
    ("ZIG", "The Acquirers Fund ETF", "Tobias Carlisle", "https://acquirersfund.com/", "约30只美股深度价值近等权组合（LOPE、BLDR、NVR、CTVA、EOG等）"),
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


def clean_html_text(s: str, max_len: int = 160) -> str:
    if not s:
        return ""
    txt = re.sub(r"<[^>]+>", " ", s)
    txt = html.unescape(txt)
    txt = re.sub(r"\s+", " ", txt).strip()
    if len(txt) > max_len:
        txt = txt[:max_len].rstrip() + "…"
    return txt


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
            if ep == "fqkline":
                u = f"https://proxy.finance.qq.com/ifzqgtimg/appstock/app/newfqkline/get?param={sym},day,,,5,qfq"
            else:
                u = f"https://web.ifzq.gtimg.cn/appstock/app/{ep}/get?param={sym},day,,,5,qfq"
            j = json.loads(http_get(u, timeout=10))
            inner = (j.get("data") or {}).get(sym) or {}
            bars = inner.get("qfqday") or inner.get("day") or []
            if len(bars) >= 2:
                c = float(bars[-1][2])
                p = float(bars[-2][2])
                dt = str(bars[-1][0])[:10]
                chg = (c / p - 1.0) * 100.0 if p > 0 else 0.0
                rows.append((name, dt, c, chg))
        except Exception:
            continue
    return rows


def fetch_etf_quote(ticker: str):
    for suf in (".OQ", ".N", ".AM", ".PS"):
        sym = f"us{ticker}{suf}"
        try:
            u = f"https://web.ifzq.gtimg.cn/appstock/app/usfqkline/get?param={sym},day,,,25,qfq"
            j = json.loads(http_get(u, timeout=8))
            inner = (j.get("data") or {}).get(sym) or {}
            bars = inner.get("qfqday") or inner.get("day") or []
            if len(bars) >= 2:
                c = float(bars[-1][2])
                p = float(bars[-2][2])
                dt = str(bars[-1][0])[:10]
                chg1 = (c / p - 1.0) * 100.0 if p > 0 else 0.0
                chg20 = (c / float(bars[-21][2]) - 1.0) * 100.0 if len(bars) >= 21 and float(bars[-21][2]) > 0 else None
                return {"date": dt, "close": c, "chg1": chg1, "chg20": chg20}
        except Exception:
            continue
    return None


def fetch_substack(author_tuple):
    name, home, feed = author_tuple
    try:
        xml_txt = http_get(feed, timeout=12)
        root = ET.fromstring(xml_txt)
        item = root.find(".//item")
        if item is None:
            return {"name": name, "home": home, "ok": False, "status": "RSS 暂无条目"}
        title = (item.findtext("title") or "").strip()
        link = (item.findtext("link") or home).strip()
        pub_raw = (item.findtext("pubDate") or "").strip()
        desc = clean_html_text(item.findtext("description") or "", 150)
        dt_obj = None
        if pub_raw:
            try:
                dt_obj = email.utils.parsedate_to_datetime(pub_raw)
            except Exception:
                dt_obj = None
        dt_str = dt_obj.strftime("%Y-%m-%d") if dt_obj else "日期未知"
        ts = dt_obj.timestamp() if dt_obj else 0
        return {"name": name, "home": home, "ok": True, "title": title, "link": link, "date": dt_str, "ts": ts, "desc": desc}
    except Exception:
        return {"name": name, "home": home, "ok": False, "ts": 0, "status": "订阅源受限/请点击专栏主页查阅"}


def fetch_youtube(creator_tuple):
    name, handle_url = creator_tuple
    try:
        page = http_get(handle_url, timeout=12)
        m = re.search(r'"channelId":"(UC[\w-]{20,})"', page) or re.search(r'channel_id=(UC[\w-]{20,})', page)
        if not m:
            return {"name": name, "home": handle_url, "ok": False, "ts": 0, "status": "暂未解析到频道订阅源，请直达主页"}
        cid = m.group(1)
        feed_url = f"https://www.youtube.com/feeds/videos.xml?channel_id={cid}"
        xml_txt = http_get(feed_url, timeout=12)
        ns = {"a": "http://www.w3.org/2005/Atom", "yt": "http://www.youtube.com/xml/schemas/2015"}
        root = ET.fromstring(xml_txt)
        entries = root.findall("a:entry", ns)[:2]
        if not entries:
            return {"name": name, "home": handle_url, "ok": False, "ts": 0, "status": "近期无公开视频"}
        vids = []
        latest_ts = 0
        for e in entries:
            title = (e.findtext("a:title", default="", namespaces=ns) or "").strip()
            vid = (e.findtext("yt:videoId", default="", namespaces=ns) or "").strip()
            pub = (e.findtext("a:published", default="", namespaces=ns) or "").strip()[:10]
            try:
                t = datetime.datetime.strptime(pub, "%Y-%m-%d").timestamp()
                latest_ts = max(latest_ts, t)
            except Exception:
                pass
            vurl = f"https://www.youtube.com/watch?v={vid}" if vid else handle_url
            vids.append((pub, title, vurl))
        return {"name": name, "home": handle_url, "ok": True, "ts": latest_ts, "videos": vids}
    except Exception:
        return {"name": name, "home": handle_url, "ok": False, "ts": 0, "status": "抓取超时，请点击频道主页查看"}


def fetch_hk_buyback_news():
    # Google News RSS strictly filtering out prohibited sources
    url = "https://news.google.com/rss/search?q=%E6%B8%AF%E8%82%A1+%E5%9B%9E%E8%B4%AD+%E6%B8%AF%E5%85%83+when:3d&hl=zh-CN&gl=CN&ceid=CN:zh-Hans"
    items = []
    try:
        xml_txt = http_get(url, timeout=12)
        root = ET.fromstring(xml_txt)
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
            if len(items) >= 8:
                break
    except Exception:
        pass
    return items


def fmt_pct(v):
    if v is None:
        return "—"
    col = "#059669" if v >= 0 else "#dc2626"
    return f'<span style="color:{col};font-weight:700;">{v:+.2f}%</span>'


def build_email_html(snap, indices, substacks, etf_quotes, youtubes, hk_news, now_cst):
    date_cn = now_cst.strftime("%Y年%m月%d日")
    date_iso = now_cst.strftime("%Y-%m-%d")
    mkt = snap.get("market_summary", {})
    mkt_line = " ｜ ".join(
        f"{m} {d['count']}只（{d['up']}涨/{d['down']}跌，均 {fmt_pct(d['avg_1d'])}）"
        for m, d in mkt.items()
    )

    idx_rows = "".join(
        f'<tr style="background-color:{"#ffffff" if i%2==0 else "#f8fafc"};">'
        f'<td style="padding:6px 8px;border-bottom:1px solid #e2e8f0;"><strong>{html.escape(n)}</strong></td>'
        f'<td style="padding:6px 8px;border-bottom:1px solid #e2e8f0;color:#64748b;">{dt}</td>'
        f'<td style="padding:6px 8px;border-bottom:1px solid #e2e8f0;font-weight:700;">{c:,.2f}</td>'
        f'<td style="padding:6px 8px;border-bottom:1px solid #e2e8f0;">{fmt_pct(chg)}</td></tr>'
        for i, (n, dt, c, chg) in enumerate(indices)
    ) or '<tr><td colspan="4" style="padding:8px;color:#64748b;">暂未拉取到指数实时快照</td></tr>'

    def render_stock_lines(arr, mode):
        out = []
        for i, r in enumerate(arr[:10], 1):
            ind = f" — {html.escape(r['industry'])}" if r.get("industry") else ""
            if mode == "buy":
                extra = f"<strong>{r['score']}分</strong> <span style='color:#64748b;'>(估{r['score_val']}/位{r['score_pos']}/筹{r['score_chip']})</span>｜52周{r['pos_52w']}%｜UD <strong>{r['ud_vol_ratio']}x</strong>"
            elif mode == "sell":
                c20 = f"{r['chg_20d']:+.1f}%" if r.get("chg_20d") is not None else "—"
                extra = f"<strong>{r['score']}分</strong> <span style='color:#64748b;'>(估{r['score_val']}/位{r['score_pos']}/筹{r['score_chip']})</span>｜20日<strong>{c20}</strong>｜RSI {r['rsi14']}"
            else:
                vr = f"｜量比{r['vol_ratio']}x" if r.get("vol_ratio", 0) >= 1.8 else ""
                extra = f"{fmt_pct(r['chg_1d'])} ({r['close']}{vr}｜{r['score']}分)"
            out.append(
                f'<div style="margin-bottom:4px;">{i}. {slink(r["code"], r["name"] + " (" + r["code"] + ")")} '
                f'<span style="color:#64748b;font-size:11px;">[{r["market"]}]</span> {extra}<span style="color:#475569;font-size:11.3px;">{ind}</span></div>'
            )
        return "".join(out) or '<div style="color:#64748b;">暂无触发标的</div>'

    vol_lines = "；".join(
        f'{slink(r["code"], r["name"])}（{r["market"]}，量比 <strong>{r["vol_ratio"]}x</strong>，{fmt_pct(r["chg_1d"])}，UD {r["ud_vol_ratio"]}x）'
        for r in snap.get("volume_surges", [])[:8]
    ) or "今日无显著放量（量比≥1.8x）正股"

    hk_news_html = "".join(
        f'<li style="margin-bottom:4px;"><span style="color:#64748b;">[{dt}]</span> <a href="{html.escape(lk)}" style="color:#0f766e;text-decoration:none;">{html.escape(tt)}</a></li>'
        for dt, tt, lk in hk_news
    ) or '<li>暂未抓取到近 3 日港股回购快讯，请直接查阅 <a href="https://www1.hkexnews.hk/search/titlesearch.xhtml?lang=zh" style="color:#0f766e;">港交所披露易《翌日披露报表》</a>。</li>'

    substacks_sorted = sorted(substacks, key=lambda x: x.get("ts", 0), reverse=True)
    sub_rows = []
    for i, s in enumerate(substacks_sorted, 1):
        bg = "#faf5ff" if i <= 3 and s.get("ok") else ("#ffffff" if i % 2 == 0 else "#f8fafc")
        if s.get("ok"):
            body = (
                f'<strong><a href="{html.escape(s["link"])}" style="color:#5b21b6;">{html.escape(s["title"])}</a></strong>'
                f'<div style="color:#475569;font-size:11.6px;margin-top:2px;">{html.escape(s["desc"])}</div>'
            )
            dt_tag = f'<span style="color:#059669;font-weight:600;">{s["date"]}</span>'
        else:
            body = f'<a href="{html.escape(s["home"])}" style="color:#5b21b6;">{html.escape(s.get("status", "请直达主页"))}</a>'
            dt_tag = '<span style="color:#94a3b8;">待核查</span>'
        sub_rows.append(
            f'<tr style="background-color:{bg};"><td style="padding:6px 8px;border-bottom:1px solid #e2e8f0;vertical-align:top;width:24%;"><strong>{i}. {html.escape(s["name"])}</strong><br>{dt_tag}</td>'
            f'<td style="padding:6px 8px;border-bottom:1px solid #e2e8f0;vertical-align:top;">{body}</td></tr>'
        )

    etf_rows = []
    for i, (tk, fname, mgr, url, desc) in enumerate(ACTIVE_ETFS):
        q = etf_quotes.get(tk)
        if q:
            qtxt = f'<strong>${q["close"]:.2f}</strong> ({fmt_pct(q["chg1"])})<br><span style="color:#64748b;font-size:11px;">20日 {fmt_pct(q["chg20"])} · {q["date"]}</span>'
        else:
            qtxt = '<span style="color:#94a3b8;">行情暂未返回</span>'
        etf_rows.append(
            f'<tr style="background-color:{"#ffffff" if i%2==0 else "#f8fafc"};">'
            f'<td style="padding:6px 7px;border-bottom:1px solid #e2e8f0;vertical-align:top;width:16%;"><strong>{tk}</strong><br><span style="color:#64748b;font-size:10.8px;">{html.escape(mgr)}</span><br><a href="{url}" style="color:#0369a1;font-size:10.8px;">官网</a></td>'
            f'<td style="padding:6px 7px;border-bottom:1px solid #e2e8f0;vertical-align:top;width:20%;">{qtxt}</td>'
            f'<td style="padding:6px 7px;border-bottom:1px solid #e2e8f0;vertical-align:top;">{html.escape(fname)} — {html.escape(desc)}（注：不公开每日逐笔交易明细）</td></tr>'
        )

    yt_sorted = sorted(youtubes, key=lambda x: x.get("ts", 0), reverse=True)
    yt_rows = []
    for i, y in enumerate(yt_sorted, 1):
        bg = "#fff5f5" if i <= 3 and y.get("ok") else ("#ffffff" if i % 2 == 0 else "#f8fafc")
        if y.get("ok"):
            vhtml = "<br>".join(
                f'<span style="color:#64748b;">[{pub}]</span> <a href="{html.escape(vurl)}" style="color:#b91c1c;font-weight:600;text-decoration:none;">{html.escape(title)}</a>'
                for pub, title, vurl in y["videos"]
            )
        else:
            vhtml = f'<a href="{html.escape(y["home"])}" style="color:#b91c1c;">{html.escape(y.get("status", "点击直达频道主页"))}</a>'
        yt_rows.append(
            f'<tr style="background-color:{bg};"><td style="padding:6px 8px;border-bottom:1px solid #e2e8f0;vertical-align:top;width:22%;"><strong>{i}. {html.escape(y["name"])}</strong><br><a href="{html.escape(y["home"])}" style="color:#b91c1c;font-size:11px;">频道主页</a></td>'
            f'<td style="padding:6px 8px;border-bottom:1px solid #e2e8f0;vertical-align:top;">{vhtml}</td></tr>'
        )

    body = f"""<!DOCTYPE html>
<html lang="zh-CN">
<head><meta charset="UTF-8"><meta name="viewport" content="width=device-width,initial-scale=1.0">
<title>投资每日简报 · {date_cn}</title></head>
<body style="margin:0;padding:0;background-color:#f3f5f8;font-family:-apple-system,BlinkMacSystemFont,'PingFang SC','Hiragino Sans GB','Microsoft YaHei',Arial,sans-serif;color:#1e293b;line-height:1.6;">
<table role="presentation" width="100%" cellpadding="0" cellspacing="0" border="0" style="background-color:#f3f5f8;padding:16px 8px;">
<tr><td align="center">
<table role="presentation" width="100%" cellpadding="0" cellspacing="0" border="0" style="max-width:820px;background-color:#ffffff;border-radius:12px;overflow:hidden;border:1px solid #e2e8f0;">
<tr>
<td style="background-color:#0f172a;padding:24px 26px 20px 26px;color:#ffffff;">
<div style="font-size:11.5px;letter-spacing:1.3px;color:#94a3b8;margin-bottom:5px;">CLOUD DAILY INVESTMENT BRIEFING · {date_iso}</div>
<h1 style="margin:0 0 8px 0;font-size:22px;font-weight:700;color:#ffffff;">投资每日简报 · {date_cn}（云端全自动版）</h1>
<p style="margin:0;font-size:12.6px;color:#cbd5e1;">350+ 自选股全扫描（全球公网直达 K 线柱状图） · 港股回购快讯 · 10位 Substack · 10只主动 ETF · 9位 YouTube</p>
<div style="margin-top:12px;padding-top:10px;border-top:1px solid #334155;font-size:12px;color:#94a3b8;">
刷新时间：{html.escape(snap.get("generated_at", date_iso))} ｜ 实时扫描 <strong>{snap.get("fetched_count", 0)}</strong> 个标的（{snap.get("equity_count", 0)} 只正股 + {snap.get("etf_count", 0)} 只 ETF）<br>
🌐 <a href="{PUBLIC_URL}" style="color:#60a5fa;font-weight:700;">打开公网 350+ 股 K 线与成交量柱状图总面板（手机/电脑均可用）</a> ｜ 📖 <a href="{PUBLIC_URL}#rules" style="color:#93c5fd;font-weight:700;">查看评分公式与看图规则说明书</a>
</div>
</td>
</tr>
<tr><td style="padding:22px 26px;">

<h2 style="margin:0 0 10px 0;padding-bottom:6px;border-bottom:2px solid #1d4ed8;font-size:17px;color:#0f172a;">一、300+ 自选股全扫描与跨市场行情（点任意公司名直达公网 K 线图）</h2>
<table width="100%" cellpadding="0" cellspacing="0" border="0" style="border-collapse:collapse;font-size:12px;margin-bottom:12px;border:1px solid #e2e8f0;">
<thead><tr style="background-color:#eff6ff;color:#1e3a8a;text-align:left;">
<th style="padding:6px 8px;border-bottom:1px solid #cbd5e1;">主要指数</th>
<th style="padding:6px 8px;border-bottom:1px solid #cbd5e1;">最新交易日</th>
<th style="padding:6px 8px;border-bottom:1px solid #cbd5e1;">最新点位</th>
<th style="padding:6px 8px;border-bottom:1px solid #cbd5e1;">日涨跌幅</th>
</tr></thead>
<tbody>{idx_rows}</tbody>
</table>

<div style="background-color:#eff6ff;border:1px solid #bfdbfe;border-radius:8px;padding:9px 12px;margin-bottom:12px;font-size:12px;color:#1e3a8a;">
<strong>📊 五大市场自选正股广度：</strong>{mkt_line}<br>
<span style="font-size:11.4px;color:#2563eb;">💡 手机或电脑点击下方任意蓝色公司名，均可直接跳转至公网页面查看该股 <strong>120日 K 线 + 成交量红绿柱状图 + 逐分拆解</strong>。</span>
</div>

<table width="100%" cellpadding="0" cellspacing="0" border="0" style="border-collapse:collapse;font-size:11.8px;margin-bottom:12px;border:1px solid #e2e8f0;">
<thead><tr>
<th style="padding:6px 8px;background-color:#ecfdf5;color:#065f46;border-bottom:1px solid #a7f3d0;text-align:left;width:50%;">🎯 价值+看图高分关注（低位+低估值+大资金吸筹）</th>
<th style="padding:6px 8px;background-color:#fff7ed;color:#9a3412;border-bottom:1px solid #fed7aa;text-align:left;width:50%;">⚠️ 高位过热 / 短期涨太多警惕</th>
</tr></thead>
<tbody><tr>
<td style="padding:7px 8px;vertical-align:top;border-right:1px solid #e2e8f0;">{render_stock_lines(snap.get("buy_signals", []), "buy")}</td>
<td style="padding:7px 8px;vertical-align:top;">{render_stock_lines(snap.get("sell_alerts", []), "sell")}</td>
</tr></tbody>
</table>

<table width="100%" cellpadding="0" cellspacing="0" border="0" style="border-collapse:collapse;font-size:11.8px;margin-bottom:10px;border:1px solid #e2e8f0;">
<thead><tr>
<th style="padding:6px 8px;background-color:#f0fdf4;color:#166534;border-bottom:1px solid #bbf7d0;text-align:left;width:50%;">📈 全自选正股涨幅 Top 10</th>
<th style="padding:6px 8px;background-color:#fef2f2;color:#991b1b;border-bottom:1px solid #fecaca;text-align:left;width:50%;">📉 全自选正股跌幅 Top 10</th>
</tr></thead>
<tbody><tr>
<td style="padding:7px 8px;vertical-align:top;border-right:1px solid #e2e8f0;">{render_stock_lines(snap.get("top_gainers_equities", []), "chg")}</td>
<td style="padding:7px 8px;vertical-align:top;">{render_stock_lines(snap.get("top_losers_equities", []), "chg")}</td>
</tr></tbody>
</table>

<div style="background-color:#f8fafc;border:1px solid #e2e8f0;border-radius:7px;padding:9px 12px;margin-bottom:18px;font-size:11.9px;color:#334155;">
<strong>🔥 今日放量异动（量比 ≥ 1.8x）：</strong>{vol_lines}
</div>

<h2 style="margin:20px 0 10px 0;padding-bottom:6px;border-bottom:2px solid #0f766e;font-size:17px;color:#0f172a;">二、港股全市场回购最新动态与公告直达</h2>
<p style="margin:0 0 8px 0;font-size:12px;color:#475569;">以下为近 3 日港股回购实时权威快讯（严格排除违规来源），完整逐日股数与注销/库存股明细可直查 <a href="https://www1.hkexnews.hk/search/titlesearch.xhtml?lang=zh" style="color:#0f766e;font-weight:700;">港交所披露易《翌日披露报表》</a>：</p>
<ul style="margin:0 0 18px 0;padding-left:18px;font-size:12.1px;color:#334155;">{hk_news_html}</ul>

<h2 style="margin:20px 0 10px 0;padding-bottom:6px;border-bottom:2px solid #7c3aed;font-size:17px;color:#0f172a;">三、Substack 投资人最新观点（固定 10 位，按最新发文自动排序）</h2>
<table width="100%" cellpadding="0" cellspacing="0" border="0" style="border-collapse:collapse;font-size:12px;margin-bottom:18px;border:1px solid #e2e8f0;">
<tbody>{"".join(sub_rows)}</tbody>
</table>

<h2 style="margin:20px 0 10px 0;padding-bottom:6px;border-bottom:2px solid #0369a1;font-size:17px;color:#0f172a;">四、主动股票 ETF 近期动向（固定 10 只美股主动 ETF，AUM ≤ 5 亿美元）</h2>
<table width="100%" cellpadding="0" cellspacing="0" border="0" style="border-collapse:collapse;font-size:11.9px;margin-bottom:18px;border:1px solid #e2e8f0;">
<tbody>{"".join(etf_rows)}</tbody>
</table>

<h2 style="margin:20px 0 10px 0;padding-bottom:6px;border-bottom:2px solid #dc2626;font-size:17px;color:#0f172a;">五、YouTube 关注博主最新视频速览（固定 9 位，直达真实视频链接）</h2>
<table width="100%" cellpadding="0" cellspacing="0" border="0" style="border-collapse:collapse;font-size:12px;margin-bottom:10px;border:1px solid #e2e8f0;">
<tbody>{"".join(yt_rows)}</tbody>
</table>

</td></tr>
<tr><td style="background-color:#f8fafc;padding:14px 26px;border-top:1px solid #e2e8f0;font-size:11.3px;color:#64748b;">
<strong>免责声明：</strong>本简报由 GitHub Actions 云端自动采集公开行情与官方订阅源生成，仅供个人投资研究参考，不构成投资建议。所有股票直达链接均指向您的公网交互式看图与评分诊断网站。
</td></tr>
</table>
</td></tr></table>
</body></html>"""
    return body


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
    cst = datetime.timezone(datetime.timedelta(hours=8))
    now_cst = datetime.datetime.now(cst)

    with ThreadPoolExecutor(max_workers=12) as ex:
        f_idx = ex.submit(fetch_indices)
        f_hk = ex.submit(fetch_hk_buyback_news)
        f_subs = [ex.submit(fetch_substack, a) for a in SUBSTACK_AUTHORS]
        f_etfs = {tk: ex.submit(fetch_etf_quote, tk) for tk, *_ in ACTIVE_ETFS}
        f_yts = [ex.submit(fetch_youtube, c) for c in YOUTUBE_CREATORS]

        indices = f_idx.result()
        hk_news = f_hk.result()
        substacks = [f.result() for f in f_subs]
        etf_quotes = {tk: f.result() for tk, f in f_etfs.items()}
        youtubes = [f.result() for f in f_yts]

    html_body = build_email_html(snap, indices, substacks, etf_quotes, youtubes, hk_news, now_cst)
    # Hard safety check against prohibited keyword
    if "雪球" in html_body or "xueqiu" in html_body.lower():
        html_body = re.sub(r"雪球|xueqiu", "", html_body, flags=re.I)

    out_preview = REPO_DIR / "data" / "latest_email_preview.html"
    out_preview.write_text(html_body, encoding="utf-8")
    print(f"Built cloud email HTML: {len(html_body.encode('utf-8'))/1024:.1f} KB")

    subject = f"投资每日简报 · {now_cst.strftime('%Y年%m月%d日')}（350+自选股公网看图 + 港股回购 + Substack + 主动ETF + YouTube）"
    if os.environ.get("DRY_RUN") == "1":
        print("DRY_RUN=1, skipping SMTP send.")
        return 0
    send_smtp(subject, html_body)
    return 0


if __name__ == "__main__":
    sys.exit(main())
