#!/usr/bin/env python3
"""
云端每日投资简报生成器与 SMTP 自动投递脚本（V3 升级版）：
  1. 0 基础分 + 5年历史 PE/PB 分位 + 股东回报率 + 6 大经典高位逃顶图形 + 近 1 周排名飙升/骤降/高位降温追踪
  2. 零 Token 纯 Python 直连抓取 WorkBuddy 港股看板（?sharecode=B427P6J7SH）：
     - 近 5 个交易日港股高占比回购 & 重要股东/产业资本增持（严格剔除单日 <50万港元、港股市值 <7亿港元及托管借贷噪音）
     - 自动匹配腾讯实时港股市值 + 东方财富港股 F10 一句话主营业务介绍（持久化缓存）
     - 自动提取当期《中国市场日度复盘（A+港股）》《美国市场日度复盘》核心结论与要点 + 最新《深度周报》摘要
     - 提供增持/回购、每日日报（含当期全文直链）、每周复盘、深度周报一键直达链接
  3. Substack & YouTube 严格近 14 天过滤；10 只主动 ETF 每日持仓股数对比抓真实调仓
  4. 全局严禁包含任何雪球（Xueqiu）内容或链接
"""

import base64
from collections import defaultdict
import datetime
import email.utils
import gzip
import html
import http.cookiejar
import json
import os
import pathlib
import re
import smtplib
import ssl
import sys
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
import zlib
from concurrent.futures import ThreadPoolExecutor
from email.header import Header
from email.mime.text import MIMEText
from email.utils import formataddr

REPO_DIR = pathlib.Path(__file__).resolve().parent.parent
DATA_DIR = REPO_DIR / "data"
SNAP_PATH = DATA_DIR / "watchlist_latest.json"
ETF_SNAP_PATH = DATA_DIR / "etf_holdings_snapshot.json"
HK_PROF_CACHE_PATH = DATA_DIR / "hk_company_profiles.json"
PUBLIC_URL = os.environ.get("PUBLIC_SITE_URL", "https://yicheng3-prog.github.io/daily-briefing/chart_report.html").rstrip("/")

WB_BASE_URL = os.environ.get("WB_BASE_URL", "https://stock-52w-high-dashboard-72044.app.workbuddy.host").rstrip("/")
WB_SHARECODE = os.environ.get("WB_SHARECODE", "B427P6J7SH").strip()

HEADERS = {
    "User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36",
    "Accept": "*/*",
}

HK_BIZ_FALLBACK = {
    "02460": "[食物饮品] 中国包装饮用水及饮料龙头企业，拥有“怡宝”等核心饮用水及茶饮品牌",
    "09611": "[资讯科技器材] 全球领先的智能手机、平板电脑及 AIoT 智能硬件 ODM 研发与制造服务商",
    "00861": "[软件服务] 神州数码控股旗下大数据、智慧供应链及政企数字化软件科技服务提供商",
    "01065": "[公用事业] 主营污水处理、自来水供水、再生水利用及环保新能源特许经营业务",
    "01288": "[银行] 中国四大国有大型商业银行之一，提供全面公司金融、零售银行及三农金融服务",
    "06058": "[其他金融] 兴业证券旗下香港综合投融资平台，主营证券经纪、企业融资、资管及固定收益业务",
    "00345": "[食物饮品] 主营植物蛋白饮品（维他奶豆奶）及即饮茶（维他柠檬茶等）的研发、生产与全球分销",
    "01837": "[食物饮品] 中国天然健康食品龙头企业，主营谷物营养粉、食养冲调食品的研发生产与全渠道销售",
    "00700": "[软件服务] 中国互联网科技龙头，主营社交平台（微信/QQ）、网络游戏、数字广告、金融科技及云计算",
    "09988": "[专业零售] 全球领先的电商与云计算集团，主营淘宝天猫电商、国际数字商业、阿里云及菜鸟物流",
    "03690": "[软件服务] 中国本地生活服务电商龙头，主营餐饮外卖、到店酒旅、美团闪购及社区即时零售业务",
    "01810": "[资讯科技器材] 全球领先的智能手机、IoT 消费电子及智能电动汽车研发制造商",
    "00732": "[工业工程] 主营高质量液晶显示器（LCD/OLED）及组件、软硬印刷电路板与车载智能触控显示产品制造",
    "06155": "[半导体·18C] 端侧 AI 芯片与智能显示触控芯片设计企业，主营车载智能座舱 MCU、触控及人机交互芯片",
    "06678": "[半导体] 代码型闪存芯片设计企业，主营 NOR Flash、SLC NAND Flash 及 MCU 存储控制芯片研发销售",
    "09875": "[半导体] 功率半导体与信号链芯片设计商，主营车规/工规功率器件（IGBT/SiC）及智能传感音频芯片",
    "03917": "[新能源材料] 国内头部锂离子电池电解液研发制造商，客户覆盖主流动力与储能电池厂商",
    "06800": "[半导体存储] 全球出货量第一的独立嵌入式存储厂商，主营 eMMC/UFS/LPDDR 嵌入式存储及 SSD/内存模组",
    "02437": "[纺织及服饰] 中国本土专业户外服饰与功能性羽绒服品牌商，覆盖滑雪极地、运动户外与城市轻户外系列",
    "02362": "[有色金属] 金川集团旗下海外矿业旗舰，主营刚果（金）与赞比亚大型铜矿、钴矿的开采、冶炼与贸易",
    "01475": "[食物饮品] 全球知名即食面龙头香港及内地业务平台，拥有合味道、出前一丁等高端方便食品品牌",
    "00853": "[医疗器械] 中国领先的高端介入医疗器械集团，覆盖心血管介入、骨科、心律管理及大动脉外周血管器械",
}

CONNECT_CANDIDATE_WATCH = [
    "06800", "02681", "06880", "00625", "06887", "00517", "06616", "02065",
    "07672", "06935", "06678", "03752", "00977", "09875", "06155", "07687",
    "02362", "00622", "01396", "02076",
]

PRIME_BROKER_KEYWORDS = (
    "JPMORGAN", "MORGAN STANLEY", "CITIGROUP", "GOLDMAN SACHS", "UBS ", "UBS AG",
    "BNP PARIBAS", "MERRILL LYNCH", "BARCLAYS", "DEUTSCHE BANK", "HSBC HOLDINGS",
    "SOCIETE GENERALE", "NOMURA", "CLSA", "MACQUARIE",
)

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


def make_ssl_ctx():
    ctx = ssl.create_default_context()
    if sys.platform == "darwin" and os.path.exists("/etc/ssl/cert.pem"):
        try:
            ctx = ssl.create_default_context(cafile="/etc/ssl/cert.pem")
        except Exception:
            pass
    return ctx


SSL_CTX = make_ssl_ctx()


def http_get_bytes(url: str, timeout: int = 20, opener=None) -> bytes:
    hdrs = dict(HEADERS)
    hdrs["Accept-Encoding"] = "gzip"
    req = urllib.request.Request(url, headers=hdrs)
    resp = opener.open(req, timeout=timeout) if opener else urllib.request.urlopen(req, timeout=timeout, context=SSL_CTX)
    with resp:
        raw = resp.read()
        if "gzip" in (resp.headers.get("Content-Encoding") or "").lower():
            raw = gzip.decompress(raw)
        return raw


def http_get(url: str, timeout: int = 14, encoding: str = "utf-8", opener=None) -> str:
    return http_get_bytes(url, timeout=timeout, opener=opener).decode(encoding, "replace")


def clean_html_text(s: str, max_len: int = 150) -> str:
    if not s:
        return ""
    txt = re.sub(r"<[^>]+>", " ", s)
    txt = html.unescape(txt)
    txt = re.sub(r"雪球|xueqiu", "", txt, flags=re.I)
    txt = re.sub(r"\s+", " ", txt).strip()
    return (txt[:max_len].rstrip() + "…") if (max_len and len(txt) > max_len) else txt


def wb_view_link(view: str) -> str:
    return f"{WB_BASE_URL}/?sharecode={WB_SHARECODE}&v={view}"


def wb_file_link(rel_path: str) -> str:
    encoded = "/".join(urllib.parse.quote(seg) for seg in rel_path.lstrip("/").split("/"))
    return f"{WB_BASE_URL}/{encoded}?sharecode={WB_SHARECODE}"


def slink(code: str, label: str) -> str:
    return (
        f'<a href="{PUBLIC_URL}#stock={code}" '
        f'style="color:#1d4ed8;text-decoration:none;border-bottom:1px dashed #93c5fd;font-weight:700;">'
        f"{html.escape(label)}</a>"
    )


def fmt_hkd_amt(v_hkd: float) -> str:
    if v_hkd is None:
        return "—"
    if abs(v_hkd) >= 1e8:
        return f"{v_hkd / 1e8:.2f}亿港元"
    return f"{v_hkd / 1e4:.1f}万港元"


def summarize_hk_biz(code: str, gsjs: str, sshy: str) -> str:
    if code in HK_BIZ_FALLBACK:
        return HK_BIZ_FALLBACK[code]
    s = re.sub(r"\s+", " ", (gsjs or "")).strip()
    s = re.sub(r"[，,]?连同其(?:综合)?附属公司统称(?:为)?[（(][^）)]*[）)]", "", s)
    s = re.sub(r"[（(][^）)]*股份代号[^）)]*[）)]", "", s)
    s = re.sub(r"[（(]统称[「“'‘]?本集团[」”'’]?[）)]", "", s)
    sents = [
        x.strip()
        for x in re.split(r"[。！？\n]", s)
        if len(x.strip()) >= 10 and not re.search(r"投资控股(?:有限)?公司$", x.strip())
    ]
    chosen = ""
    strong_keys = ("主营业务", "主要从事", "主要经营", "专注于", "解决方案", "提供商", "供应商", "制造商", "开发商", "服务商", "研发、生产", "经营产业", "经营铁路", "商业银行", "外延")
    for st in sents:
        if any(k in st for k in strong_keys):
            chosen = st
            break
    if not chosen and sents:
        chosen = sents[0]
    if len(chosen) > 82:
        chosen = chosen[:80].rstrip("，,、 ") + "…"
    tag = f"[{sshy}] " if sshy else ""
    return (tag + chosen) if chosen else (f"[{sshy}] 港交所主板上市公司" if sshy else "港交所上市公司")


def fetch_hk_quotes_batch(codes: list) -> dict:
    """Batch-fetch live HK market cap (港股市值 & 总市值 in 亿港元) + PE/PB/股息 via Tencent Finance."""
    out = {}
    for i in range(0, len(codes), 40):
        batch = codes[i:i + 40]
        if not batch:
            continue
        q = ",".join(f"r_hk{c}" for c in batch)
        try:
            raw = http_get(f"https://qt.gtimg.cn/q={q}", timeout=12, encoding="gbk")
            for line in raw.strip().splitlines():
                ps = line.split("~")
                if len(ps) > 58:
                    c = ps[2].strip()
                    def pf(idx):
                        try:
                            return float(ps[idx] or 0)
                        except Exception:
                            return 0.0
                    out[c] = {
                        "name_qt": ps[1].strip(),
                        "price": pf(3),
                        "chg1d": pf(32),
                        "pe": pf(39),
                        "hk_mc": pf(44),
                        "tot_mc": pf(45),
                        "div_y": pf(47),
                        "pb": pf(58),
                    }
        except Exception:
            continue
    return out


def fetch_recent_hk_ipos(today_d: datetime.date, max_age_days: int = 60) -> list:
    """Scrape AAStocks recently listed HK IPOs within max_age_days (excluding structured @EC notes)."""
    out = []
    try:
        aa = http_get("http://www.aastocks.com/sc/stocks/market/ipo/listedipo.aspx", timeout=15)
        for tr in re.findall(r"<tr[^>]*>.*?</tr>", aa, re.S | re.I):
            m_code = re.search(r"(0\d{4})\.HK", tr)
            if not m_code:
                continue
            tds = [
                re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", td))).strip()
                for td in re.findall(r"<td[^>]*>(.*?)</td>", tr, re.S | re.I)
            ]
            if len(tds) < 11 or "(@EC)" in tds[1]:
                continue
            code = m_code.group(1)
            dt_s = tds[2].replace("/", "-").strip()[:10]
            try:
                age_d = (today_d - datetime.date.fromisoformat(dt_s)).days
            except Exception:
                continue
            if age_d < 0 or age_d > max_age_days:
                continue
            raw_nm = re.sub(r"0\d{4}\.HK.*$", "", tds[1]).strip()
            try:
                offer_px = float(tds[6].replace(",", ""))
            except Exception:
                offer_px = None
            out.append({
                "code": code,
                "name": raw_nm,
                "list_date": dt_s,
                "age_days": age_d,
                "offer_px": offer_px,
                "oversub": tds[7] if tds[7] != "N/A" else "",
                "first_day_chg": tds[11] if (len(tds) > 11 and tds[11] != "N/A") else "",
            })
    except Exception as e:
        print(f"WARN: fetch_recent_hk_ipos failed: {e}")
    return out


def ensure_hk_biz_profiles(codes: list) -> dict:
    """Load cached 1-sentence HK company business descriptions and fetch any missing ones from Eastmoney HK F10."""
    cache = {}
    if HK_PROF_CACHE_PATH.exists():
        try:
            cache = json.loads(HK_PROF_CACHE_PATH.read_text(encoding="utf-8"))
        except Exception:
            cache = {}

    for c, desc in HK_BIZ_FALLBACK.items():
        cache[c] = desc

    missing = [c for c in codes if not cache.get(c)]
    if missing:
        def fetch_one(c):
            for _ in range(2):
                try:
                    u = f"https://emweb.securities.eastmoney.com/PC_HKF10/CompanyProfile/PageAjax?code={c}"
                    j = json.loads(http_get(u, timeout=10))
                    g = j.get("gszl") or {}
                    sshy = (g.get("sshy") or "").strip()
                    gsjs = (g.get("gsjs") or "").strip()
                    if gsjs or sshy:
                        return c, summarize_hk_biz(c, gsjs, sshy)
                except Exception:
                    continue
            return c, HK_BIZ_FALLBACK.get(c, "")

        with ThreadPoolExecutor(max_workers=5) as ex:
            for c, desc in ex.map(fetch_one, missing):
                if desc:
                    cache[c] = desc

        try:
            HK_PROF_CACHE_PATH.write_text(json.dumps(cache, ensure_ascii=False, indent=2), encoding="utf-8")
        except Exception:
            pass
    return cache


def parse_daily_review_html(raw_html: str) -> dict:
    """Extract clean TL;DR / 结论先行 summary, badges, and core events from standalone daily-review HTML."""
    clean = re.sub(r"<(style|script)[^>]*>.*?</\1>", "", raw_html or "", flags=re.S | re.I)

    def strip_tags(s: str) -> str:
        t = re.sub(r"<[^>]+>", "", s or "")
        t = html.unescape(t)
        t = re.sub(r"雪球|xueqiu", "", t, flags=re.I)
        return re.sub(r"\s+", " ", t).strip()

    badges = []
    hm = re.search(r"<header[^>]*>(.*?)</header>", clean, re.S | re.I)
    if hm:
        for bm in re.findall(r'<span[^>]*class="[^"]*badge[^"]*"[^>]*>(.*?)</span>', hm.group(1), re.S | re.I):
            bt = strip_tags(bm)
            if bt:
                badges.append(bt)

    lead = ""
    bullets = []
    tm = re.search(r'<(?:section|div)[^>]*class="[^"]*tldr[^"]*"[^>]*>(.*?)</(?:section|div)>', clean, re.S | re.I)
    if tm:
        tb = tm.group(1)
        pm = re.search(r"<p[^>]*>(.*?)</p>", tb, re.S | re.I)
        if pm:
            lead = strip_tags(pm.group(1))
        for lm in re.findall(r"<li[^>]*>(.*?)</li>", tb, re.S | re.I):
            lt = strip_tags(lm)
            if lt:
                bullets.append(lt)
        if not bullets and "①" in lead:
            parts = re.split(r"(?=[①②③④⑤⑥])", lead)
            lead = parts[0].strip()
            bullets = [p.strip() for p in parts[1:] if p.strip()]
        # Keep lead concise if it packed multiple paragraphs
        if len(lead) > 260 and "指数层面：" in lead:
            lead = lead.split("指数层面：", 1)[0].strip()

    events = []
    ev_sec = re.search(r"核心事件影响.*?(?=<h2|</main|</body|$)", clean, re.S | re.I)
    if ev_sec:
        for ehm in re.findall(r"<h3[^>]*>(.*?)</h3>", ev_sec.group(0), re.S | re.I):
            et = strip_tags(ehm)
            if et:
                events.append(et)

    return {
        "badges": badges[:4],
        "lead": lead[:320] + ("…" if len(lead) > 320 else ""),
        "bullets": [b[:210] + ("…" if len(b) > 210 else "") for b in bullets[:4]],
        "events": [e[:160] + ("…" if len(e) > 160 else "") for e in events[:4]],
    }


def norm_corp_name(s: str) -> str:
    s = (s or "").upper().strip()
    s = re.sub(r"[-－\s]*(?:W|SW|S|B|Ｂ|H股|A股).*$", "", s)
    s = re.sub(r"(?:股份有限公司|控股有限公司|集团有限公司|有限公司|股份|集团|控股)$", "", s)
    return s.strip()


def fetch_workbuddy_bundle(all_stocks: list, now_cst: datetime.datetime) -> dict:
    """
    Zero-Token pure-Python HTTP crawler for WorkBuddy dashboard (?sharecode=...).
    Fetches:
      - Full-HK-market 5-day high-%-of-turnover buybacks & insider increases (>=500k HKD/day & mktcap >=700M HKD)
      - 350+ Watchlist-specific hits in HK_EARN (港股业绩跟踪: 盈喜/盈警/业绩 + 重点点评) & Watchlist 5D buyback/insider radar
      - Latest CN/US daily review summaries + weekly report link.
    """
    wl_by_code = {str(r.get("code") or "").strip(): r for r in all_stocks if r.get("code")}
    wl_by_name = {
        norm_corp_name(r.get("name") or ""): r
        for r in all_stocks
        if len(norm_corp_name(r.get("name") or "")) >= 2
    }

    def match_wl(hk_code: str, raw_name: str):
        return wl_by_code.get(hk_code) or wl_by_name.get(norm_corp_name(raw_name))

    res = {
        "ok": False,
        "window_5d": "",
        "buybacks_core": [],
        "buybacks_pulse": [],
        "increases": [],
        "wl_earnings_7d": [],
        "wl_corp_extra": [],
        "hkc_recent_in": [],
        "hkc_recent_out": [],
        "hkc_next_in": [],
        "hkc_next_out_value": [],
        "hkc_next_out_risk": [],
        "recent_ipos": [],
        "weekly_note": None,
        "links": {
            "corpact": wb_view_link("corpact"),
            "hkearn": wb_view_link("hkearn"),
            "hkconnect": wb_view_link("hkconnect"),
            "weeklyreview": wb_view_link("weeklyreview"),
            "weeklynotes": wb_view_link("weeklynotes"),
        },
    }
    cj = http.cookiejar.CookieJar()
    opener = urllib.request.build_opener(
        urllib.request.HTTPCookieProcessor(cj),
        urllib.request.HTTPSHandler(context=SSL_CTX),
    )

    corp_act = None
    hk_earn = None
    hkc_stocks = None
    weekly_notes_idx = None

    # 1. Fetch main static bundle once (sets __wb_rsc cookie and provides merged CORP_ACT, HK_EARN, HKC_STOCKS, WEEKLY_NOTES)
    local_override = os.environ.get("WB_LOCAL_HTML", "").strip()
    try:
        if local_override and os.path.exists(local_override):
            dash_html = pathlib.Path(local_override).read_text(encoding="utf-8", errors="replace")
        else:
            dash_html = http_get(f"{WB_BASE_URL}/?sharecode={WB_SHARECODE}", timeout=45, opener=opener)

        def inflate_blob(key: str):
            m = re.search(r'"' + re.escape(key) + r'":"([A-Za-z0-9+/=]+)"', dash_html)
            if not m:
                return None
            return json.loads(zlib.decompress(base64.b64decode(m.group(1))).decode("utf-8"))

        corp_act = inflate_blob("CORP_ACT")
        hk_earn = inflate_blob("HK_EARN")
        hkc_stocks = inflate_blob("HKC_STOCKS")
        weekly_notes_idx = inflate_blob("WEEKLY_NOTES")
    except Exception as e:
        print(f"WARN: main bundle fetch failed ({e}), trying standalone JSON endpoints...")

    # Fallback / refresh lightweight JSON indexes
    if not corp_act:
        try:
            corp_act = json.loads(http_get(f"{WB_BASE_URL}/hk-corp-action.json?sharecode={WB_SHARECODE}", timeout=20, opener=opener))
        except Exception:
            corp_act = None

    if not hk_earn:
        try:
            hk_earn = json.loads(http_get(f"{WB_BASE_URL}/hk-earnings.json?sharecode={WB_SHARECODE}", timeout=20, opener=opener))
        except Exception:
            hk_earn = None

    if not weekly_notes_idx:
        try:
            weekly_notes_idx = json.loads(http_get(f"{WB_BASE_URL}/weekly-notes.json?sharecode={WB_SHARECODE}", timeout=15, opener=opener))
        except Exception:
            weekly_notes_idx = None

    # 2. Process 5-day HK Buyback & Insider Increase data
    if corp_act and corp_act.get("records"):
        recs = corp_act["records"]
        # Use latest 5 HK execution trading days for buybacks, and latest 5 weekday disclosure days for DI filings
        hk_exec_days = sorted(
            {(r.get("execDate") or "")[:10] for r in recs if r.get("kind") == "buyback" and r.get("mkt") == "HK" and r.get("execDate")},
            reverse=True,
        )[:5]
        disc_days = sorted(
            {(r.get("discAt") or "")[:10] for r in recs if r.get("discAt")},
            reverse=True,
        )[:6]  # allow 6 calendar disclosure dates in case Saturday had a late DI filing
        if hk_exec_days:
            res["window_5d"] = f"{hk_exec_days[-1]} ~ {hk_exec_days[0]}（近 5 个港股交易日）"
        min_exec_cutoff = hk_exec_days[-1] if hk_exec_days else ""

        filtered = []
        for r in recs:
            if r.get("tblWarn") or r.get("amtWarn") or r.get("amtShared") == 2:
                continue
            # Exclude custodian/prime-broker securities lending reasonCode 1104
            if str(r.get("reasonCode") or "") == "1104":
                continue
            code = str(r.get("code") or "").strip()
            if not re.fullmatch(r"\d{5}", code):
                continue
            kind = r.get("kind")
            ex_d = (r.get("execDate") or "")[:10]
            ds_d = (r.get("discAt") or "")[:10]
            if kind == "buyback":
                if ex_d not in hk_exec_days:
                    continue
            else:
                if ds_d not in disc_days[:5] and ex_d not in hk_exec_days:
                    continue
            filtered.append(r)

        cand_codes = sorted({r["code"] for r in filtered if (r.get("amountHkd") or 0) >= 400_000})
        qt_map = fetch_hk_quotes_batch(cand_codes)

        by_ck = defaultdict(list)
        for r in filtered:
            by_ck[(r["code"], r["kind"])].append(r)

        buybacks_all = []
        increases_all = []
        for (code, kind), arr in by_ck.items():
            q = qt_map.get(code) or {}
            hk_mc = q.get("hk_mc") or 0.0
            tot_mc = q.get("tot_mc") or 0.0
            # Strict Market Cap Filter: >= 7.0 亿港币 (700M HKD)
            if hk_mc < 7.0 or tot_mc < 7.0:
                continue

            # Exclude pure prime-broker investment bank filings on increase side
            holders = sorted({
                h.strip()
                for r in arr
                for h in (r.get("holders") or ([r["holder"]] if r.get("holder") else []))
                if h and h.strip()
            })
            if kind != "buyback" and holders:
                non_pb = [h for h in holders if not any(pk in h.upper() for pk in PRIME_BROKER_KEYWORDS)]
                if not non_pb:
                    continue
                holders = non_pb

            day_amt = defaultdict(float)
            day_turn = {}
            is_a_share_leg = any("- A股" in (r.get("name") or "") or r.get("mkt") == "OV" for r in arr)
            pct_after = None
            pdfs = []
            for r in arr:
                amt = r.get("amountHkd")
                if amt is None or amt <= 0:
                    continue
                d = (r.get("execDate") or (r.get("discAt") or "")[:10])
                day_amt[d] += float(amt)
                if r.get("mkt") == "HK" and r.get("turnover") and "- A股" not in (r.get("name") or ""):
                    day_turn[d] = float(r["turnover"])
                if r.get("pctAfter") is not None:
                    pct_after = max(pct_after or 0.0, float(r["pctAfter"]))
                if r.get("pdf"):
                    p = r["pdf"]
                    if p.startswith("/"):
                        p = "https://www1.hkexnews.hk" + p
                    pdfs.append(p)

            # Strict Single-Day Amount Filter: ignore any day < 500,000 HKD (50万港币)
            valid_days = {d: a for d, a in day_amt.items() if a >= 500_000}
            if not valid_days:
                continue

            hk_days = [d for d in valid_days if d in day_turn and day_turn[d] > 0]
            tot_5d = sum(valid_days.values())
            hk_5d = sum(valid_days[d] for d in hk_days)
            turn_5d = sum(day_turn[d] for d in hk_days)
            w_pct = (hk_5d / turn_5d * 100.0) if turn_5d > 0 else None
            max_pct = max((valid_days[d] / day_turn[d] * 100.0 for d in hk_days), default=None)
            avg_turn = (turn_5d / len(hk_days)) if hk_days else 0.0
            latest_d = max(valid_days.keys())
            latest_amt = valid_days[latest_d]
            latest_pct = (latest_amt / day_turn[latest_d] * 100.0) if (latest_d in day_turn and day_turn[latest_d] > 0) else None
            mcap_pct = (hk_5d / (hk_mc * 1e8) * 100.0) if (hk_mc > 0 and hk_5d > 0) else 0.0

            clean_name = q.get("name_qt") or re.sub(r"\s*-\s*[HWAＢB]股.*$", "", arr[0].get("name") or code).strip()
            wl_hit = match_wl(code, clean_name)
            item = {
                "code": code,
                "wl_code": wl_hit["code"] if wl_hit else code,
                "name": clean_name,
                "in_watchlist": bool(wl_hit),
                "hk_mc": round(hk_mc, 1),
                "tot_mc": round(tot_mc, 1),
                "days": len(valid_days),
                "tot_5d": tot_5d,
                "w_pct": round(w_pct, 2) if w_pct is not None else None,
                "max_pct": round(max_pct, 2) if max_pct is not None else None,
                "latest_d": latest_d,
                "latest_amt": latest_amt,
                "latest_pct": round(latest_pct, 2) if latest_pct is not None else None,
                "avg_turn": avg_turn,
                "mcap_pct": round(mcap_pct, 2),
                "holders": holders,
                "pct_after": pct_after,
                "is_a_share_leg": is_a_share_leg,
                "pdf": pdfs[0] if pdfs else wb_view_link("corpact"),
            }
            if kind == "buyback":
                if w_pct is not None and w_pct >= 12.0:
                    buybacks_all.append(item)
                elif wl_hit and tot_5d >= 1_000_000:
                    res["wl_corp_extra"].append({**item, "kind": "buyback"})
            else:
                increases_all.append(item)

        # Also capture Watchlist-specific founder/chairman/A+H buybacks or increases not already in main tables
        shown_top_codes = set()
        core_bb = sorted(
            [x for x in buybacks_all if x["days"] >= 2 or x["tot_5d"] >= 2_000_000],
            key=lambda x: (1 if x["in_watchlist"] and x["w_pct"] >= 20 else 0, x["w_pct"]),
            reverse=True,
        )[:12]
        core_codes = {x["code"] for x in core_bb}
        pulse_bb = sorted(
            [x for x in buybacks_all if x["code"] not in core_codes and x["w_pct"] >= 30.0],
            key=lambda x: x["w_pct"],
            reverse=True,
        )[:6]

        inc_top = sorted(
            increases_all,
            key=lambda x: (
                0 if x["is_a_share_leg"] else 1,
                1 if x["in_watchlist"] else 0,
                min(x["w_pct"] or 0, 250.0),
                x["tot_5d"],
            ),
            reverse=True,
        )[:8]
        shown_top_codes = {x["code"] for x in (core_bb + inc_top)}

        # Add any other watchlist hits from increases_all (e.g. A+H 兆易创新 11.74亿港元增持) or founder DI filings
        for x in increases_all:
            if x["in_watchlist"] and x["code"] not in shown_top_codes:
                res["wl_corp_extra"].append({**x, "kind": "increase"})
        for (code, kind), arr in by_ck.items():
            if code in shown_top_codes or any(e["code"] == code and e["kind"] == kind for e in res["wl_corp_extra"]):
                continue
            raw_nm = re.sub(r"\s*-\s*[HWAＢB]股.*$", "", arr[0].get("name") or code).strip()
            wl_hit = match_wl(code, raw_nm)
            if not wl_hit:
                continue
            raw_holders = [
                h.strip()
                for r in arr
                for h in (r.get("holders") or ([r["holder"]] if r.get("holder") else []))
                if h and h.strip()
            ]
            holders = sorted({h for h in raw_holders if not any(pk in h.upper() for pk in PRIME_BROKER_KEYWORDS)})
            if kind != "buyback" and raw_holders and not holders:
                continue
            tot_amt = sum(float(r["amountHkd"]) for r in arr if r.get("amountHkd"))
            if kind == "buyback" and tot_amt >= 1_500_000:
                res["wl_corp_extra"].append({
                    "code": code, "wl_code": wl_hit["code"], "name": wl_hit["name"],
                    "kind": "buyback", "days": len({(r.get("execDate") or "")[:10] for r in arr}),
                    "tot_5d": tot_amt, "w_pct": None, "holders": [],
                })
            elif kind != "buyback" and (tot_amt >= 500_000 or (holders and any(len(h) <= 6 for h in holders))):
                res["wl_corp_extra"].append({
                    "code": code, "wl_code": wl_hit["code"], "name": wl_hit["name"],
                    "kind": "increase", "days": len({(r.get("execDate") or (r.get("discAt") or "")[:10]) for r in arr}),
                    "tot_5d": tot_amt, "w_pct": None, "holders": holders,
                })

        res["wl_corp_extra"].sort(key=lambda x: x.get("tot_5d") or 0, reverse=True)
        res["wl_corp_extra"] = res["wl_corp_extra"][:8]

        need_prof_codes = sorted({x["code"] for x in (core_bb + inc_top + res["wl_corp_extra"])})
        prof_map = ensure_hk_biz_profiles(need_prof_codes)
        for x in core_bb + inc_top + res["wl_corp_extra"]:
            x["biz"] = prof_map.get(x["code"]) or "港交所主板上市公司"

        res["buybacks_core"] = core_bb
        res["buybacks_pulse"] = pulse_bb
        res["increases"] = inc_top
        res["ok"] = True

    # 2B. Process HK_EARN (港股业绩跟踪: 严格只看最近 7 天内命中 350+ 自选股的公告)
    if hk_earn and hk_earn.get("items"):
        today_d = now_cst.date()
        skip_notice_kw = ("致非登记持有人", "致登记股东", "通知信函及回条", "暂停办理股份过户登记", "董事会会议召开日期", "选择公司通讯")
        seen_earn = set()
        earn_hits_7d = []
        earn_codes_to_prof = set()

        for it in hk_earn["items"]:
            dt_s = str(it.get("date") or "").strip()[:10]
            if not dt_s:
                continue
            try:
                age_d = (today_d - datetime.date.fromisoformat(dt_s)).days
            except Exception:
                continue
            if age_d < 0 or age_d > 7:
                continue
            code = str(it.get("code") or "").strip()
            raw_nm = str(it.get("name") or "").strip()
            wl_hit = match_wl(code, raw_nm if raw_nm != code else "")
            if not wl_hit:
                continue
            summ = clean_html_text(it.get("summary") or it.get("title") or "", 110)
            if not summ or any(k in summ for k in skip_notice_kw) or "关于本公司附属公司" in summ:
                continue
            tp = str(it.get("type") or "业绩").strip()
            dedup_k = (wl_hit["code"], dt_s, tp)
            if dedup_k in seen_earn:
                continue
            seen_earn.add(dedup_k)

            notice_url = str(it.get("url") or "").strip()
            if not notice_url or "xueqiu" in notice_url.lower():
                notice_url = wb_view_link("hkearn")

            nh = it.get("newsHeadline") or {}
            nh_title = clean_html_text(nh.get("title") or "", 110)
            nh_url = str(nh.get("url") or "").strip()
            if "xueqiu" in nh_url.lower():
                nh_url = ""
            short_nm = norm_corp_name(wl_hit["name"])[:2]
            is_good_nh = (
                bool(nh_title)
                and nh_title not in summ
                and not any(k in nh_title for k in ("翌日披露报表", "章程", "通知信函", "股份过户"))
                and ((short_nm and short_nm in nh_title.upper()) or code in nh_title or code.lstrip("0") in nh_title)
            )
            highlight = nh_title if is_good_nh else clean_html_text(it.get("brief") or "", 110)
            if highlight and highlight.endswith(summ):
                highlight = ""

            rec_e = {
                "date": dt_s,
                "age_days": age_d,
                "hk_code": code,
                "wl_code": wl_hit["code"],
                "name": wl_hit["name"],
                "market": wl_hit.get("market", "港股"),
                "industry": wl_hit.get("industry", ""),
                "type": tp,
                "summary": summ,
                "url": notice_url,
                "highlight": highlight,
                "highlight_url": nh_url if (is_good_nh and nh_url) else notice_url,
            }
            if re.fullmatch(r"\d{5}", code):
                earn_codes_to_prof.add(code)
            earn_hits_7d.append(rec_e)

        e_profs = ensure_hk_biz_profiles(sorted(earn_codes_to_prof)) if earn_codes_to_prof else {}
        for rec_e in earn_hits_7d:
            rec_e["biz"] = e_profs.get(rec_e["hk_code"]) or (f"[{rec_e['industry']}] 核心跟踪标的" if rec_e["industry"] else "自选核心跟踪标的")

        res["wl_earnings_7d"] = earn_hits_7d[:10]
        res["ok"] = True

    # 2C. Recent HK IPOs (近60天新上市 & 总市值 >= 10亿港币) + Stock Connect (港股通入通/出通全景监控)
    today_d = now_cst.date()
    raw_ipos = fetch_recent_hk_ipos(today_d, max_age_days=60)
    hkc_rows = (hkc_stocks or {}).get("rows") or []
    hkc_map = {str(r.get("c") or "").strip(): r for r in hkc_rows if r.get("c")}
    hkc_codes = set(hkc_map.keys())

    # Compute 30-day buyback totals across HK stocks for Connect defense/value context
    bb_30d = defaultdict(float)
    if corp_act and corp_act.get("records"):
        disc30 = sorted({(r.get("discAt") or "")[:10] for r in corp_act["records"] if r.get("discAt")}, reverse=True)[:22]
        for r in corp_act["records"]:
            if r.get("kind") == "buyback" and (r.get("discAt") or "")[:10] in disc30 and r.get("amountHkd"):
                bb_30d[str(r.get("code") or "").strip()] += float(r["amountHkd"])

    recent_adjs = [
        a for a in ((hkc_stocks or {}).get("meta") or {}).get("recentAdjust", [])
        if re.fullmatch(r"0\d{4}", str(a.get("c") or ""))
        and not str(a["c"]).startswith(("028", "030", "031", "034", "029"))
        and "旧" not in str(a.get("n") or "")
    ]
    low_hkc_codes = [
        r["c"] for r in hkc_rows
        if r.get("t") == "股票"
        and 0 < (r.get("mc") or 999) < 60.0
        and abs((r.get("mc") or 0) - (r.get("fc") or 0)) <= max(1.0, (r.get("mc") or 1) * 0.1)
    ]
    high_bb_non_hkc = [
        c for c, amt in bb_30d.items()
        if amt >= 15_000_000 and c not in hkc_codes and re.fullmatch(r"0\d{4}", c) and not c.startswith("08")
    ]

    extra_q_codes = sorted(set(
        [x["code"] for x in raw_ipos]
        + [a["c"] for a in recent_adjs]
        + CONNECT_CANDIDATE_WATCH
        + high_bb_non_hkc
        + low_hkc_codes
    ))
    qt_extra = fetch_hk_quotes_batch(extra_q_codes) if extra_q_codes else {}

    # Build Recent IPOs >= 10亿港币
    valid_ipos = []
    for ipo in raw_ipos:
        c = ipo["code"]
        q = qt_extra.get(c) or {}
        tot_mc = q.get("tot_mc") or q.get("hk_mc") or 0.0
        hk_mc = q.get("hk_mc") or tot_mc
        if tot_mc < 10.0:  # 严格忽略市值低于 10 亿港币的小新股
            continue
        px = q.get("price") or 0.0
        opx = ipo.get("offer_px")
        cum_chg = ((px / opx - 1.0) * 100.0) if (opx and opx > 0 and px > 0) else None
        wl_hit = match_wl(c, q.get("name_qt") or ipo["name"])
        valid_ipos.append({
            "code": c,
            "wl_code": wl_hit["code"] if wl_hit else c,
            "in_watchlist": bool(wl_hit),
            "name": q.get("name_qt") or ipo["name"],
            "list_date": ipo["list_date"],
            "offer_px": opx,
            "price": px,
            "cum_chg": round(cum_chg, 1) if cum_chg is not None else None,
            "first_day_chg": ipo["first_day_chg"],
            "oversub": ipo["oversub"],
            "hk_mc": round(hk_mc, 1),
            "tot_mc": round(tot_mc, 1),
            "pe": round(q.get("pe") or 0, 1),
            "pb": round(q.get("pb") or 0, 2),
            "in_hkc": c in hkc_codes,
        })

    # Build Stock Connect: (1) Already In / Out recent batches
    seen_adj = set()
    adj_in, adj_out = [], []
    for a in recent_adjs:
        c, tp, dt_a = a["c"], a.get("type", ""), a.get("d", "")
        if (c, tp) in seen_adj:
            continue
        seen_adj.add((c, tp))
        q = qt_extra.get(c) or {}
        hr = hkc_map.get(c) or {}
        wl_hit = match_wl(c, q.get("name_qt") or a.get("n", ""))
        rec_a = {
            "date": dt_a,
            "type": tp,
            "code": c,
            "wl_code": wl_hit["code"] if wl_hit else c,
            "in_watchlist": bool(wl_hit),
            "name": q.get("name_qt") or a.get("n", c),
            "hk_mc": round(q.get("hk_mc") or hr.get("fc") or 0, 1),
            "tot_mc": round(q.get("tot_mc") or hr.get("mc") or 0, 1),
            "pe": round(q.get("pe") or 0, 1),
            "pb": round(q.get("pb") or 0, 2),
            "sb_ratio": hr.get("ratio"),
        }
        if tp == "调进":
            adj_in.append(rec_a)
        elif tp == "调出":
            adj_out.append(rec_a)

    # (2) Potential Next Inclusion Pool (2027年2-3月入通候选 & 卡市值冲通标的)
    cand_pool_codes = sorted(set(CONNECT_CANDIDATE_WATCH + high_bb_non_hkc + [x["code"] for x in valid_ipos if x["hk_mc"] >= 85.0]))
    next_in = []
    for c in cand_pool_codes:
        if c in hkc_codes:
            continue
        q = qt_extra.get(c) or {}
        nm = q.get("name_qt") or ""
        hk_mc = q.get("hk_mc") or 0.0
        tot_mc = q.get("tot_mc") or 0.0
        if not nm or hk_mc < 72.0:
            continue
        # Exclude secondary listings (-S/-SW), stapled trusts (-SS), DRS, temporary codes
        if any(suf in nm.upper() for suf in ("-S", "-SW", "-SS", "-DRS", "房产基金", "(旧)")):
            continue
        wl_hit = match_wl(c, nm)
        is_wvr = nm.upper().endswith("-W") or "－Ｗ" in nm
        if c == "06880":
            sched_tag = "⚡ -W独立窗口：2026-07-08上市，预计 2027年2月上旬满6个月+20交易日快速入通"
        elif c == "00625":
            sched_tag = "⚡ -W独立窗口：2026-09-01上市，预计 2027年3月底/4月初满6个月+20交易日入通"
        elif is_wvr:
            sched_tag = "-W同股不同权：需满足上市满6个月+20交易日且日均市值≥200亿、成交≥60亿"
        elif hk_mc >= 94.0:
            sched_tag = f"✅ 港股市值已过 ~94亿入通线（预计 2027-02下旬公布 / 2027-03上旬生效）"
        else:
            sched_tag = f"⚠️ 距 ~94亿入通线差 {94.0 - hk_mc:.1f}亿（冲刺 3月边缘或待 9月检讨）"
        next_in.append({
            "code": c,
            "wl_code": wl_hit["code"] if wl_hit else c,
            "in_watchlist": bool(wl_hit),
            "name": nm,
            "hk_mc": round(hk_mc, 1),
            "tot_mc": round(tot_mc, 1),
            "pe": round(q.get("pe") or 0, 1),
            "pb": round(q.get("pb") or 0, 2),
            "div_y": round(q.get("div_y") or 0, 1),
            "bb_30d": bb_30d.get(c, 0.0),
            "sched_tag": sched_tag,
        })
    next_in.sort(key=lambda x: (1 if x["in_watchlist"] else 0, x["bb_30d"] >= 10_000_000, x["hk_mc"]), reverse=True)

    # (3) Potential Next Exclusion Pool (<59亿港元纯港股：区分「低估/积极回购错杀关注」与「高南向持仓踩踏预警」)
    out_cands = []
    for c in low_hkc_codes:
        q = qt_extra.get(c)
        hr = hkc_map.get(c)
        if not q or not hr:
            continue
        mc, hk_mc = q["tot_mc"], q["hk_mc"]
        if not (0 < hk_mc < 59.0 and abs(mc - hk_mc) <= max(1.0, mc * 0.1)):
            continue
        wl_hit = match_wl(c, q["name_qt"])
        out_cands.append({
            "code": c,
            "wl_code": wl_hit["code"] if wl_hit else c,
            "in_watchlist": bool(wl_hit),
            "name": q["name_qt"],
            "hk_mc": round(hk_mc, 1),
            "pe": round(q["pe"], 1),
            "pb": round(q["pb"], 2),
            "div_y": round(q["div_y"], 1),
            "sb_ratio": round(hr.get("ratio") or 0.0, 1),
            "bb_30d": bb_30d.get(c, 0.0),
        })

    out_value = sorted(
        [x for x in out_cands if x["hk_mc"] >= 20.0 and (x["bb_30d"] >= 3_500_000 or (0 < x["pe"] <= 14 and 0 < x["pb"] <= 1.0))],
        key=lambda x: (1 if x["in_watchlist"] else 0, x["bb_30d"], -x["pb"]),
        reverse=True,
    )[:6]
    val_codes = {x["code"] for x in out_value}
    out_risk = sorted(
        [x for x in out_cands if x["code"] not in val_codes and x["hk_mc"] < 42.0 and x["sb_ratio"] >= 25.0],
        key=lambda x: x["sb_ratio"],
        reverse=True,
    )[:6]

    all_prof_needed = sorted({
        x["code"] for x in (valid_ipos[:18] + adj_in[:6] + adj_out[:5] + next_in[:14] + out_value + out_risk)
    })
    p_map2 = ensure_hk_biz_profiles(all_prof_needed) if all_prof_needed else {}
    for lst in (valid_ipos, adj_in, adj_out, next_in, out_value, out_risk):
        for x in lst:
            x["biz"] = HK_BIZ_FALLBACK.get(x["code"]) or p_map2.get(x["code"]) or "港交所主板上市公司"

    res["recent_ipos"] = valid_ipos[:18]
    res["hkc_recent_in"] = adj_in[:6]
    res["hkc_recent_out"] = adj_out[:5]
    res["hkc_next_in"] = next_in[:14]
    res["hkc_next_out_value"] = out_value
    res["hkc_next_out_risk"] = out_risk

    # 3. Latest Weekly Note metadata + direct link
    if weekly_notes_idx and weekly_notes_idx.get("items"):
        w0 = weekly_notes_idx["items"][0]
        w_file = w0.get("file") or ""
        res["weekly_note"] = {
            "date": w0.get("date", ""),
            "week": w0.get("week", ""),
            "range": w0.get("range", ""),
            "headline": re.sub(r"雪球|xueqiu", "", w0.get("headline") or "", flags=re.I),
            "summary": re.sub(r"雪球|xueqiu", "", w0.get("summary") or "", flags=re.I),
            "url": wb_file_link(w_file) if w_file else wb_view_link("weeklynotes"),
        }

    return res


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
    """Detect real rebalancing: new entries, exits, and share-count changes >= 3% (or weight diff >= 0.5%)."""
    if not prev_h:
        return None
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

    news.sort(reverse=True)
    exits.sort(reverse=True)
    adds.sort(reverse=True)
    cuts.sort(reverse=True)
    return [x[1] for x in news[:3] + exits[:3] + adds[:3] + cuts[:3]]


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


def fmt_pct(v):
    if v is None:
        return "—"
    col = "#059669" if v >= 0 else "#dc2626"
    return f'<span style="color:{col};font-weight:700;">{v:+.2f}%</span>'


def fmt_score(s):
    col = "#166534" if s >= 50 else ("#0369a1" if s >= 15 else "#dc2626")
    return f'<strong style="color:{col};">{"+" if s > 0 else ""}{s}分</strong>'


def render_wb_section(wb: dict) -> str:
    links = wb["links"]
    wn = wb.get("weekly_note")
    wn_url = wn["url"] if wn else links["weeklynotes"]

    nav_bar = (
        '<div style="background-color:#f0fdfa;border:1px solid #99f6e4;border-radius:8px;padding:9px 12px;margin-bottom:12px;font-size:11.8px;color:#134e4a;">'
        '<strong>🔗 外部研究看板一键直达（无需登录，点击直接打开对应视图查明细）：</strong><br>'
        f'<a href="{html.escape(links["corpact"])}" style="display:inline-block;margin:5px 6px 2px 0;padding:3px 9px;background-color:#0f766e;color:#ffffff;text-decoration:none;border-radius:5px;font-weight:700;">🔄 港股增持/回购动态表</a>'
        f'<a href="{html.escape(links["hkearn"])}" style="display:inline-block;margin:5px 6px 2px 0;padding:3px 9px;background-color:#be123c;color:#ffffff;text-decoration:none;border-radius:5px;font-weight:700;">📢 港股业绩/盈喜盈警跟踪</a>'
        f'<a href="{html.escape(links["hkconnect"])}" style="display:inline-block;margin:5px 6px 2px 0;padding:3px 9px;background-color:#0369a1;color:#ffffff;text-decoration:none;border-radius:5px;font-weight:700;">🌉 港股通南向与调入调出</a>'
        f'<a href="{html.escape(links["weeklyreview"])}" style="display:inline-block;margin:5px 6px 2px 0;padding:3px 9px;background-color:#7c3aed;color:#ffffff;text-decoration:none;border-radius:5px;font-weight:700;">📅 每周复盘（全球指数周表）</a>'
        f'<a href="{html.escape(wn_url)}" style="display:inline-block;margin:5px 0 2px 0;padding:3px 9px;background-color:#b45309;color:#ffffff;text-decoration:none;border-radius:5px;font-weight:700;">📝 最新一期深度周报全文</a>'
        '</div>'
    )

    # Part 0: 350+ Watchlist-Exclusive Radar (STRICTLY <= 7 days for HK_EARN + Watchlist 5D buyback/increase)
    e7 = wb.get("wl_earnings_7d") or []
    wl_extra = wb.get("wl_corp_extra") or []
    wl_radar_parts = []

    if e7:
        e_items = []
        for e in e7:
            if e["type"] == "盈喜":
                t_badge = '<span style="background-color:#dcfce7;color:#166534;padding:1px 5px;border-radius:4px;font-size:10.5px;font-weight:700;">🟢 盈喜</span>'
            elif e["type"] == "盈警":
                t_badge = '<span style="background-color:#fee2e2;color:#991b1b;padding:1px 5px;border-radius:4px;font-size:10.5px;font-weight:700;">🔴 盈警</span>'
            else:
                t_badge = '<span style="background-color:#e0f2fe;color:#075985;padding:1px 5px;border-radius:4px;font-size:10.5px;font-weight:700;">📊 业绩</span>'
            hl_html = (
                f' ｜ 💡 <a href="{html.escape(e["highlight_url"])}" style="color:#b45309;font-weight:600;text-decoration:none;">{html.escape(e["highlight"])}</a>'
                if e.get("highlight")
                else ""
            )
            e_items.append(
                f'<div style="margin-bottom:6px;padding-bottom:5px;border-bottom:1px dashed #fde68a;">'
                f'<span style="color:#64748b;font-size:11px;">[{e["date"]}]</span> {t_badge} '
                f'{slink(e["wl_code"], e["name"] + " (" + e["wl_code"] + "/HK:" + e["hk_code"] + ")")}：'
                f'<a href="{html.escape(e["url"])}" style="color:#0f172a;font-weight:600;text-decoration:none;">{html.escape(e["summary"])}</a>'
                f'{hl_html}'
                f'<div style="font-size:10.9px;color:#64748b;margin-top:1px;">主营：{html.escape(e["biz"])}</div></div>'
            )
        wl_radar_parts.append('<div style="font-weight:700;color:#92400e;margin-bottom:6px;">📢 您的 350+ 自选股近 7 日最新命中【港股业绩 / 盈喜 / 盈警】公告：</div>' + "".join(e_items))
    else:
        wl_radar_parts.append('<div style="font-size:11.3px;color:#92400e;">📢 <strong>自选股近 7 日港股业绩公告：</strong>近 7 天内无新发业绩 / 盈喜 / 盈警公告（仅保留 7 日内最新动态）。</div>')

    if wl_extra:
        ex_items = []
        for x in wl_extra:
            act = "回购" if x["kind"] == "buyback" else "增持"
            amt_s = f"近5日{x['days']}日合计 <strong>{fmt_hkd_amt(x['tot_5d'])}</strong>" if x.get("tot_5d") else "近5日披露权益变动申报"
            pct_s = f"（占成交 {x['w_pct']:.1f}%）" if x.get("w_pct") else ""
            h_s = f"［主体：{html.escape('/'.join(x['holders'][:2]))}］" if x.get("holders") else ""
            ex_items.append(
                f'{slink(x["wl_code"], x["name"] + "(" + x["wl_code"] + ")")}'
                f' {act}：{amt_s}{pct_s}{h_s} <span style="color:#64748b;font-size:10.7px;">({html.escape(x["biz"][:42])})</span>'
            )
        wl_radar_parts.append(
            '<div style="margin-top:6px;font-size:11.3px;color:#78350f;">'
            '<strong>⭐ 自选股池其他近 5 日回购/增持补充（含 A+H 联动及大盘蓝筹）：</strong>'
            + " ； ".join(ex_items)
            + '</div>'
        )

    wl_radar_html = (
        '<div style="background-color:#fffbeb;border:1px solid #fcd34d;border-radius:8px;padding:10px 13px;margin-bottom:13px;font-size:11.6px;">'
        + "".join(wl_radar_parts)
        + '</div>'
    ) if wl_radar_parts else ""

    # Part A: 5-day HK high-turnover-ratio buybacks
    core_bb = wb.get("buybacks_core") or []
    pulse_bb = wb.get("buybacks_pulse") or []
    win_txt = html.escape(wb.get("window_5d") or "近 5 个交易日")

    if core_bb:
        bb_rows = []
        for idx, b in enumerate(core_bb, 1):
            wl_badge = ' <span style="background-color:#fef3c7;color:#92400e;padding:1px 5px;border-radius:4px;font-size:10.3px;font-weight:700;">⭐自选股</span>' if b["in_watchlist"] else ""
            title_link = (
                slink(b.get("wl_code") or b["code"], f'{b["name"]} ({b["code"]})')
                if b["in_watchlist"]
                else f'<a href="{html.escape(b["pdf"])}" style="color:#0f766e;font-weight:700;text-decoration:none;border-bottom:1px dashed #5eead4;">{html.escape(b["name"])} ({b["code"]})</a>'
            )
            # Highlight note explaining why this company stands out
            notes = []
            if b["days"] >= 4:
                notes.append(f"🔥 近5日连续{b['days']}日持续护盘")
            elif b["days"] >= 2:
                notes.append(f"近5日出手{b['days']}日")
            if b["mcap_pct"] >= 0.5:
                notes.append(f"5日已扫走港股流通盘 {b['mcap_pct']:.2f}%")
            if b["avg_turn"] >= 20_000_000:
                notes.append(f"日均成交{fmt_hkd_amt(b['avg_turn'])}（高流动性主力真买盘）")
            elif b["avg_turn"] < 3_500_000:
                notes.append(f"⚠️ 日均成交仅{fmt_hkd_amt(b['avg_turn'])}（交投较清淡）")
            else:
                notes.append(f"日均成交{fmt_hkd_amt(b['avg_turn'])}")
            note_str = " · ".join(notes)

            ratio_col = "#b91c1c" if b["w_pct"] >= 50 else ("#0f766e" if b["w_pct"] >= 30 else "#0369a1")
            mc_txt = f"{b['hk_mc']:.1f}亿" + (f" (总{b['tot_mc']:.0f}亿)" if b["tot_mc"] > b["hk_mc"] * 1.15 else "")
            bb_rows.append(
                f'<tr style="background-color:{"#f0fdf4" if (b["days"]>=3 and b["tot_5d"]>=10_000_000) else ("#ffffff" if idx%2==1 else "#f8fafc")};">'
                f'<td style="padding:7px 8px;border-bottom:1px solid #e2e8f0;vertical-align:top;width:30%;">'
                f'{idx}. {title_link}{wl_badge}<br>'
                f'<span style="color:#64748b;font-size:10.8px;">港股市值：{mc_txt}港元 ｜ <a href="{html.escape(b["pdf"])}" style="color:#0f766e;">披露公告</a></span></td>'
                f'<td style="padding:7px 8px;border-bottom:1px solid #e2e8f0;vertical-align:top;width:24%;">'
                f'<strong style="color:{ratio_col};font-size:13px;">{b["w_pct"]:.1f}%</strong> '
                f'<span style="color:#64748b;font-size:10.6px;">(最高{b["max_pct"]:.1f}%)</span><br>'
                f'<span style="font-size:11px;color:#334155;">5日共 <strong>{fmt_hkd_amt(b["tot_5d"])}</strong>（{b["days"]}日）</span></td>'
                f'<td style="padding:7px 8px;border-bottom:1px solid #e2e8f0;vertical-align:top;">'
                f'<div style="font-size:11.3px;color:#0f172a;font-weight:600;">{html.escape(note_str)}</div>'
                f'<div style="font-size:11px;color:#475569;margin-top:2px;">主营：{html.escape(b["biz"])}</div></td></tr>'
            )
        bb_html = (
            f'<div style="font-size:12px;font-weight:700;color:#065f46;margin:6px 0 6px 0;">'
            f'🎯 近 5 日真正值得重点关注的高占比持续回购（{win_txt}｜已剔除单日 &lt;50万港元 &amp; 港股市值 &lt;7亿港元）</div>'
            '<table width="100%" cellpadding="0" cellspacing="0" border="0" style="border-collapse:collapse;font-size:11.8px;margin-bottom:8px;border:1px solid #cbd5e1;">'
            '<thead><tr style="background-color:#ecfdf5;color:#065f46;text-align:left;">'
            '<th style="padding:5px 8px;border-bottom:1px solid #a7f3d0;">公司 / 港股市值</th>'
            '<th style="padding:5px 8px;border-bottom:1px solid #a7f3d0;">5日回购占成交额比 / 总额</th>'
            '<th style="padding:5px 8px;border-bottom:1px solid #a7f3d0;">盘面关注点 &amp; 一句话主营业务</th>'
            f'</tr></thead><tbody>{"".join(bb_rows)}</tbody></table>'
        )
        if pulse_bb:
            p_txt = "；".join(
                f'{html.escape(p["name"])}({p["code"]}，市值{p["hk_mc"]:.1f}亿，单日{fmt_hkd_amt(p["tot_5d"])}占成交 <strong>{p["w_pct"]:.1f}%</strong>，日均成交{fmt_hkd_amt(p["avg_turn"])})'
                for p in pulse_bb
            )
            bb_html += f'<div style="font-size:11.1px;color:#64748b;margin-bottom:12px;">📌 另有近 5 日仅单日脉冲式高占比回购（多属日均成交较低品种，注意流动性）：{p_txt}。</div>'
    else:
        bb_html = '<div style="font-size:12px;color:#64748b;margin-bottom:10px;">今日暂未拉取到满足门槛的近 5 日港股回购记录，请点击上方按钮直查原网页。</div>'

    # Part B: 5-day HK significant shareholder / industrial capital increases
    incs = wb.get("increases") or []
    if incs:
        inc_rows = []
        for idx, x in enumerate(incs, 1):
            wl_badge = ' <span style="background-color:#fef3c7;color:#92400e;padding:1px 5px;border-radius:4px;font-size:10.3px;font-weight:700;">⭐自选股</span>' if x["in_watchlist"] else ""
            title_link = (
                slink(x.get("wl_code") or x["code"], f'{x["name"]} ({x["code"]})')
                if x["in_watchlist"]
                else f'<a href="{html.escape(x["pdf"])}" style="color:#1e40af;font-weight:700;text-decoration:none;border-bottom:1px dashed #93c5fd;">{html.escape(x["name"])} ({x["code"]})</a>'
            )
            if x["is_a_share_leg"]:
                ratio_txt = '<span style="color:#64748b;">A股/场外增持</span>'
            elif x["w_pct"] is None:
                ratio_txt = '<span style="color:#64748b;">未披露均价</span>'
            elif x["w_pct"] > 100.0:
                ratio_txt = f'<strong style="color:#7c3aed;">{x["w_pct"]:.0f}%</strong><br><span style="color:#64748b;font-size:10.3px;">(定增配售/跨1%合并申报)</span>'
            else:
                ratio_txt = f'<strong style="color:#1d4ed8;font-size:12.6px;">{x["w_pct"]:.1f}%</strong>'

            holder_str = " / ".join(x["holders"][:2]) if x["holders"] else "重要股东"
            after_str = f"（增持后持仓 {x['pct_after']:.2f}%）" if x.get("pct_after") is not None else ""
            inc_rows.append(
                f'<tr style="background-color:{"#ffffff" if idx%2==1 else "#f8fafc"};">'
                f'<td style="padding:6px 8px;border-bottom:1px solid #e2e8f0;vertical-align:top;width:28%;">'
                f'{idx}. {title_link}{wl_badge}<br>'
                f'<span style="color:#64748b;font-size:10.8px;">港股市值：{x["hk_mc"]:.1f}亿港元 ｜ <a href="{html.escape(x["pdf"])}" style="color:#1d4ed8;">DI申报</a></span></td>'
                f'<td style="padding:6px 8px;border-bottom:1px solid #e2e8f0;vertical-align:top;width:24%;">'
                f'<strong>{fmt_hkd_amt(x["tot_5d"])}</strong>（{x["days"]}日）<br>{ratio_txt}</td>'
                f'<td style="padding:6px 8px;border-bottom:1px solid #e2e8f0;vertical-align:top;">'
                f'<div style="font-size:11.3px;color:#1e3a8a;font-weight:600;">增持方：{html.escape(holder_str)}{html.escape(after_str)}</div>'
                f'<div style="font-size:11px;color:#475569;margin-top:2px;">主营：{html.escape(x["biz"])}</div></td></tr>'
            )
        inc_html = (
            '<div style="font-size:12px;font-weight:700;color:#1e3a8a;margin:10px 0 6px 0;">'
            '🏛️ 近 5 日重要股东 / 实控人 / 产业资本增持精选（已剔除投行托管借贷变动、单日 &lt;50万及市值 &lt;7亿港元）</div>'
            '<table width="100%" cellpadding="0" cellspacing="0" border="0" style="border-collapse:collapse;font-size:11.8px;margin-bottom:14px;border:1px solid #cbd5e1;">'
            '<thead><tr style="background-color:#eff6ff;color:#1e3a8a;text-align:left;">'
            '<th style="padding:5px 8px;border-bottom:1px solid #bfdbfe;">公司 / 港股市值</th>'
            '<th style="padding:5px 8px;border-bottom:1px solid #bfdbfe;">5日增持额 / 占成交比</th>'
            '<th style="padding:5px 8px;border-bottom:1px solid #bfdbfe;">增持主体 &amp; 一句话主营业务</th>'
            f'</tr></thead><tbody>{"".join(inc_rows)}</tbody></table>'
        )
    else:
        inc_html = ""

    # Part C: 港股通入通 / 出通全周期动态监控雷达
    def fmt_hk_title(item, color="#0369a1"):
        wl_b = ' <span style="background-color:#fef3c7;color:#92400e;padding:1px 4px;border-radius:4px;font-size:10px;font-weight:700;">⭐自选</span>' if item.get("in_watchlist") else ""
        if item.get("in_watchlist"):
            return slink(item.get("wl_code") or item["code"], f'{item["name"]} ({item["code"]})') + wl_b
        hkex_u = f'https://www.hkex.com.hk/Market-Data/Securities-Prices/Equities/Equities-Quote?sym={int(item["code"])}&sc_lang=zh-HK'
        return f'<a href="{hkex_u}" style="color:{color};font-weight:700;text-decoration:none;border-bottom:1px dashed #93c5fd;">{html.escape(item["name"])} ({item["code"]})</a>' + wl_b

    hkc_html = (
        '<div style="background-color:#f0f9ff;border:1px solid #bae6fd;border-radius:8px;padding:10px 13px;margin:14px 0 12px 0;font-size:11.6px;">'
        '<div style="font-size:13px;font-weight:700;color:#0c4a6e;margin-bottom:5px;">'
        '🌉 港股通「入通 &amp; 出通」全周期监控雷达（含时间节点、已调入/调出、下一期预测与出通捡漏）</div>'
        '<div style="background-color:#ffffff;border:1px solid #e0f2fe;border-radius:6px;padding:7px 10px;margin-bottom:8px;font-size:11.2px;color:#0369a1;">'
        '<strong>⏰ 关键入通/出通时间轴：</strong>'
        '① <strong>上一期半年度大调整</strong>：2026-09-07 已生效；<strong>最近季度/快速批次</strong>：2026-10-26 ~ 2026-12-07 已陆续生效 ｜ '
        '② <strong>下一期半年度大检讨</strong>：考察截止日 <strong>2026-12-31</strong> → 恒指公司公布 <strong>2027年2月中下旬</strong> → 港股通正式调入/调出生效 <strong>2027年3月上旬（预计3月8日）</strong>（非A+H入通门槛约 <strong>94–95亿港元</strong>，出通警戒线约 <strong>59亿港元</strong>）｜ '
        '③ <strong>特殊独立窗口</strong>：<code>-W</code> 同股不同权上市满 <strong>6个月+20交易日</strong>且市值≥200亿独立入通；<code>A+H</code> 股稳价期结束满10交易日快速入通且豁免市值出通线。'
        '</div>'
    )

    r_in = wb.get("hkc_recent_in") or []
    r_out = wb.get("hkc_recent_out") or []
    if r_in or r_out:
        in_str = " ； ".join(
            f'{fmt_hk_title(a, "#059669")}［{a["date"]}调进｜市值{a["hk_mc"]:.0f}亿' + (f'｜南向已买{a["sb_ratio"]:.2f}%' if a.get("sb_ratio") else '') + f'｜{html.escape(a["biz"][:26])}］'
            for a in r_in
        ) or "暂无"
        out_str = " ； ".join(
            f'{fmt_hk_title(a, "#dc2626")}［{a["date"]}调出｜现市值{a["hk_mc"]:.0f}亿｜PB {a["pb"]:.2f}x｜{html.escape(a["biz"][:26])}］'
            for a in r_out
        ) or "暂无"
        hkc_html += (
            f'<div style="margin-bottom:7px;line-height:1.6;"><strong>📌 上一期/近期已入通：</strong>{in_str}</div>'
            f'<div style="margin-bottom:9px;line-height:1.6;"><strong>📌 上一期/近期已出通（关注被动砸盘后的错杀企稳）：</strong>{out_str}</div>'
        )

    n_in = wb.get("hkc_next_in") or []
    if n_in:
        nin_rows = []
        for idx, x in enumerate(n_in, 1):
            pe_s = f"PE {x['pe']:.1f}x" if x["pe"] > 0 else "亏损/成长期"
            pb_s = f"PB {x['pb']:.2f}x" if x["pb"] > 0 else ""
            bb_s = f" · 🔥近月回购 {fmt_hkd_amt(x['bb_30d'])}" if x["bb_30d"] >= 5_000_000 else ""
            val_s = " · ".join(s for s in [pe_s, pb_s] if s) + bb_s
            nin_rows.append(
                f'<tr style="background-color:{"#ffffff" if idx%2==1 else "#f8fafc"};">'
                f'<td style="padding:5px 7px;border-bottom:1px solid #e2e8f0;vertical-align:top;width:28%;">{idx}. {fmt_hk_title(x)}<br>'
                f'<span style="color:#64748b;font-size:10.7px;">港股市值：<strong>{x["hk_mc"]:.1f}亿</strong>港元</span></td>'
                f'<td style="padding:5px 7px;border-bottom:1px solid #e2e8f0;vertical-align:top;width:30%;">'
                f'<div style="font-size:10.9px;color:#0369a1;font-weight:600;">{html.escape(x["sched_tag"])}</div>'
                f'<div style="font-size:10.7px;color:#475569;">{html.escape(val_s)}</div></td>'
                f'<td style="padding:5px 7px;border-bottom:1px solid #e2e8f0;vertical-align:top;font-size:10.9px;color:#334155;">'
                f'{html.escape(x["biz"])}</td></tr>'
            )
        hkc_html += (
            '<div style="font-weight:700;color:#075985;margin:6px 0 4px 0;">🚀 下一期（2027年2–3月）潜在入通 / 卡市值冲通重点候选池：</div>'
            '<table width="100%" cellpadding="0" cellspacing="0" border="0" style="border-collapse:collapse;font-size:11.3px;margin-bottom:8px;border:1px solid #bae6fd;">'
            '<thead><tr style="background-color:#e0f2fe;color:#0c4a6e;text-align:left;">'
            '<th style="padding:4px 7px;">候选标的 / 实时港股市值</th>'
            '<th style="padding:4px 7px;">预计入通窗口 / 估值与护盘回购</th>'
            '<th style="padding:4px 7px;">一句话主营业务</th>'
            f'</tr></thead><tbody>{"".join(nin_rows)}</tbody></table>'
        )

    out_val = wb.get("hkc_next_out_value") or []
    out_rsk = wb.get("hkc_next_out_risk") or []
    if out_val:
        ov_str = " ； ".join(
            f'{fmt_hk_title(x, "#0f766e")}（市值{x["hk_mc"]:.1f}亿，'
            + (f'PE {x["pe"]:.1f}x/' if x["pe"] > 0 else '')
            + f'PB {x["pb"]:.2f}x'
            + (f'，近月回购{fmt_hkd_amt(x["bb_30d"])}' if x["bb_30d"] >= 3_000_000 else '')
            + f'，南向持{x["sb_ratio"]:.1f}%｜{html.escape(x["biz"][:28])}）'
            for x in out_val
        )
        hkc_html += f'<div style="margin-bottom:6px;line-height:1.6;color:#134e4a;"><strong>💎 处于 &lt;59亿出通警戒区但低估值/积极回购（值得关注的潜在错杀标的）：</strong>{ov_str}</div>'
    if out_rsk:
        or_str = " ； ".join(
            f'{fmt_hk_title(x, "#b91c1c")}（市值仅{x["hk_mc"]:.1f}亿，<strong>南向重仓 {x["sb_ratio"]:.1f}%</strong>｜{html.escape(x["biz"][:24])}）'
            for x in out_rsk
        )
        hkc_html += f'<div style="line-height:1.6;color:#991b1b;"><strong>⚠️ 下一期高危出通踩踏预警（非A+H纯港股市值深跌 &amp; 南向锁仓 ≥25%，出通后只卖不买）：</strong>{or_str}</div>'
    hkc_html += '</div>'

    # Part D: 近期港股新上市新股监控（总市值 >= 10亿港币）
    ipos = wb.get("recent_ipos") or []
    if ipos:
        ipo_rows = []
        for idx, ip in enumerate(ipos, 1):
            cum_html = fmt_pct(ip["cum_chg"]) if ip["cum_chg"] is not None else "—"
            sub_s = f"超购 {ip['oversub']}倍" if ip.get("oversub") else "介绍/配售上市"
            conn_tag = (
                '<span style="background-color:#dcfce7;color:#166534;padding:1px 4px;border-radius:3px;font-size:10px;font-weight:700;">已入通</span>'
                if ip["in_hkc"]
                else (
                    '<span style="background-color:#dbeafe;color:#1e40af;padding:1px 4px;border-radius:3px;font-size:10px;font-weight:700;">🚀市值≥94亿冲通线</span>'
                    if ip["hk_mc"] >= 94.0
                    else (
                        '<span style="background-color:#fef3c7;color:#92400e;padding:1px 4px;border-radius:3px;font-size:10px;">破发观察</span>'
                        if (ip["cum_chg"] is not None and ip["cum_chg"] < 0)
                        else ""
                    )
                )
            )
            pe_pb = (f"PE {ip['pe']:.1f}x · " if ip["pe"] > 0 else "未盈利/高成长 · ") + (f"PB {ip['pb']:.2f}x" if ip["pb"] > 0 else "")
            mc_s = f"{ip['tot_mc']:.1f}亿" + (f"(港股{ip['hk_mc']:.1f}亿)" if ip["tot_mc"] > ip["hk_mc"] * 1.15 else "")
            opx_s = f"{ip['offer_px']:.2f}" if ip.get("offer_px") else "—"
            ipo_rows.append(
                f'<tr style="background-color:{"#ffffff" if idx%2==1 else "#f8fafc"};">'
                f'<td style="padding:6px 7px;border-bottom:1px solid #e2e8f0;vertical-align:top;width:27%;">'
                f'{idx}. {fmt_hk_title(ip, "#6d28d9")} {conn_tag}<br>'
                f'<span style="color:#64748b;font-size:10.7px;">上市：{ip["list_date"]} ｜ 总市值：<strong>{mc_s}</strong></span></td>'
                f'<td style="padding:6px 7px;border-bottom:1px solid #e2e8f0;vertical-align:top;width:27%;">'
                f'招股 {opx_s} → 现 <strong>{ip["price"]:.2f}</strong>（累 {cum_html}）<br>'
                f'<span style="color:#64748b;font-size:10.7px;">{html.escape(sub_s)} ｜ {html.escape(pe_pb)}</span></td>'
                f'<td style="padding:6px 7px;border-bottom:1px solid #e2e8f0;vertical-align:top;font-size:11px;color:#334155;">'
                f'{html.escape(ip["biz"])}</td></tr>'
            )
        ipo_html = (
            '<div style="font-size:12.5px;font-weight:700;color:#5b21b6;margin:12px 0 6px 0;">'
            '🆕 近期港股新上市新股监控（近 60 日挂牌 &amp; 严格过滤总市值 ≥ 10 亿港元）</div>'
            '<table width="100%" cellpadding="0" cellspacing="0" border="0" style="border-collapse:collapse;font-size:11.5px;margin-bottom:16px;border:1px solid #ddd6fe;">'
            '<thead><tr style="background-color:#f5f3ff;color:#4c1d95;text-align:left;">'
            '<th style="padding:5px 7px;border-bottom:1px solid #ddd6fe;">新股 / 上市日 / 最新市值</th>'
            '<th style="padding:5px 7px;border-bottom:1px solid #ddd6fe;">招股价→现价（累计表现）&amp; 估值</th>'
            '<th style="padding:5px 7px;border-bottom:1px solid #ddd6fe;">一句话主营业务</th>'
            f'</tr></thead><tbody>{"".join(ipo_rows)}</tbody></table>'
        )
    else:
        ipo_html = ""

    return nav_bar + wl_radar_html + bb_html + inc_html + hkc_html + ipo_html


def build_email_html(snap, indices, substacks, etf_data, etf_diffs, youtubes, wb_bundle, now_cst):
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

    def fmt_rank_tag(r):
        rn = r.get("rank_now")
        d1w = r.get("rank_delta_1w") or 0
        if not rn:
            return ""
        if d1w > 0:
            return f' <span style="color:#059669;font-size:10.8px;font-weight:700;">(#{rn} 周↑{d1w})</span>'
        if d1w < 0:
            return f' <span style="color:#dc2626;font-size:10.8px;font-weight:700;">(#{rn} 周↓{abs(d1w)})</span>'
        return f' <span style="color:#64748b;font-size:10.8px;">(#{rn})</span>'

    buy_lines = []
    for i, r in enumerate(snap.get("buy_signals", [])[:10], 1):
        pb_txt = f"PB <strong>{r['pb']:.2f}x</strong>" + (f"(5年{r['pb_pct']:.0f}%分位)" if r.get("pb_pct") is not None else "") if r.get("pb") is not None else ""
        pe_txt = f"PE <strong>{r['pe']:.1f}x</strong>" + (f"(5年{r['pe_pct']:.0f}%分位)" if r.get("pe_pct") is not None else "") if r.get("pe") is not None else ""
        sh_txt = f"股东回报 <strong>{r['shareholder_yield']:+.1f}%</strong>" if r.get("shareholder_yield") is not None else ""
        metrics = " · ".join(x for x in [pb_txt, pe_txt, sh_txt, f"UD {r['ud_vol_ratio']}x"] if x)
        ind = f" — {html.escape(r['industry'])}" if r.get("industry") else ""
        buy_lines.append(
            f'<div style="margin-bottom:5px;">{i}. {slink(r["code"], r["name"] + " (" + r["code"] + ")")} '
            f'<span style="color:#64748b;font-size:11px;">[{r["market"]}]</span> {fmt_score(r["score"])}{fmt_rank_tag(r)}<br>'
            f'<span style="font-size:11.2px;color:#334155;">{metrics}{ind}</span></div>'
        )
    buy_html = "".join(buy_lines) or '<div style="color:#64748b;">今日无达到高分共振门槛的标的</div>'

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
            f'<span style="color:#64748b;font-size:11px;">[{r["market"]}]</span> {fmt_score(r["score"])}{fmt_rank_tag(r)} ({fmt_pct(r["chg_1d"])}｜20日{c20})<br>'
            f'{tags_html}<span style="font-size:11px;color:#64748b;">{ind}</span></div>'
        )
    exit_html = "".join(exit_lines) or '<div style="color:#64748b;">今日无触发经典高位逃顶/破位图形的标的</div>'

    def render_rank_movers(arr, is_riser=True):
        out = []
        for i, r in enumerate(arr[:8], 1):
            d1w = r.get("rank_delta_1w") or 0
            arrow = f'<span style="color:#059669;font-weight:700;">↑{d1w}名</span>' if is_riser else f'<span style="color:#dc2626;font-weight:700;">↓{abs(d1w)}名</span>'
            s1w = r.get("score_1w_ago")
            ds = r.get("score_delta_1w") or 0
            stxt = f"{s1w:+.0f}→{r['score']:+.0f}分({ds:+.0f})" if s1w is not None else f"{r['score']:+.0f}分"
            why = html.escape(r.get("change_reason_1w") or "")
            ind = f" [{html.escape(r['industry'])}]" if r.get("industry") else ""
            out.append(
                f'<div style="margin-bottom:5px;">{i}. {slink(r["code"], r["name"] + " (" + r["code"] + ")")} '
                f'<span style="color:#64748b;font-size:10.8px;">[{r["market"]}]{ind}</span> '
                f'#{r.get("rank_1w_ago","?")}→<strong>#{r.get("rank_now","?")}</strong> ({arrow})｜{stxt}<br>'
                f'<span style="font-size:11.1px;color:#475569;">动因：{why}</span></div>'
            )
        return "".join(out) or '<div style="color:#64748b;">本周无大幅跨级变动标的</div>'

    risers_html = render_rank_movers(snap.get("rank_risers_1w", []), True)
    fallers_html = render_rank_movers(snap.get("rank_fallers_1w", []), False)
    cooled = snap.get("exit_cooled_1w", [])
    cooled_note = (
        '<div style="background-color:#f0fdfa;border:1px solid #99f6e4;border-radius:7px;padding:7px 11px;margin-bottom:12px;font-size:11.6px;color:#115e59;">'
        '<strong>🧊 高位降温·逃顶警报已解除（较 1 周前危险度明显下降）：</strong>'
        + "；".join(
            f'{slink(r["code"], r["name"])}（净分 {r.get("score_1w_ago",0):+.0f}→<strong>{r["score"]:+.0f}</strong>，周↑{r.get("rank_delta_1w",0)}名，原警报：{html.escape((r.get("exit_tags_1w") or [""])[0])}）'
            for r in cooled[:6]
        )
        + "</div>"
    ) if cooled else ""

    def render_cycle_extremes(arr, pct_key, ref_price_key, ref_dt_key, is_drop=True, short_dt=True):
        out = []
        for i, r in enumerate(arr[:8], 1):
            pct = r.get(pct_key)
            ref_p = r.get(ref_price_key)
            ref_dt = str(r.get(ref_dt_key) or "")
            if short_dt and len(ref_dt) >= 10:
                ref_dt = ref_dt[5:]
            lbl = "高点" if is_drop else "低点"
            ind = f" — {html.escape(r['industry'])}" if r.get("industry") else ""
            out.append(
                f'<div style="margin-bottom:5px;">{i}. {slink(r["code"], r["name"] + " (" + r["code"] + ")")} '
                f'<span style="color:#64748b;font-size:10.8px;">[{r["market"]}]</span> {fmt_pct(pct)} ｜ {fmt_score(r["score"])}<br>'
                f'<span style="font-size:11px;color:#475569;">{lbl} {ref_p} ({ref_dt}) → 现价 <strong>{r["close"]}</strong>{ind}</span></div>'
            )
        return "".join(out) or '<div style="color:#64748b;">暂无</div>'

    dd_3m_html = render_cycle_extremes(snap.get("drop_from_3m_high", []), "dd_3m_hi", "hi_3m", "hi_3m_dt", is_drop=True, short_dt=True)
    up_3m_html = render_cycle_extremes(snap.get("rise_from_3m_low", []), "up_3m_lo", "lo_3m", "lo_3m_dt", is_drop=False, short_dt=True)
    dd_1y_html = render_cycle_extremes(snap.get("drop_from_1y_high", []), "dd_1y_hi", "hi_1y", "hi_1y_dt", is_drop=True, short_dt=False)
    up_1y_html = render_cycle_extremes(snap.get("rise_from_1y_low", []), "up_1y_lo", "lo_1y", "lo_1y_dt", is_drop=False, short_dt=False)

    vol_lines = "；".join(
        f'{slink(r["code"], r["name"])}（{r["market"]}，量比 <strong>{r["vol_ratio"]}x</strong>，{fmt_pct(r["chg_1d"])}，{fmt_score(r["score"])}）'
        for r in snap.get("volume_surges", [])[:8]
    ) or "今日无显著放量（量比≥1.8x）正股"

    wb_html = render_wb_section(wb_bundle)
    links = wb_bundle["links"]

    # Substack: <= 14 days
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

    # Active ETFs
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

    # YouTube: <= 14 days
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
<table role="presentation" width="100%" cellpadding="0" cellspacing="0" border="0" style="max-width:840px;background-color:#ffffff;border-radius:12px;overflow:hidden;border:1px solid #e2e8f0;">
<tr>
<td style="background-color:#0f172a;padding:22px 26px 18px 26px;color:#ffffff;">
<div style="font-size:11.2px;letter-spacing:1.3px;color:#94a3b8;margin-bottom:5px;">CLOUD DAILY INVESTMENT BRIEFING V3 · {date_iso}</div>
<h1 style="margin:0 0 7px 0;font-size:20.5px;font-weight:700;color:#ffffff;">投资每日简报 · {date_cn}（周排名异动 + 3月/1年高低点周期 + 港股5日高占比回购增持 + ETF调仓）</h1>
<p style="margin:0;font-size:12.3px;color:#cbd5e1;">0基础分历史PE/PB分位 · 近1周排名飙升/骤降追踪 · 5日回购占成交额精选(≥50万&amp;市值≥7亿) · 一键直达看板</p>
<div style="margin-top:11px;padding-top:9px;border-top:1px solid #334155;font-size:11.8px;color:#94a3b8;line-height:1.8;">
刷新时间：{html.escape(snap.get("generated_at", date_iso))} ｜ 已覆盖 <strong>{snap.get("fundamentals_covered", 0)}/{snap.get("equity_count", 0)}</strong> 只正股 5 年历史 PE/PB 分位与股东回报率<br>
🌐 <a href="{PUBLIC_URL}" style="color:#60a5fa;font-weight:700;">352股公网K线柱状图面板</a> ｜ 📖 <a href="{PUBLIC_URL}#rules" style="color:#93c5fd;font-weight:700;">评分公式说明</a> ｜ 🔄 <a href="{html.escape(links["corpact"])}" style="color:#34d399;font-weight:700;">港股增持/回购原表</a> ｜ 📢 <a href="{html.escape(links["hkearn"])}" style="color:#fda4af;font-weight:700;">港股业绩跟踪</a> ｜ 🌉 <a href="{html.escape(links["hkconnect"])}" style="color:#38bdf8;font-weight:700;">港股通名单</a> ｜ 📅 <a href="{html.escape(links["weeklyreview"])}" style="color:#c084fc;font-weight:700;">每周复盘&amp;周报</a>
</div>
</td>
</tr>
<tr><td style="padding:20px 26px;">

<h2 style="margin:0 0 10px 0;padding-bottom:6px;border-bottom:2px solid #1d4ed8;font-size:16.8px;color:#0f172a;">一、350+ 自选股 0 基础分扫描 &amp; 近 1 周排名大幅异动跟踪</h2>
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
<span style="font-size:11.2px;color:#2563eb;">💡 新增「近 1 周（5交易日前）全池排名大幅异动」：第一时间捕捉资金偷偷放量埋伏、越跌估值越便宜、或高位危险解除/新触发破位的股票。</span>
</div>

<table width="100%" cellpadding="0" cellspacing="0" border="0" style="border-collapse:collapse;font-size:11.7px;margin-bottom:10px;border:1px solid #e2e8f0;">
<thead><tr>
<th style="padding:6px 8px;background-color:#eff6ff;color:#1e3a8a;border-bottom:1px solid #bfdbfe;text-align:left;width:50%;">🚀 近 1 周排名飙升 Top 8（资金埋伏放量 / 越跌越便宜 / 风险解除）</th>
<th style="padding:6px 8px;background-color:#fff7ed;color:#9a3412;border-bottom:1px solid #fed7aa;text-align:left;width:50%;">📉 近 1 周排名骤降 Top 8（新触发逃顶破位 / 筹码出货 / 变贵）</th>
</tr></thead>
<tbody><tr>
<td style="padding:7px 8px;vertical-align:top;border-right:1px solid #e2e8f0;">{risers_html}</td>
<td style="padding:7px 8px;vertical-align:top;">{fallers_html}</td>
</tr></tbody>
</table>
{cooled_note}

<table width="100%" cellpadding="0" cellspacing="0" border="0" style="border-collapse:collapse;font-size:11.8px;margin-bottom:12px;border:1px solid #e2e8f0;">
<thead><tr>
<th style="padding:6px 8px;background-color:#ecfdf5;color:#065f46;border-bottom:1px solid #a7f3d0;text-align:left;width:50%;">🎯 绝对高分买点关注（5年历史低PE/PB + 高股东回报 + 吸筹）</th>
<th style="padding:6px 8px;background-color:#fef2f2;color:#991b1b;border-bottom:1px solid #fecaca;text-align:left;width:50%;">🚨 高位逃顶 / 跑路图形预警（双顶破位 / 二次破位 / 主力派发）</th>
</tr></thead>
<tbody><tr>
<td style="padding:7px 8px;vertical-align:top;border-right:1px solid #e2e8f0;">{buy_html}</td>
<td style="padding:7px 8px;vertical-align:top;">{exit_html}</td>
</tr></tbody>
</table>

<table width="100%" cellpadding="0" cellspacing="0" border="0" style="border-collapse:collapse;font-size:11.7px;margin-bottom:10px;border:1px solid #e2e8f0;">
<thead><tr>
<th style="padding:6px 8px;background-color:#fef2f2;color:#991b1b;border-bottom:1px solid #fecaca;text-align:left;width:50%;">📉 3 个月内从最高点跌最多 Top 8（结合评分辨别错杀 vs 接刀）</th>
<th style="padding:6px 8px;background-color:#f0fdf4;color:#166534;border-bottom:1px solid #bbf7d0;text-align:left;width:50%;">📈 3 个月内从最低点涨最多 Top 8（结合评分警惕过热止盈）</th>
</tr></thead>
<tbody><tr>
<td style="padding:7px 8px;vertical-align:top;border-right:1px solid #e2e8f0;">{dd_3m_html}</td>
<td style="padding:7px 8px;vertical-align:top;">{up_3m_html}</td>
</tr></tbody>
</table>

<table width="100%" cellpadding="0" cellspacing="0" border="0" style="border-collapse:collapse;font-size:11.7px;margin-bottom:10px;border:1px solid #e2e8f0;">
<thead><tr>
<th style="padding:6px 8px;background-color:#fff1f2;color:#881337;border-bottom:1px solid #fecdd3;text-align:left;width:50%;">📉 1 年内从最高点跌最多 Top 8（年度深度回撤观察池）</th>
<th style="padding:6px 8px;background-color:#ecfdf5;color:#065f46;border-bottom:1px solid #a7f3d0;text-align:left;width:50%;">📈 1 年内从最低点涨最多 Top 8（年度主升浪牛股观察池）</th>
</tr></thead>
<tbody><tr>
<td style="padding:7px 8px;vertical-align:top;border-right:1px solid #e2e8f0;">{dd_1y_html}</td>
<td style="padding:7px 8px;vertical-align:top;">{up_1y_html}</td>
</tr></tbody>
</table>

<div style="background-color:#f8fafc;border:1px solid #e2e8f0;border-radius:7px;padding:8px 12px;margin-bottom:18px;font-size:11.8px;color:#334155;">
<strong>🔥 今日放量异动（量比 ≥ 1.8x）：</strong>{vol_lines}
</div>

<h2 style="margin:18px 0 9px 0;padding-bottom:6px;border-bottom:2px solid #0f766e;font-size:16.8px;color:#0f172a;">二、港股近7日自选公告 · 5日高占比回购增持 · 港股通入通/出通 · 10亿+新股监控</h2>
{wb_html}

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
<strong>说明：</strong>本简报由 GitHub Actions 云端全自动零 Token 抓取生成（无需本机开机或手动登录），所有估值分位、周排名变动、3月/1年周期高低点回撤与港股 5 日占成交额比均源自公开披露与行情实时运算，仅供个人研究参考，不构成投资建议。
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
    all_stocks = snap.get("all_stocks", [])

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
        f_wb = ex.submit(fetch_workbuddy_bundle, all_stocks, now_cst)
        f_subs = [ex.submit(fetch_substack, a, now_ts) for a in SUBSTACK_AUTHORS]
        f_etfs = {tk: ex.submit(fetch_etf_full, tk) for tk, *_ in ACTIVE_ETFS}
        f_yts = [ex.submit(fetch_youtube, c, now_ts) for c in YOUTUBE_CREATORS]

        indices = f_idx.result()
        wb_bundle = f_wb.result()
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

    html_body = build_email_html(snap, indices, substacks, etf_data, etf_diffs, youtubes, wb_bundle, now_cst)
    if "雪球" in html_body or "xueqiu" in html_body.lower():
        html_body = re.sub(r"雪球|xueqiu", "", html_body, flags=re.I)

    (DATA_DIR / "latest_email_preview.html").write_text(html_body, encoding="utf-8")
    print(
        f"Built cloud email V3 HTML: {len(html_body.encode('utf-8'))/1024:.1f} KB "
        f"| 5d_buybacks={len(wb_bundle.get('buybacks_core', []))} "
        f"| 5d_increases={len(wb_bundle.get('increases', []))} "
        f"| hkc_next_in={len(wb_bundle.get('hkc_next_in', []))} "
        f"| ipos_10yi={len(wb_bundle.get('recent_ipos', []))}"
    )

    subject = f"投资每日简报 · {now_cst.strftime('%Y年%m月%d日')}（周排名+周期高低点 + 港股回购增持 + 港股通入通出通 + 10亿+新股 + ETF调仓）"
    if os.environ.get("DRY_RUN") == "1":
        print("DRY_RUN=1, skipping SMTP send.")
        return 0
    send_smtp(subject, html_body)
    return 0


if __name__ == "__main__":
    sys.exit(main())
