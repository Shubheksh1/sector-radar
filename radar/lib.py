"""Sector Radar data library: every source the jobs read. Run jobs with radar/run.py.

Builds data.json for the Sector Radar page from free live sources:
  - Yahoo Finance (via yfinance): daily prices and volumes, ETF shares outstanding
    (for creations / redemptions), FX, company fundamentals, analyst data, news.
  - FRED (St. Louis Fed, no key): US 10-year yield, broad dollar index, Brent crude.
  - GDELT DOC 2.0 (no key): monthly news volume by market and sector.
  - config.json: markets, company lists, policy events and context notes you edit.

Run:  python fetch_data.py          (live)
      python fetch_data.py --mock   (offline test with generated inputs)
Every source is optional: if one fails, the job logs it and leaves that field empty.
"""
import datetime as dt
import io
import json
import math
import random
import sys
import time

import pandas as pd

import os
MOCK = "--mock" in sys.argv or os.environ.get("RADAR_MOCK") == "1"
CFG = json.load(open("config.json", encoding="utf-8"))
TODAY = dt.date.today()
N = int(CFG.get("history_days", 620))
YSECT = {"Technology": "Technology", "Financial Services": "Financials", "Healthcare": "Health care",
         "Industrials": "Industrials", "Energy": "Energy", "Basic Materials": "Materials",
         "Consumer Cyclical": "Consumer discretionary", "Consumer Defensive": "Consumer staples",
         "Utilities": "Utilities", "Real Estate": "Real estate", "Communication Services": "Communication"}
SUBS = {"Technology": ["Semiconductors", "Software", "Hardware", "IT services"], "Financials": ["Banks", "Insurance", "Capital markets", "Lenders and NBFCs"],
        "Health care": ["Pharma", "Biotech", "Devices", "Hospitals"], "Industrials": ["Capital goods", "Defence", "Transport", "Infrastructure"],
        "Energy": ["Oil and gas", "Renewables", "Services"], "Materials": ["Metals", "Chemicals", "Mining"],
        "Consumer discretionary": ["Autos and EV", "Retail", "Leisure"], "Consumer staples": ["FMCG", "Food", "Beverages"],
        "Utilities": ["Power", "Gas", "Water"], "Real estate": ["Developers", "REITs"], "Communication": ["Telecom", "Media", "Internet platforms"]}
ORDER = list(SUBS.keys())
ERRORS = []


def log(*a):
    print(*a, flush=True)


def fail(where, e):
    ERRORS.append(f"{where}: {e}")
    log("  skipped", where, "-", e)


def r(x, d=4):
    try:
        x = float(x)
        return None if math.isnan(x) or math.isinf(x) else round(x, d)
    except (TypeError, ValueError):
        return None


# ---------------------------------------------------------------- sources
def get_prices(tickers):
    """Return {ticker: DataFrame[Close, Volume]} of daily history."""
    if MOCK:
        return mock_prices(tickers)
    import yfinance as yf
    out = {}
    for i in range(0, len(tickers), 40):
        chunk = tickers[i:i + 40]
        try:
            df = yf.download(chunk, period="3y", interval="1d", group_by="ticker", auto_adjust=True,
                             threads=True, progress=False)
        except Exception as e:  # noqa: BLE001
            fail(f"prices {chunk[0]}..", e)
            continue
        for t in chunk:
            try:
                sub = df[t] if isinstance(df.columns, pd.MultiIndex) else df
                sub = sub[[c for c in ["Open", "High", "Low", "Close", "Volume"] if c in sub.columns]].dropna(subset=["Close"])
                if len(sub) > 30:
                    out[t] = sub
                else:
                    fail(f"prices {t}", "no history")
            except Exception as e:  # noqa: BLE001
                fail(f"prices {t}", e)
        time.sleep(2)
    return out


def get_shares(ticker):
    """ETF shares outstanding history (Series indexed by date)."""
    if MOCK:
        idx = pd.date_range(end=TODAY, periods=300, freq="D")
        return pd.Series([1e8 * (1 + 0.0004 * i + random.uniform(-0.01, 0.01)) for i in range(300)], index=idx)
    import yfinance as yf
    try:
        s = yf.Ticker(ticker).get_shares_full(start=(TODAY - dt.timedelta(days=300)).isoformat())
        if s is None or len(s) == 0:
            return None
        s.index = pd.to_datetime(s.index).tz_localize(None)
        return s[~s.index.duplicated(keep="last")].sort_index()
    except Exception as e:  # noqa: BLE001
        fail(f"shares {ticker}", e)
        return None


def get_company(ticker, statements=True):
    """Fundamentals, analyst view, insider activity and headlines for one company."""
    if MOCK:
        random.seed("co" + ticker)
        _sec, _ind = random.choice(MOCK_IND)
        return {"info": {"shortName": "Mock " + ticker, "sector": _sec, "industry": _ind, "currency": "USD", "marketCap": random.uniform(5e9, 5e11),
                         "trailingPE": random.uniform(8, 50), "returnOnEquity": random.uniform(0.03, 0.35), "debtToEquity": random.uniform(0, 200),
                         "earningsGrowth": random.uniform(-0.2, 0.5), "trailingAnnualDividendYield": random.uniform(0, 0.04),
                         "recommendationMean": random.uniform(1.5, 3.5), "targetMeanPrice": 110, "currentPrice": 100, "heldPercentInstitutions": random.uniform(0.2, 0.9)},
                "rec": {"strongBuy": 5, "buy": 10, "hold": 6, "sell": 1, "strongSell": 0}, "insider": random.choice(["Net buying", "Neutral", "Net selling"]),
                "news": [{"date": TODAY.isoformat(), "title": "Mock headline for " + ticker, "src": "Mock", "url": "https://example.com", "tone": 0}],
                "health": {"revenue": random.uniform(1e9, 5e10), "revg": random.uniform(-10, 30), "rev3": random.uniform(-5, 20), "opm": random.uniform(2, 30), "opmChg": random.uniform(-3, 3), "fcfm": random.uniform(-5, 20),
                           "cconv": random.uniform(0.4, 1.3), "ndebitda": random.uniform(-0.5, 4), "intcov": random.uniform(1, 20), "curr": random.uniform(0.7, 2.2), "dilution": random.uniform(-2, 4), "fscore": random.randint(2, 9), "_fcf": random.uniform(-1e8, 3e9)}}
    import yfinance as yf
    t = yf.Ticker(ticker)
    out = {"info": {}, "rec": None, "insider": None, "news": [], "health": {}}
    out["health"] = statement_health(t) if statements else {}
    try:
        out["info"] = t.info or {}
    except Exception as e:  # noqa: BLE001
        fail(f"info {ticker}", e)
    try:
        rec = t.recommendations
        if rec is not None and len(rec):
            row = rec.iloc[0]
            out["rec"] = {k: float(row.get(k, 0) or 0) for k in ["strongBuy", "buy", "hold", "sell", "strongSell"]}
    except Exception as e:  # noqa: BLE001
        fail(f"recommendations {ticker}", e)
    try:
        ip = t.insider_purchases
        if ip is not None and len(ip):
            first = ip.columns[0]
            net = ip[ip[first].astype(str).str.contains("Net Shares", case=False)]
            if len(net):
                v = float(net.iloc[0].get("Shares", 0) or 0)
                out["insider"] = "Net buying" if v > 0 else "Net selling" if v < 0 else "Neutral"
    except Exception as e:  # noqa: BLE001
        fail(f"insiders {ticker}", e)
    try:
        for n in (t.get_news(count=5) or [])[:5]:
            c = n.get("content", n)
            title = c.get("title")
            if not title:
                continue
            date = (c.get("pubDate") or c.get("displayTime") or "")[:10]
            if not date and n.get("providerPublishTime"):
                date = dt.datetime.fromtimestamp(n["providerPublishTime"], dt.timezone.utc).date().isoformat()
            prov = c.get("provider", {}).get("displayName") if isinstance(c.get("provider"), dict) else n.get("publisher")
            url = (c.get("canonicalUrl") or {}).get("url") if isinstance(c.get("canonicalUrl"), dict) else n.get("link")
            out["news"].append({"date": date, "title": title, "src": prov or "Yahoo Finance", "url": url if url and url.startswith("https://") else None, "tone": 0})
    except Exception as e:  # noqa: BLE001
        fail(f"news {ticker}", e)
    time.sleep(0.4)
    return out


def statement_health(tk_obj):
    """Health inputs from annual statements (latest year first). Missing items stay None."""
    def row(df, *names):
        if df is None or df.empty:
            return []
        for n in names:
            if n in df.index:
                return [None if pd.isna(v) else float(v) for v in df.loc[n].tolist()]
        return []
    try:
        inc, bal, cf = tk_obj.income_stmt, tk_obj.balance_sheet, tk_obj.cashflow
    except Exception as e:  # noqa: BLE001
        fail("statements", e)
        return {}
    rev = row(inc, "Total Revenue", "Operating Revenue")
    opi = row(inc, "Operating Income", "EBIT")
    ni = row(inc, "Net Income", "Net Income Common Stockholders")
    ebitda = row(inc, "EBITDA", "Normalized EBITDA")
    ebit = row(inc, "EBIT", "Operating Income")
    intx = row(inc, "Interest Expense", "Interest Expense Non Operating")
    gp = row(inc, "Gross Profit")
    debt = row(bal, "Total Debt")
    cash = row(bal, "Cash Cash Equivalents And Short Term Investments", "Cash And Cash Equivalents")
    ca, cl = row(bal, "Current Assets"), row(bal, "Current Liabilities")
    ta, ltd = row(bal, "Total Assets"), row(bal, "Long Term Debt")
    sh = row(bal, "Ordinary Shares Number", "Share Issued")
    cfo, fcf = row(cf, "Operating Cash Flow"), row(cf, "Free Cash Flow")
    g = lambda a, i=0: a[i] if len(a) > i and a[i] is not None else None
    dv = lambda a, b: a / b if a is not None and b not in (None, 0) else None
    out = {"revenue": g(rev)}
    if g(rev) and g(rev, 1):
        out["revg"] = (g(rev) / g(rev, 1) - 1) * 100
    if g(rev) and g(rev, 3) and g(rev, 3) > 0:
        out["rev3"] = ((g(rev) / g(rev, 3)) ** (1 / 3) - 1) * 100
    m0, m1 = dv(g(opi), g(rev)), dv(g(opi, 1), g(rev, 1))
    if m0 is not None:
        out["opm"] = m0 * 100
    if m0 is not None and m1 is not None:
        out["opmChg"] = (m0 - m1) * 100
    if dv(g(fcf), g(rev)) is not None:
        out["fcfm"] = dv(g(fcf), g(rev)) * 100
    if g(ni) and g(ni) > 0 and g(cfo) is not None:
        out["cconv"] = g(cfo) / g(ni)
    if g(debt) is not None and g(ebitda) and g(ebitda) > 0:
        out["ndebitda"] = (g(debt) - (g(cash) or 0)) / g(ebitda)
    if g(ebit) is not None and g(intx):
        out["intcov"] = g(ebit) / abs(g(intx))
    if dv(g(ca), g(cl)) is not None:
        out["curr"] = dv(g(ca), g(cl))
    if g(sh) and g(sh, 1):
        out["dilution"] = (g(sh) / g(sh, 1) - 1) * 100
    pts, n = 0, 0
    def chk(cond):
        nonlocal pts, n
        if cond is not None:
            n += 1
            pts += 1 if cond else 0
    roa0, roa1 = dv(g(ni), g(ta)), dv(g(ni, 1), g(ta, 1))
    chk(None if roa0 is None else roa0 > 0)
    chk(None if g(cfo) is None else g(cfo) > 0)
    chk(None if roa0 is None or roa1 is None else roa0 > roa1)
    chk(None if g(cfo) is None or g(ni) is None else g(cfo) > g(ni))
    lv0, lv1 = dv(g(ltd), g(ta)), dv(g(ltd, 1), g(ta, 1))
    chk(None if lv0 is None or lv1 is None else lv0 <= lv1)
    cr0, cr1 = dv(g(ca), g(cl)), dv(g(ca, 1), g(cl, 1))
    chk(None if cr0 is None or cr1 is None else cr0 > cr1)
    chk(None if not (g(sh) and g(sh, 1)) else g(sh) <= g(sh, 1))
    gm0, gm1 = dv(g(gp), g(rev)), dv(g(gp, 1), g(rev, 1))
    chk(None if gm0 is None or gm1 is None else gm0 > gm1)
    at0, at1 = dv(g(rev), g(ta)), dv(g(rev, 1), g(ta, 1))
    chk(None if at0 is None or at1 is None else at0 > at1)
    if n >= 6:
        out["fscore"] = round(pts * 9 / n)
    out["_fcf"] = g(fcf)
    return {k: (round(v, 2) if isinstance(v, float) else v) for k, v in out.items() if v is not None}


def get_fred(series_id):
    if MOCK:
        return [{"date": TODAY.isoformat(), "value": random.uniform(1, 100)}]
    import requests
    try:
        txt = requests.get(f"https://fred.stlouisfed.org/graph/fredgraph.csv?id={series_id}", timeout=30).text
        df = pd.read_csv(io.StringIO(txt))
        df.columns = ["date", "value"]
        df["value"] = pd.to_numeric(df["value"], errors="coerce")
        df = df.dropna()
        return df.tail(90).to_dict("records")
    except Exception as e:  # noqa: BLE001
        fail(f"FRED {series_id}", e)
        return []


def get_gdelt_months(query, months=8):
    """Monthly news volume (sum of GDELT's daily share of coverage) for the last N months."""
    if MOCK:
        return [round(random.uniform(50, 300), 1) for _ in range(months)]
    import requests
    try:
        url = "https://api.gdeltproject.org/api/v2/doc/doc"
        res = requests.get(url, params={"query": query, "mode": "timelinevol", "timespan": f"{months + 1}months", "format": "json"}, timeout=40)
        time.sleep(6)  # GDELT asks for at most one request every 5 seconds
        data = res.json().get("timeline", [{}])[0].get("data", [])
        s = pd.Series({pd.to_datetime(d["date"][:8]): float(d["value"]) for d in data})
        m = s.resample("ME").sum().tail(months)
        vals = [round(v * 100, 2) for v in m.tolist()]
        return vals if len(vals) >= 3 else None
    except Exception as e:  # noqa: BLE001
        fail(f"GDELT {query[:40]}", e)
        time.sleep(6)
        return None



# ---------------------------------------------------------------- official flow files
NSDL_MAP = {"Financial Services": "Financials", "Information Technology": "Technology", "Oil, Gas & Consumable Fuels": "Energy",
            "Healthcare": "Health care", "Capital Goods": "Industrials", "Construction": "Industrials", "Services": "Industrials",
            "Diversified": "Industrials", "Automobile and Auto Components": "Consumer discretionary", "Consumer Durables": "Consumer discretionary",
            "Consumer Services": "Consumer discretionary", "Textiles": "Consumer discretionary", "Fast Moving Consumer Goods": "Consumer staples",
            "Metals & Mining": "Materials", "Chemicals": "Materials", "Construction Materials": "Materials", "Forest Materials": "Materials",
            "Power": "Utilities", "Utilities": "Utilities", "Realty": "Real estate", "Telecommunication": "Communication",
            "Media, Entertainment & Publication": "Communication"}
JPX_TYPES = [("Life & Non-Life", "Life and non-life insurers", "domestic"), ("City & Regional", "City and regional banks", "domestic"),
             ("Trust BK", "Trust banks (pension money)", "domestic"), ("Other Financials", "Other financials", "domestic"),
             ("Investment Trusts", "Investment trusts (mutual funds)", "domestic"), ("Business Cos", "Business companies (buybacks)", "corporate"),
             ("Other Cos", "Other companies", "corporate"), ("Foreigners", "Foreigners", "foreign"), ("Individuals", "Individuals", "retail"),
             ("Securities Cos", "Securities companies", "domestic")]
UA = {"User-Agent": "Mozilla/5.0 (compatible; SectorRadar/1.0; personal research)"}


POS_W = set("beat beats record surge surges jump jumps gain gains rise rises rising strong growth upgrade upgrades raises raised win wins wins award expands expansion profit profits rally rallies outperform boost boosts approval approved order orders contract contracts partnership breakthrough launch launches buyback dividend recovery rebound robust soar soars".split())
NEG_W = set("miss misses cut cuts plunge plunges drop drops fall falls falling weak loss losses downgrade downgrades lawsuit probe investigation fine fined fraud recall delay delays strike layoffs layoff warning warns slump slumps decline declines default sanction sanctions ban halt halts crash crashes resign resigns scandal shortage disruption tariff tariffs war".split())


def headline_score(title):
    """Simple finance word-list score from -1 to +1 (a rough guide; Claude can re-read headlines in the app)."""
    import re
    w = re.findall(r"[a-z]+", str(title).lower())
    p, n = sum(x in POS_W for x in w), sum(x in NEG_W for x in w)
    return round((p - n) / max(1, p + n), 2) if p + n else 0.0


def gdelt_feed(query):
    """Last 7 days of articles and 30 days of daily tone and volume for a GDELT query."""
    if MOCK:
        days = [{"date": (TODAY - dt.timedelta(days=29 - i)).isoformat(), "tone": round(random.uniform(-3, 1), 2), "vol": round(random.uniform(0.1, 1), 2)} for i in range(30)]
        arts = [{"date": (TODAY - dt.timedelta(days=random.randint(0, 6))).isoformat(), "title": f"Mock headline {j} about {query[:30]}", "src": "mock.example", "url": "https://example.com", "country": "", "score": round(random.uniform(-1, 1), 2)} for j in range(10)]
        return {"query": query, "days": days, "articles": arts}
    import requests
    base = "https://api.gdeltproject.org/api/v2/doc/doc"
    out = {"query": query, "days": [], "articles": []}
    try:
        js = requests.get(base, params={"query": query + " sourcelang:english", "mode": "artlist", "maxrecords": 25, "sort": "datedesc", "timespan": "7d", "format": "json"}, timeout=40).json()
        for a in js.get("articles", []):
            d = a.get("seendate", "")
            out["articles"].append({"date": f"{d[:4]}-{d[4:6]}-{d[6:8]}" if len(d) >= 8 else "", "title": a.get("title", ""), "src": a.get("domain", ""), "url": a.get("url") if str(a.get("url", "")).startswith("https://") else None,
                                    "country": a.get("sourcecountry", ""), "score": headline_score(a.get("title", ""))})
    except Exception as e:  # noqa: BLE001
        fail(f"GDELT articles {query[:30]}", e)
    time.sleep(6)
    try:
        tone = {}
        for mode, key in (("timelinetone", "tone"), ("timelinevol", "vol")):
            js = requests.get(base, params={"query": query + " sourcelang:english", "mode": mode, "timespan": "30d", "format": "json"}, timeout=40).json()
            data = (js.get("timeline") or [{}])[0].get("data", [])
            sr = pd.Series({pd.to_datetime(x["date"][:8]): float(x["value"]) for x in data})
            if len(sr):
                agg = sr.resample("D").mean()
                for d, v in agg.items():
                    tone.setdefault(d.date().isoformat(), {})[key] = None if pd.isna(v) else round(v, 3)
            time.sleep(6)
        out["days"] = [{"date": d, "tone": v.get("tone"), "vol": v.get("vol")} for d, v in sorted(tone.items())][-30:]
    except Exception as e:  # noqa: BLE001
        fail(f"GDELT tone {query[:30]}", e)
    return out


def company_headlines(name, market):
    """Recent headlines for a company from Google News RSS."""
    if MOCK:
        return [{"date": TODAY.isoformat(), "title": f"Mock news: {name} wins order", "src": "Mock", "url": "https://example.com", "score": 0.5}]
    import re
    import urllib.parse
    import xml.etree.ElementTree as ET
    clean = re.sub(r"\b(ltd|limited|inc|corp|corporation|plc|co|company|holdings|group|ag|sa|nv)\.?\b", "", str(name), flags=re.I).strip(" ,.")
    loc = {"India": ("en-IN", "IN"), "Japan": ("en-US", "US")}.get(market, ("en-US", "US"))
    url = "https://news.google.com/rss/search?q=" + urllib.parse.quote(f'"{clean}"') + f"&hl={loc[0]}&gl={loc[1]}&ceid={loc[1]}:en"
    out = []
    try:
        root = ET.fromstring(http_get(url).content)
        for it in root.iter("item"):
            title = (it.findtext("title") or "").strip()
            src = (it.findtext("source") or "").strip()
            if src and title.endswith(" - " + src):
                title = title[: -len(src) - 3]
            try:
                d = dt.datetime.strptime((it.findtext("pubDate") or "")[:25].strip(), "%a, %d %b %Y %H:%M:%S").date().isoformat()
            except ValueError:
                d = ""
            link = it.findtext("link") or ""
            out.append({"date": d, "title": title, "src": src or "Google News", "url": link if link.startswith("https://") else None, "score": headline_score(title)})
            if len(out) >= 12:
                break
    except Exception as e:  # noqa: BLE001
        fail(f"news {name[:30]}", e)
    time.sleep(1.2)
    return out


SUFFIX_RE = r"\b(ltd|limited|inc|corp|corporation|plc|co|company|holdings?|group|ag|se|sa|nv|a/s|asa|ab|oyj|spa|kk|tbk|bhd|the|and|class [a-z])\.?(?=\s|$|,)"


def clean_name(name):
    """Company name without legal suffixes, in title case: 'ELI LILLY AND CO' -> 'Eli Lilly'."""
    import re
    n = re.sub(SUFFIX_RE, " ", str(name), flags=re.I)
    n = re.sub(r"[^A-Za-z0-9&\-' ]", " ", n)
    n = " ".join(n.split())
    return n.title() if n.isupper() else n


def name_patterns(name, aliases=()):
    """Regex patterns that find a company in a headline: the clean name, and its first two words."""
    import re
    n = clean_name(name)
    w = n.split()
    two = " ".join(w[:2]).rstrip(" &-")
    pats = {n} | ({two} if len(w) > 2 and " " in two else set()) | set(aliases or ())
    return [re.compile(r"\b" + re.escape(x) + r"\b", re.I) for x in pats if len(x) >= 4 or x.isupper()]


def _gnews_items(url, limit):
    import xml.etree.ElementTree as ET
    out = []
    root = ET.fromstring(http_get(url).content)
    for it in root.iter("item"):
        title = (it.findtext("title") or "").strip()
        src = (it.findtext("source") or "").strip()
        if src and title.endswith(" - " + src):
            title = title[: -len(src) - 3]
        try:
            d = dt.datetime.strptime((it.findtext("pubDate") or "")[:25].strip(), "%a, %d %b %Y %H:%M:%S").date().isoformat()
        except ValueError:
            d = ""
        link = it.findtext("link") or ""
        out.append({"date": d, "title": title, "src": src or "Google News", "url": link if link.startswith("https://") else None, "score": headline_score(title)})
        if len(out) >= limit:
            break
    return out


def gnews_search(query, days=7, market=None, limit=100, mock_names=None):
    """Google News RSS search over the last N days (no key). Returns up to 100 headlines, each scored."""
    if MOCK:
        random.seed(f"gn{query}{days}{TODAY}")
        names = mock_names or ["Acme"]
        words = ["surges", "wins", "record", "growth", "falls", "probe", "delay", "launch", "beats", "cuts"]
        items = [{"date": (TODAY - dt.timedelta(days=random.randint(0, days - 1))).isoformat(),
                 "title": f"{random.choice(names)} {random.choice(words)} as {query.strip(chr(34))} {random.choice(words)}",
                 "src": "mock.example", "url": "https://example.com"} for _ in range(random.randint(3, 40))]
        for a in items:
            a["score"] = headline_score(a["title"])
        return items
    import urllib.parse
    loc = {"India": ("en-IN", "IN")}.get(market, ("en-US", "US"))
    url = "https://news.google.com/rss/search?q=" + urllib.parse.quote(f"{query} when:{days}d") + f"&hl={loc[0]}&gl={loc[1]}&ceid={loc[1]}:en"
    out = []
    for attempt in range(3):
        try:
            out = _gnews_items(url, limit)
            break
        except Exception as e:  # noqa: BLE001
            if attempt == 2 or not any(c in str(e) for c in ("429", "503", "Timeout", "timed out")):
                fail(f"Google News {query[:40]}", e)
                break
            time.sleep(20 * (attempt + 1))
    time.sleep(1.0)
    return out


def daily_counts(items):
    """{date: [headline count, average score]} from a list of scored headlines."""
    acc = {}
    for a in items:
        if a.get("date"):
            acc.setdefault(a["date"], []).append(a.get("score") or 0.0)
    return {d: [len(v), round(sum(v) / len(v), 3)] for d, v in acc.items()}


def gnews_feed(query, market=None):
    """Same shape as gdelt_feed, built from Google News: tone = average headline score per day (-1 to +1)."""
    items = gnews_search(query, days=30, market=market)
    days = [{"date": d, "tone": v[1], "vol": v[0]} for d, v in sorted(daily_counts(items).items())][-30:]
    arts = sorted(items, key=lambda a: a["date"], reverse=True)[:25]
    return {"query": query, "days": days, "articles": arts, "source": "google"}


def sec_backlogs(tickers, sec_ua):
    """Order backlog for US-listed filers: remaining performance obligations (signed contracts not yet
    billed) from SEC XBRL filings. Free; needs a contact email in the User-Agent (SEC_EMAIL secret)."""
    out = {}
    if MOCK:
        for t in tickers[:60]:
            random.seed(f"rpo{t}")
            if random.random() < 0.5:
                continue
            base = random.uniform(2e9, 80e9)
            ends = [(TODAY - dt.timedelta(days=91 * i + 60)).isoformat() for i in range(8, -1, -1)]
            hist = [[e, round(base * (1 + 0.03 * k) * random.uniform(0.95, 1.05))] for k, e in enumerate(ends)]
            out[t] = {"value": hist[-1][1], "currency": "USD", "asOf": hist[-1][0], "hist": hist, "yoy": round(hist[-1][1] / hist[-5][1] - 1, 3),
                      "src": "SEC 10-Q: remaining performance obligations"}
        return out
    if not sec_ua:
        fail("SEC order backlog", "add the SEC_EMAIL secret (your email) first")
        return out
    import requests
    s = requests.Session()
    s.headers.update({"User-Agent": sec_ua, "Accept-Encoding": "gzip, deflate"})
    try:
        m = s.get("https://www.sec.gov/files/company_tickers.json", timeout=40).json()
    except Exception as e:  # noqa: BLE001
        fail("SEC ticker list", e)
        return out
    cik = {str(v["ticker"]).upper(): int(v["cik_str"]) for v in m.values()}
    oldest = (TODAY - dt.timedelta(days=460)).isoformat()
    for t in tickers:
        c = cik.get(t.upper()) or cik.get(t.upper().replace("-", ".")) or cik.get(t.upper().replace(".", "-"))
        if not c:
            continue
        for tax, concept in (("us-gaap", "RevenueRemainingPerformanceObligation"), ("ifrs-full", "TransactionPriceAllocatedToRemainingPerformanceObligations")):
            try:
                r = s.get(f"https://data.sec.gov/api/xbrl/companyconcept/CIK{c:010d}/{tax}/{concept}.json", timeout=40)
            except Exception as e:  # noqa: BLE001
                fail(f"SEC backlog {t}", e)
                break
            finally:
                time.sleep(0.15)
            if r.status_code == 404:
                continue
            if r.status_code != 200:
                fail(f"SEC backlog {t}", f"HTTP {r.status_code}")
                break
            units = r.json().get("units") or {}
            if not units:
                continue
            cur, rows = max(units.items(), key=lambda kv: len(kv[1]))
            pts = {}
            for x in rows:
                if x.get("end") and x.get("val") is not None and str(x.get("form", "")).split("/")[0] in ("10-Q", "10-K", "20-F", "40-F", "6-K"):
                    if x["end"] not in pts or x.get("filed", "") > pts[x["end"]][0]:
                        pts[x["end"]] = (x.get("filed", ""), x["val"], x.get("form"))
            hist = [[e, v[1]] for e, v in sorted(pts.items())][-9:]
            if not hist or hist[-1][0] < oldest:
                break
            last = dt.date.fromisoformat(hist[-1][0])
            ago = [h for h in hist if 330 <= (last - dt.date.fromisoformat(h[0])).days <= 400]
            out[t] = {"value": hist[-1][1], "currency": cur, "asOf": hist[-1][0], "hist": hist,
                      "yoy": round(hist[-1][1] / ago[-1][1] - 1, 3) if ago and ago[-1][1] else None,
                      "src": f"SEC {pts[hist[-1][0]][2]}: remaining performance obligations"}
            break
    return out


INR_UNIT = {"crore": 1, "crores": 1, "cr": 1, "lakh": 0.01, "lakhs": 0.01, "lac": 0.01, "million": 0.1, "mn": 0.1, "billion": 100, "bn": 100}


def inr_crore(text):
    """First rupee amount in a filing summary, in Rs crore; a stated range gives its midpoint. None if not stated."""
    import re
    num_ = r"([\d,]+(?:\.\d+)?)"
    unit = r"(crores?|cr\b|lakhs?|lac\b|million|mn\b|billion|bn\b)"
    cur = r"(?:rs\.?|inr|₹)\s*"
    rng = re.search(cur + num_ + r"\s*" + unit + r"?\s*(?:to|and|-|–)\s*" + r"(?:rs\.?|inr|₹)?\s*" + num_ + r"\s*" + unit, text, re.I)
    if rng:
        u = INR_UNIT[rng.group(4).lower().rstrip(".")]
        a, b = float(rng.group(1).replace(",", "")) * INR_UNIT[(rng.group(2) or rng.group(4)).lower()], float(rng.group(3).replace(",", "")) * u
        return round((a + b) / 2, 1)
    m = re.search(cur + num_ + r"\s*" + unit, text, re.I) or re.search(num_ + r"\s*" + r"(crores?|cr\b)", text, re.I)
    if not m:
        return None
    return round(float(m.group(1).replace(",", "")) * INR_UNIT[m.group(2).lower()], 1)


ORDER_RE = r"\b(bag(?:ged|s|ging)?|receiv\w*|secur\w*|won|wins?|award\w*|bagging)\b[^.]{0,120}?\b(orders?|contracts?|LoA|letter of award|work order)\b"


def nse_order_wins(start, end):
    """NSE company announcements of new orders and contracts between two dates, with the amount where stated."""
    import re
    if MOCK:
        random.seed(f"ord{start}{end}")
        tks = ["LT", "BEL", "HAL", "BHEL", "KEC", "NCC", "RVNL", "SIEMENS", "ABB", "POWERINDIA"]
        out = []
        for _ in range(random.randint(3, 10)):
            amt = random.choice([None, round(random.uniform(50, 4000), 1)])
            out.append({"date": (start + dt.timedelta(days=random.randint(0, max(0, (end - start).days)))).isoformat(), "tk": random.choice(tks) + ".NS",
                        "text": f"Company has received an order worth Rs {amt} crore" if amt else "Company has bagged a significant order", "cr": amt, "url": None})
        return out
    import requests
    s = requests.Session()
    s.headers.update({**UA, "Accept": "application/json", "Referer": "https://www.nseindia.com/companies-listing/corporate-filings-announcements"})
    out = []
    try:
        s.get("https://www.nseindia.com/", timeout=30)
        url = f"https://www.nseindia.com/api/corporate-announcements?index=equities&from_date={start:%d-%m-%Y}&to_date={end:%d-%m-%Y}"
        data = s.get(url, timeout=90).json()
    except Exception as e:  # noqa: BLE001
        fail(f"NSE announcements {start}", e)
        return out
    rows = data if isinstance(data, list) else (data or {}).get("data") or []
    for a in rows:
        desc, txt = str(a.get("desc") or ""), str(a.get("attchmntText") or "")
        if "court" in desc.lower() or not (("order" in desc.lower() and re.search(r"bagging|receiv|award|contract", desc, re.I)) or re.search(ORDER_RE, txt, re.I)):
            continue
        d = None
        for f, v in (("%d-%b-%Y %H:%M:%S", a.get("an_dt")), ("%Y-%m-%d %H:%M:%S", a.get("sort_date"))):
            try:
                d = dt.datetime.strptime(str(v), f).date().isoformat()
                break
            except (TypeError, ValueError):
                pass
        if not d or not a.get("symbol"):
            continue
        out.append({"date": d, "tk": str(a["symbol"]).strip() + ".NS", "text": " ".join((txt or desc).split())[:300],
                    "cr": inr_crore(txt), "url": a.get("attchmntFile") if str(a.get("attchmntFile") or "").startswith("https://") else None})
    return out


def http_get(url, **kw):
    import requests
    r = requests.get(url, headers=UA, timeout=40, **kw)
    r.raise_for_status()
    return r


def jpx_weekly(n=8):
    """Japan: net buying by investor type, TSE Prime (or all Tokyo & Nagoya), JPY bn per week. Source: JPX weekly file."""
    if MOCK:
        lab = [f"W{i + 1}" for i in range(n)]
        return {"freq": "week", "unit": "¥bn", "labels": lab, "src": "JPX Trading by Type of Investors (mock)", "delay": "Published the 4th business day of the next week",
                "types": [{"type": t[1], "group": t[2], "net": [round(random.uniform(-500, 500), 1) for _ in range(n)]} for t in JPX_TYPES]}
    import re
    links = []
    for page in ["https://www.jpx.co.jp/english/markets/statistics-equities/investor-type/index.html",
                 "https://www.jpx.co.jp/english/markets/statistics-equities/investor-type/00-00-archives-00.html"]:
        try:
            html = http_get(page).text
            links += re.findall(r'href="([^"]*stock_1_w_(\d{8})_(\d{8})\.xlsx?)"', html)
        except Exception as e:  # noqa: BLE001
            fail(f"JPX page {page[-30:]}", e)
    seen, rows = set(), []
    for href, d0, d1 in sorted(links, key=lambda x: x[2]):
        if d1 in seen:
            continue
        seen.add(d1)
        rows.append((href if href.startswith("http") else "https://www.jpx.co.jp" + href, d0, d1))
    rows = rows[-n:]
    weeks = []
    for url, d0, d1 in rows:
        try:
            book = pd.read_excel(io.BytesIO(http_get(url).content), sheet_name=None, header=None)
            sheet = None
            for name, df in book.items():
                txt = " ".join(str(x) for x in df.astype(str).values.ravel()[:4000])
                if "Tokyo & Nagoya" in txt:
                    sheet = df
            sheet = sheet if sheet is not None else list(book.values())[0]
            got = {}
            for _, row in sheet.iterrows():
                cells = [str(x) for x in row.tolist()]
                label = " ".join(c for c in cells if c and c != "nan" and not c.replace(",", "").replace(".", "").replace("-", "").isdigit())
                nums = []
                for c in row.tolist():
                    try:
                        if isinstance(c, (int, float)) and not (isinstance(c, float) and math.isnan(c)):
                            nums.append(float(c))
                        elif isinstance(c, str) and c.replace(",", "").replace("-", "").replace(".", "").strip().isdigit():
                            nums.append(float(c.replace(",", "")))
                    except ValueError:
                        pass
                for key, name, grp in JPX_TYPES:
                    if key.lower() in label.lower() and name not in got:
                        if len(nums) >= 12:
                            got[name] = nums[10] / 1e6   # value balance, 1,000 yen -> JPY bn
                        elif len(nums) >= 6:
                            got[name] = nums[4] / 1e6
                        break
            if got:
                weeks.append((d1, got))
        except Exception as e:  # noqa: BLE001
            fail(f"JPX file {d1}", e)
    if len(weeks) < 3:
        return None
    return {"freq": "week", "unit": "¥bn", "labels": [f"{w[0][4:6]}/{w[0][6:]}" for w in weeks],
            "src": "Japan Exchange Group, Trading by Type of Investors (Tokyo & Nagoya)", "delay": "Published the 4th business day of the next week",
            "types": [{"type": name, "group": grp, "net": [r(w[1].get(name), 1) for w in weeks]} for _, name, grp in JPX_TYPES if any(name in w[1] for w in weeks)]}


def mof_weekly(n=8):
    """Japan cross-border flows (JPY bn per week). Columns follow MOF's weekly CSV layout."""
    if MOCK:
        g = lambda: [round(random.uniform(-1500, 1500), 1) for _ in range(n)]
        return {"unit": "¥bn", "labels": [f"W{i + 1}" for i in range(n)], "src": "Ministry of Finance (mock)", "foreignStocks": g(), "foreignBonds": g(),
                "residentsForeignStocks": g(), "residentsForeignBonds": g()}
    import csv
    raw = http_get("https://www.mof.go.jp/policy/international_policy/reference/itn_transactions_in_securities/week.csv").content
    for enc in ("utf-8-sig", "cp932", "shift_jis"):
        try:
            text = raw.decode(enc)
            break
        except UnicodeDecodeError:
            text = None
    rows = [row for row in csv.reader(io.StringIO(text or "")) if row and row[0][:2] in ("20", "19") and len(row) >= 18]
    rows = rows[-n:]
    num = lambda x: r(float(str(x).replace(",", "").strip()) / 10, 1) if str(x).strip() not in ("", "-") else None
    if len(rows) < 3:
        return None
    return {"unit": "¥bn", "labels": [row[0].split("～")[-1].strip() for row in rows], "src": "Ministry of Finance, International Transactions in Securities (weekly)",
            "foreignStocks": [num(row[14]) for row in rows], "foreignBonds": [num(row[17]) for row in rows],
            "residentsForeignStocks": [num(row[3]) for row in rows], "residentsForeignBonds": [num(row[6]) for row in rows]}


def nse_fii_dii():
    """India: today's provisional FII/FPI and DII net cash-market buying (INR crore). NSE often blocks cloud servers."""
    if MOCK:
        return {"date": TODAY.isoformat(), "fii": round(random.uniform(-4000, 4000)), "dii": round(random.uniform(-3000, 5000))}
    import requests
    s = requests.Session()
    s.headers.update({**UA, "Accept": "application/json", "Referer": "https://www.nseindia.com/reports/fii-dii"})
    s.get("https://www.nseindia.com/", timeout=30)
    data = s.get("https://www.nseindia.com/api/fiidiiTradeReact", timeout=30).json()
    out = {}
    for d in data:
        cat = str(d.get("category", "")).upper()
        val = float(str(d.get("netValue", "0")).replace(",", ""))
        out["date"] = dt.datetime.strptime(d.get("date"), "%d-%b-%Y").date().isoformat()
        if "FII" in cat or "FPI" in cat:
            out["fii"] = val
        elif "DII" in cat:
            out["dii"] = val
    return out if "fii" in out else None


def nsdl_sector(n=6):
    """India: net FPI equity investment by sector per fortnight (INR crore), from NSDL's fortnightly report."""
    if MOCK:
        return {"unit": "₹ cr", "labels": [f"F{i + 1}" for i in range(n)], "src": "NSDL fortnightly sector-wise FPI (mock)",
                "rows": [{"name": k, "sector": v, "net": [round(random.uniform(-6000, 6000)) for _ in range(n)]} for k, v in NSDL_MAP.items()]}
    ends = []
    d = TODAY
    while len(ends) < n + 2:
        last = (pd.Timestamp(d) + pd.offsets.MonthEnd(0)).date()
        for e in (last, d.replace(day=15)):
            if e <= TODAY - dt.timedelta(days=3) and e not in ends:
                ends.append(e)
        d = (d.replace(day=1) - dt.timedelta(days=1))
    ends = sorted(ends)[-(n + 2):]
    out = []
    for e in ends:
        names = [e.strftime("%B"), e.strftime("%b"), "Sept" if e.month == 9 else e.strftime("%b")]
        got = None
        for mname in dict.fromkeys(names):
            url = f"https://www.fpi.nsdl.co.in/web/StaticReports/Fortnightly_Sector_wise_FII_Investment_Data/FIIInvestSector_{mname}{e.day:02d}{e.year}.html"
            try:
                tables = pd.read_html(io.StringIO(http_get(url).text))
            except Exception:  # noqa: BLE001
                continue
            for t in tables:
                cols = [" ".join(str(c) for c in (col if isinstance(col, tuple) else (col,))) for col in t.columns]
                eq = [i for i, c in enumerate(cols) if "Net Investment" in c and "Equity" in c]
                if not eq:
                    continue
                vals = {}
                for _, row in t.iterrows():
                    nm = str(row.iloc[1] if str(row.iloc[0]).strip().isdigit() else row.iloc[0]).strip()
                    if nm in NSDL_MAP:
                        try:
                            vals[nm] = float(str(row.iloc[eq[-1]]).replace(",", ""))
                        except ValueError:
                            pass
                if len(vals) >= 12:
                    got = vals
                    break
            if got:
                break
        if got:
            out.append((e, got))
        time.sleep(1)
    if len(out) < 2:
        return None
    out = out[-n:]
    return {"unit": "₹ cr", "labels": [e.strftime("%d %b") for e, _ in out], "src": "NSDL fortnightly sector-wise FPI investment (equity)",
            "rows": [{"name": k, "sector": v, "net": [r(o[1].get(k), 0) for o in out]} for k, v in NSDL_MAP.items()]}


def india_who():
    """Append today's NSE FII/DII figures to flows_history.json and return weekly sums."""
    path = "cache/flows_history.json"
    try:
        hist = json.load(open(path, encoding="utf-8"))
    except Exception:  # noqa: BLE001
        hist = {"in": []}
    try:
        today = nse_fii_dii()
        if today and not any(x["date"] == today["date"] for x in hist["in"]):
            hist["in"].append(today)
    except Exception as e:  # noqa: BLE001
        fail("NSE FII/DII", e)
    hist["in"] = sorted(hist["in"], key=lambda x: x["date"])[-400:]
    if not MOCK:
        json.dump(hist, open(path, "w", encoding="utf-8"), indent=0)
    if MOCK:
        hist = {"in": [{"date": (TODAY - dt.timedelta(days=i)).isoformat(), "fii": random.uniform(-4000, 4000), "dii": random.uniform(-3000, 5000)} for i in range(60)]}
    df = pd.DataFrame(hist["in"])
    if df.empty:
        return None
    df["date"] = pd.to_datetime(df["date"])
    wk = df.set_index("date").resample("W-FRI").sum().tail(8)
    if len(wk) < 2:
        return None
    return {"freq": "week", "unit": "₹ cr", "labels": [d.strftime("%d %b") for d in wk.index], "src": "NSE provisional FII/DII cash-market data, collected daily by this job",
            "delay": "Same day (provisional)", "types": [{"type": "Foreign portfolio investors", "group": "foreign", "net": [r(v, 0) for v in wk["fii"].tolist()]},
                                                         {"type": "Domestic institutions", "group": "domestic", "net": [r(v, 0) for v in wk["dii"].tolist()]}]}


def capex_quarters(ticker):
    """Quarterly capital expenditure in US$ bn, oldest first."""
    if MOCK:
        return {"labels": [f"Q{i + 1}" for i in range(6)], "values": [round(20 + i * 4 + random.uniform(-2, 2), 1) for i in range(6)]}
    import yfinance as yf
    try:
        cf = yf.Ticker(ticker).quarterly_cashflow
        row = [i for i in cf.index if "Capital Expenditure" in str(i)]
        s = cf.loc[row[0]].dropna().sort_index().tail(8)
        return {"labels": [d.strftime("%b %y") for d in s.index], "values": [r(abs(v) / 1e9, 1) for v in s.tolist()]}
    except Exception as e:  # noqa: BLE001
        fail(f"capex {ticker}", e)
        return None



# ---------------------------------------------------------------- smart money
def sec_get(url, ua):
    import requests
    time.sleep(0.25)  # SEC allows up to 10 requests a second
    rr = requests.get(url, headers={"User-Agent": ua, "Accept-Encoding": "gzip, deflate"}, timeout=40)
    rr.raise_for_status()
    return rr


def resolve_cik(name, ua, cache):
    if name in cache:
        return cache[name]
    import re
    import urllib.parse
    url = ("https://www.sec.gov/cgi-bin/browse-edgar?action=getcompany&company=" + urllib.parse.quote(name)
           + "&type=13F-HR&dateb=&owner=include&count=10&output=atom")
    m = re.search(r"<cik>(\d+)</cik>", sec_get(url, ua).text, re.I)
    cik = m.group(1).zfill(10) if m else None
    cache[name] = cik
    return cik


def parse_13f(xml_text):
    """Aggregate an information table by CUSIP: {cusip: {name, value_usd, shares}} (options excluded)."""
    import xml.etree.ElementTree as ET
    root = ET.fromstring(xml_text)
    out = {}
    for el in root.iter():
        if not el.tag.lower().endswith("infotable"):
            continue
        rec = {}
        for ch in el.iter():
            t = ch.tag.split("}")[-1].lower()
            if ch.text and ch.text.strip():
                rec[t] = ch.text.strip()
        if rec.get("putcall"):
            continue
        cu = rec.get("cusip")
        if not cu:
            continue
        o = out.setdefault(cu, {"name": rec.get("nameofissuer", ""), "value": 0.0, "shares": 0.0})
        o["value"] += float(rec.get("value", 0) or 0)
        o["shares"] += float(rec.get("sshprnamt", 0) or 0)
    return out


def recent_13f(cik, ua, n=5):
    """The last n 13F-HR filings: [(report_date, {cusip: ...})], oldest first."""
    sub = sec_get(f"https://data.sec.gov/submissions/CIK{cik}.json", ua).json()
    rec = sub["filings"]["recent"]
    rows = [(rec["reportDate"][i], rec["accessionNumber"][i]) for i in range(len(rec["form"])) if rec["form"][i] == "13F-HR"]
    seen, picked = set(), []
    for rd, acc in sorted(rows, reverse=True):
        if rd in seen:
            continue
        seen.add(rd)
        picked.append((rd, acc))
        if len(picked) >= n:
            break
    out = []
    for rd, acc in sorted(picked):
        base = f"https://www.sec.gov/Archives/edgar/data/{int(cik)}/{acc.replace('-', '')}/"
        items = sec_get(base + "index.json", ua).json()["directory"]["item"]
        xmls = [it["name"] for it in items if it["name"].lower().endswith(".xml") and "primary_doc" not in it["name"].lower()]
        if not xmls:
            continue
        tbl = parse_13f(sec_get(base + xmls[0], ua).text)
        if rd < "2022-12-31":  # values were reported in thousands before 2023
            for v in tbl.values():
                v["value"] *= 1000
        out.append((rd, tbl))
    return out


def figi_map(cusips, cache):
    """CUSIP -> ticker via OpenFIGI (free, no key: 25 requests a minute, 10 ids each). Cached in cusip_map.json."""
    import requests
    todo = [c for c in dict.fromkeys(cusips) if c not in cache]
    for i in range(0, len(todo), 10):
        chunk = todo[i:i + 10]
        try:
            res = requests.post("https://api.openfigi.com/v3/mapping", json=[{"idType": "ID_CUSIP", "idValue": c, "exchCode": "US"} for c in chunk], timeout=40).json()
            for c, rr in zip(chunk, res):
                d = (rr.get("data") or [{}])[0]
                cache[c] = {"tk": d.get("ticker"), "name": d.get("name")}
        except Exception as e:  # noqa: BLE001
            fail("OpenFIGI", e)
        time.sleep(2.6)
    return cache


def quarter_label(d):
    y, m = int(d[:4]), int(d[5:7])
    return f"{y}-Q{(m - 1) // 3 + 1}"


def smart_money_global(sm, known):
    """Top investors' last quarter of 13F moves. known: {TICKER: (sector, country)} from the company universe."""
    if MOCK:
        tks = list(known)[:120]
        res = []
        for gi, g in enumerate(sm["global"]):
            random.seed("g" + g["name"])
            hs = []
            for t in random.sample(tks, min(30, len(tks))):
                act = random.choice(["new", "add", "add", "hold", "trim", "exit"])
                val = round(random.uniform(20, 3000))
                chg = {"new": 100, "add": random.randint(5, 60), "hold": 0, "trim": -random.randint(5, 50), "exit": -100}[act]
                hs.append({"tk": t, "name": "Mock " + t, "sector": known[t][0], "country": known[t][1], "value": 0 if act == "exit" else val, "action": act, "chgPct": chg,
                           "dv": round(-val if act == "exit" else val * chg / (100 + max(chg, 0)))})
            tot = sum(h["value"] for h in hs) or 1
            for h in hs:
                h["pct"] = round(100 * h["value"] / tot, 1)
            res.append({"id": f"g{gi}", "name": g["name"], "type": g["type"], "home": g["home"], "led": g.get("led", ""), "quarter": "2026-Q3", "aumUsdBn": round(tot / 1000, 1),
                        "positions": len(hs), "top10pct": 50, "netFlow": sum(h["dv"] for h in hs), "holdings": hs, "history": [{"q": q, "net": random.randint(-3000, 3000)} for q in ["Q4 25", "Q1 26", "Q2 26", "Q3 26"]]})
        return res
    ua = sm.get("sec_user_agent", "")
    if "example.com" in ua or "@" not in ua:
        fail("13F", "add the SEC_EMAIL secret (your email) first")
        return []
    try:
        cache = json.load(open("cache/cusip_map.json", encoding="utf-8"))
    except Exception:  # noqa: BLE001
        cache = {}
    ciks = cache.setdefault("_cik", {})
    res = []
    for gi, g in enumerate(sm["global"]):
        try:
            cik = (g.get("cik") or "").zfill(10) if g.get("cik") else resolve_cik(g.get("edgar") or g["name"], ua, ciks)
            if not cik:
                fail(f"13F {g['name']}", "not found on EDGAR; add its cik in config.json")
                continue
            fl = recent_13f(cik, ua)
            if len(fl) < 2:
                fail(f"13F {g['name']}", "fewer than two filings")
                continue
            hist = []
            for (d0, a), (d1, b) in zip(fl[:-1], fl[1:]):
                net = 0.0
                for cu in set(a) | set(b):
                    sa, sb = a.get(cu, {}).get("shares", 0), b.get(cu, {}).get("shares", 0)
                    px = (b[cu]["value"] / sb) if sb else (a[cu]["value"] / sa if sa else 0)
                    net += (sb - sa) * px
                hist.append({"q": quarter_label(d1).replace("20", "", 1).replace("-", " "), "net": round(net / 1e6)})
            (dp, prev), (dc, cur) = fl[-2], fl[-1]
            tot = sum(v["value"] for v in cur.values()) or 1
            rows = []
            for cu in set(prev) | set(cur):
                c, p = cur.get(cu), prev.get(cu)
                sc, sp = (c or {}).get("shares", 0), (p or {}).get("shares", 0)
                px = (c["value"] / sc) if c and sc else ((p["value"] / sp) if p and sp else 0)
                act = "new" if not p else "exit" if not c else "add" if sc > sp * 1.02 else "trim" if sc < sp * 0.98 else "hold"
                rows.append({"cusip": cu, "name": (c or p)["name"], "value": (c or {}).get("value", 0), "dv": (sc - sp) * px, "chgPct": 100 if act == "new" else -100 if act == "exit" else (sc / sp - 1) * 100 if sp else 0, "action": act})
            keep = sorted(rows, key=lambda x: -x["value"])[: sm.get("holdings_per_investor", 40)]
            keep += [x for x in sorted(rows, key=lambda x: -abs(x["dv"]))[:20] if x not in keep]
            figi_map([x["cusip"] for x in keep], cache)
            hs = []
            for x in keep:
                m = cache.get(x["cusip"], {})
                tk = m.get("tk")
                sec_c = known.get(tk, (None, None))
                hs.append({"tk": tk, "name": (m.get("name") or x["name"]).title(), "sector": sec_c[0], "country": sec_c[1], "value": round(x["value"] / 1e6), "pct": round(100 * x["value"] / tot, 2),
                           "action": x["action"], "chgPct": r(x["chgPct"], 0), "dv": round(x["dv"] / 1e6)})
            top10 = sum(sorted((v["value"] for v in cur.values()), reverse=True)[:10]) / tot * 100
            res.append({"id": f"g{gi}", "name": g["name"], "type": g["type"], "home": g["home"], "led": g.get("led", ""), "quarter": quarter_label(dc), "aumUsdBn": round(tot / 1e9, 1),
                        "positions": len(cur), "top10pct": round(top10), "netFlow": hist[-1]["net"] if hist else None, "holdings": hs, "history": hist})
            log("  13F", g["name"], quarter_label(dc), len(cur), "positions")
        except Exception as e:  # noqa: BLE001
            fail(f"13F {g['name']}", e)
    json.dump(cache, open("cache/cusip_map.json", "w", encoding="utf-8"))
    return res


def india_deals(sm, known_in):
    """NSE bulk and block deals: appended daily to deals_history.json; last 90 days summarised by investor."""
    path = "cache/deals_history.json"
    try:
        hist = json.load(open(path, encoding="utf-8"))
    except Exception:  # noqa: BLE001
        hist = []
    if MOCK:
        names = sm.get("india_watch", [])[:6] + ["MOCK FUND A", "MOCK FUND B", "MOCK FUND C", "MOCK FUND D"]
        tks = [t[:-3] for t in known_in]
        hist = [{"date": (TODAY - dt.timedelta(days=random.randint(0, 80))).isoformat(), "investor": random.choice(names), "tk": random.choice(tks), "side": random.choice(["Buy", "Sell"]),
                 "qty": random.randint(10000, 900000), "price": random.uniform(100, 3000), "kind": "bulk"} for _ in range(120)]
    else:
        import csv
        import requests
        s = requests.Session()
        s.headers.update({**UA, "Referer": "https://www.nseindia.com/"})
        for kind in ("bulk", "block"):
            try:
                txt = s.get(f"https://nsearchives.nseindia.com/content/equities/{kind}.csv", timeout=40).text
                rows = list(csv.reader(io.StringIO(txt)))
                hdr = [h.strip().lower() for h in rows[0]]
                ix = lambda key: next(i for i, h in enumerate(hdr) if key in h)
                for row in rows[1:]:
                    if len(row) < len(hdr):
                        continue
                    try:
                        d = dt.datetime.strptime(row[ix("date")].strip(), "%d-%b-%Y").date().isoformat()
                    except ValueError:
                        continue  # "NO RECORDS" on days without deals
                    rec = {"date": d, "investor": row[ix("client")].strip().upper(), "tk": row[ix("symbol")].strip(), "side": "Buy" if row[ix("buy")].strip().upper().startswith("B") else "Sell",
                           "qty": float(row[ix("quantity")].replace(",", "")), "price": float(row[ix("price")].replace(",", "")), "kind": kind}
                    if rec not in hist:
                        hist.append(rec)
            except Exception as e:  # noqa: BLE001
                fail(f"NSE {kind} deals", e)
        cut = (TODAY - dt.timedelta(days=400)).isoformat()
        hist = [h for h in hist if h["date"] >= cut]
        json.dump(hist, open(path, "w", encoding="utf-8"))
    cut90 = (TODAY - dt.timedelta(days=90)).isoformat()
    recent = [h for h in hist if h["date"] >= cut90]
    if not recent:
        return None
    watch = [w.upper() for w in sm.get("india_watch", [])]
    by = {}
    moves = []
    for h in sorted(recent, key=lambda x: x["date"], reverse=True):
        val = h["qty"] * h["price"] / 1e7  # INR crore
        b = by.setdefault(h["investor"], {"name": h["investor"].title(), "type": "", "buy": 0.0, "sell": 0.0, "stocks": [], "watch": any(w in h["investor"] for w in watch)})
        b["buy" if h["side"] == "Buy" else "sell"] += val
        if h["tk"] not in b["stocks"]:
            b["stocks"].append(h["tk"])
        k = h["tk"] + ".NS"
        moves.append({"date": h["date"], "investor": h["investor"].title(), "side": h["side"], "tk": h["tk"], "name": h["tk"], "key": k if k in known_in else None,
                      "sector": known_in.get(k, (None,))[0], "value": round(val, 1)})
    top = sorted(by.values(), key=lambda x: -(x["buy"] + x["sell"]))[:10]
    for t in top:
        t["net"] = round(t["buy"] - t["sell"], 1)
        t["buy"], t["sell"] = round(t["buy"], 1), round(t["sell"], 1)
    return {"unit": "₹ cr", "src": "NSE bulk and block deals, collected daily by this job", "note": "Deals of 0.5%+ of a company in a day", "top": top, "moves": moves[:200]}


def japan_large_holdings(sm):
    """EDINET large-holding (5%+) reports filed in the last 30 days, counted by filer. Direction is not parsed yet."""
    key = sm.get("edinet_key", "")
    if MOCK:
        names = ["MOCK FILER " + c for c in "ABCDEFGHIJ"]
        moves = [{"date": (TODAY - dt.timedelta(days=random.randint(0, 29))).isoformat(), "investor": random.choice(names), "side": "Filed", "tk": "", "name": "Mock target", "key": None, "sector": None, "value": None} for _ in range(40)]
    else:
        if not key:
            return None
        import requests
        moves = []
        for i in range(30):
            d = (TODAY - dt.timedelta(days=i)).isoformat()
            try:
                js = requests.get("https://api.edinet-fsa.go.jp/api/v2/documents.json", params={"date": d, "type": 2, "Subscription-Key": key}, timeout=40).json()
                for doc in js.get("results", []) or []:
                    desc = doc.get("docDescription") or ""
                    if "大量保有" in desc or "変更報告" in desc:
                        moves.append({"date": d, "investor": doc.get("filerName") or "", "side": "Filed", "tk": "", "name": desc[:40], "key": None, "sector": None, "value": None})
            except Exception as e:  # noqa: BLE001
                fail(f"EDINET {d}", e)
            time.sleep(0.5)
    if not moves:
        return None
    cnt = {}
    for mv in moves:
        cnt[mv["investor"]] = cnt.get(mv["investor"], 0) + 1
    top = [{"name": n, "type": "", "buy": c, "sell": 0, "net": c, "stocks": []} for n, c in sorted(cnt.items(), key=lambda x: -x[1])[:10]]
    return {"unit": "filings", "src": "EDINET large-holding reports (5%+), last 30 days", "note": "Counts filings; buy or sell direction is not read yet", "top": top, "moves": sorted(moves, key=lambda x: x["date"], reverse=True)[:100]}


# ---------------------------------------------------------------- mock prices
def mock_prices(tickers):
    idx = pd.bdate_range(end=TODAY, periods=N)
    out = {}
    for t in tickers:
        random.seed(t)
        p, rows = 100.0, []
        for _ in idx:
            o = p * (1 + random.gauss(0, 0.003))
            p *= 1 + random.gauss(0.0003, 0.012)
            rows.append((o, max(o, p) * (1 + abs(random.gauss(0, 0.004))), min(o, p) * (1 - abs(random.gauss(0, 0.004))), p, random.randint(10000, 900000)))
        out[t] = pd.DataFrame(rows, index=idx, columns=["Open", "High", "Low", "Close", "Volume"])
    return out


# ---------------------------------------------------------------- helpers
def aligned(df, idx, col="Close"):
    if df is None:
        return None
    s = df[col].copy()
    s.index = pd.to_datetime(s.index).tz_localize(None).normalize()
    s = s[~s.index.duplicated(keep="last")].reindex(idx).ffill()
    vals = [r(v, 4) for v in s.tolist()]
    return vals if sum(v is not None for v in vals) > 30 else None


def ohlc_tail(df, idx, n=260):
    """Open, high and low for the last n trading days, aligned to the same dates as the closes."""
    if df is None or not all(c in df.columns for c in ("Open", "High", "Low")):
        return None
    out = {}
    for col, key in (("Open", "o"), ("High", "h"), ("Low", "l")):
        s = df[col].copy()
        s.index = pd.to_datetime(s.index).tz_localize(None).normalize()
        s = s[~s.index.duplicated(keep="last")].reindex(idx)
        out[key] = [r(v, 4) for v in s.tolist()[-n:]]
    return out


def monthly_flows(shares, price_df, months=8):
    """Net ETF creations (+) / redemptions (-) per month in US$ m = change in shares x month-end price.
    The first month is measured from the first recorded day, so flows appear as soon as there are two records."""
    if shares is None or price_df is None or len(shares) < 2:
        return None
    try:
        shares = shares.sort_index()
        sh = shares.resample("ME").last().dropna()
        base = pd.Series([shares.iloc[0]], index=[sh.index[0] - pd.offsets.MonthEnd(1)])
        sh = pd.concat([base, sh])
        px = price_df["Close"].copy()
        px.index = pd.to_datetime(px.index).tz_localize(None)
        px = px.resample("ME").last().reindex(sh.index).ffill()
        flow = (sh.diff() * px / 1e6).dropna().tail(months)
        vals = [r(v, 1) for v in flow.tolist()]
        if not any(v is not None for v in vals):
            return None
        return [None] * (months - len(vals)) + vals
    except Exception as e:  # noqa: BLE001
        fail("flows", e)
        return None


def fund_size(ticker):
    """Today's fund size from Yahoo's quote page: shares outstanding, total assets and NAV."""
    if MOCK:
        random.seed(f"fs{ticker}{TODAY}")
        return {"shares": 1e8 * (1 + random.uniform(-0.02, 0.03)), "aum": None, "nav": None}
    import yfinance as yf
    try:
        i = yf.Ticker(ticker).info or {}
    except Exception as e:  # noqa: BLE001
        fail(f"fund size {ticker}", e)
        return None
    so, ta = i.get("sharesOutstanding") or i.get("impliedSharesOutstanding"), i.get("totalAssets")
    nav = i.get("navPrice") or i.get("regularMarketPreviousClose") or i.get("previousClose")
    if not so and not ta:
        fail(f"fund size {ticker}", "Yahoo gave neither shares outstanding nor total assets")
        return None
    return {"shares": so, "aum": ta, "nav": nav}


def recorded_shares(rec):
    """Share count series from the daily records: reported shares when available, else total assets / NAV."""
    days = sorted((rec or {}).items())
    for pick in (lambda v: v.get("shares"), lambda v: v["aum"] / v["nav"] if v.get("aum") and v.get("nav") else None):
        rows = [(pd.Timestamp(d), pick(v)) for d, v in days]
        rows = [x for x in rows if x[1]]
        if len(rows) >= 2:
            return pd.Series([x[1] for x in rows], index=[x[0] for x in rows])
    return None


SUFFIX_MARKET = {".NS": "India", ".BO": "India", ".T": "Japan", ".TW": "Taiwan", ".TWO": "Taiwan", ".KS": "South Korea", ".KQ": "South Korea",
                 ".L": "United Kingdom", ".DE": "Germany", ".PA": "France", ".MI": "Italy", ".HK": "Hong Kong", ".AX": "Australia", ".TO": "Canada",
                 ".SS": "China", ".SZ": "China", ".SI": "Singapore", ".JK": "Indonesia", ".JO": "South Africa", ".IS": "Turkey", ".SA": "Brazil",
                 ".MX": "Mexico", ".SR": "Saudi Arabia", ".AE": "UAE", ".AD": "UAE", ".VN": "Vietnam", ".SW": "Switzerland", ".CO": "Denmark", ".AS": "Netherlands"}


def market_of(t):
    t = str(t)
    for k in sorted(SUFFIX_MARKET, key=len, reverse=True):
        if t.endswith(k):
            return SUFFIX_MARKET[k]
    return "United States"


def chg(vals, n):
    v = [x for x in (vals or []) if x is not None]
    return v[-1] / v[-1 - n] - 1 if len(v) > n and v[-1 - n] else None


# ---------------------------------------------------------------- build


# ---------------------------------------------------------------- additions for the production jobs
MOCK_IND = [("Technology", "Semiconductors"), ("Technology", "Software - Application"), ("Technology", "Software - Infrastructure"), ("Technology", "Information Technology Services"),
            ("Financial Services", "Banks - Diversified"), ("Financial Services", "Banks - Regional"), ("Financial Services", "Insurance - Life"), ("Financial Services", "Credit Services"),
            ("Healthcare", "Drug Manufacturers - General"), ("Healthcare", "Biotechnology"), ("Healthcare", "Medical Devices"), ("Healthcare", "Diagnostics & Research"),
            ("Industrials", "Aerospace & Defense"), ("Industrials", "Electrical Equipment & Parts"), ("Industrials", "Engineering & Construction"), ("Industrials", "Specialty Industrial Machinery"),
            ("Energy", "Oil & Gas Integrated"), ("Energy", "Oil & Gas E&P"), ("Energy", "Oil & Gas Midstream"), ("Basic Materials", "Steel"), ("Basic Materials", "Building Materials"),
            ("Basic Materials", "Gold"), ("Basic Materials", "Specialty Chemicals"), ("Consumer Cyclical", "Auto Manufacturers"), ("Consumer Cyclical", "Internet Retail"),
            ("Consumer Defensive", "Packaged Foods"), ("Consumer Defensive", "Household & Personal Products"), ("Utilities", "Utilities - Regulated Electric"),
            ("Utilities", "Utilities - Renewable"), ("Real Estate", "Real Estate - Development"), ("Real Estate", "REIT - Specialty"), ("Communication Services", "Telecom Services"),
            ("Communication Services", "Internet Content & Information")]

# Yahoo screener region code and the ticker suffixes that count as the home listing, per market id
REGION = {"in": ("in", [".NS"]), "vn": ("vn", [".VN"]), "kr": ("kr", [".KS", ".KQ"]), "tw": ("tw", [".TW", ".TWO"]), "us": ("us", [""]), "jp": ("jp", [".T"]),
          "sa": ("sa", [".SR"]), "mx": ("mx", [".MX"]), "ae": ("ae", [".AE", ".AD"]), "br": ("br", [".SA"]), "de": ("de", [".DE"]), "uk": ("gb", [".L"]),
          "fr": ("fr", [".PA"]), "au": ("au", [".AX"]), "ca": ("ca", [".TO"]), "sg": ("sg", [".SI"]), "id": ("id", [".JK"]), "za": ("za", [".JO"]),
          "hk": ("hk", [".HK"]), "cn": ("cn", [".SS", ".SZ"]), "tr": ("tr", [".IS"])}
US_EXCH = {"NMS", "NYQ", "NGM", "NCM", "ASE", "PCX", "BTS"}


def screen_market(mid, n):
    """Largest n companies of a market by market value, from Yahoo's screener."""
    region, sufs = REGION.get(mid, (None, None))
    if not region:
        return []
    if MOCK:
        random.seed("uni" + mid)
        s = sufs[0]
        return [{"tk": f"M{mid.upper()}{i:03d}{s}", "name": f"Mock {mid.upper()} {i}", "mcap": round(random.uniform(1, 500), 1)} for i in range(n)]
    import yfinance as yf
    from yfinance import EquityQuery
    out, seen = [], set()
    for off in range(0, n * 2 + 250, 250):
        try:
            q = EquityQuery("eq", ["region", region])
            res = yf.screen(q, offset=off, size=250, sortField="intradaymarketcap", sortAsc=False)
        except Exception as e:  # noqa: BLE001
            fail(f"screener {mid}", e)
            break
        quotes = (res or {}).get("quotes", [])
        if not quotes:
            break
        for qt in quotes:
            sym = qt.get("symbol", "")
            if qt.get("quoteType", "EQUITY") != "EQUITY":
                continue
            if mid == "us":
                if "." in sym or (qt.get("exchange") and qt.get("exchange") not in US_EXCH):
                    continue
            elif not any(sym.endswith(sf) for sf in sufs):
                continue
            base = sym.split(".")[0]
            if base in seen:
                continue
            seen.add(base)
            out.append({"tk": sym, "name": qt.get("shortName") or qt.get("longName") or sym, "mcap": r((qt.get("marketCap") or 0) / 1e9, 1)})
            if len(out) >= n:
                return out
        time.sleep(1.5)
    return out


def sig(v, digits=4):
    """Round to a number of significant digits, to keep data.json small."""
    if v is None:
        return None
    try:
        v = float(v)
    except (TypeError, ValueError):
        return None
    if v == 0 or math.isnan(v) or math.isinf(v):
        return 0 if v == 0 else None
    nd = digits - 1 - int(math.floor(math.log10(abs(v))))
    out = round(v, nd)
    return int(out) if nd <= 0 else out


def quarters_back(n=8):
    """The last n complete calendar quarters, oldest first, as (start, end) dates."""
    q_end = (pd.Timestamp(TODAY) - pd.offsets.QuarterEnd(1)).date()
    out = []
    for _ in range(n):
        q_start = dt.date(q_end.year, ((q_end.month - 1) // 3) * 3 + 1, 1)
        out.append((q_start, q_end))
        q_end = q_start - dt.timedelta(days=1)
    return list(reversed(out))


def count_pubmed(term, a, b):
    import requests
    js = requests.get("https://eutils.ncbi.nlm.nih.gov/entrez/eutils/esearch.fcgi", params={"db": "pubmed", "term": term, "datetype": "pdat",
                      "mindate": a.strftime("%Y/%m/%d"), "maxdate": b.strftime("%Y/%m/%d"), "retmax": 0, "retmode": "json"}, headers=UA, timeout=40).json()
    time.sleep(0.4)
    return int(js["esearchresult"]["count"])


def count_arxiv(term, a, b):
    import re
    import requests
    q = f'all:"{term}" AND submittedDate:[{a.strftime("%Y%m%d")}0000 TO {b.strftime("%Y%m%d")}2359]'
    txt = requests.get("https://export.arxiv.org/api/query", params={"search_query": q, "max_results": 0}, headers=UA, timeout=40).text
    time.sleep(3.1)  # arXiv asks for one request every 3 seconds
    m = re.search(r"<opensearch:totalResults[^>]*>(\d+)<", txt)
    return int(m.group(1)) if m else 0


def count_trials(term, a, b):
    import requests
    js = requests.get("https://clinicaltrials.gov/api/v2/studies", params={"query.term": term, "filter.advanced": f"AREA[StudyFirstPostDate]RANGE[{a.isoformat()},{b.isoformat()}]",
                      "countTotal": "true", "pageSize": 1}, headers=UA, timeout=40).json()
    time.sleep(0.3)
    return int(js.get("totalCount", 0))


def count_patents(term, a, b, key):
    import requests
    q = {"_and": [{"_text_phrase": {"patent_abstract": term}}, {"_gte": {"patent_date": a.isoformat()}}, {"_lte": {"patent_date": b.isoformat()}}]}
    js = requests.post("https://search.patentsview.org/api/v1/patent/", json={"q": q, "f": ["patent_id"], "o": {"size": 1}},
                       headers={"X-Api-Key": key, "Content-Type": "application/json"}, timeout=40).json()
    time.sleep(1.5)  # 45 requests a minute
    return int(js.get("total_hits", 0))


def count_filings(term, a, b, ua):
    import requests
    js = requests.get("https://efts.sec.gov/LATEST/search-index", params={"q": f'"{term}"', "dateRange": "custom", "startdt": a.isoformat(), "enddt": b.isoformat(),
                      "forms": "10-K,10-Q,8-K,20-F,6-K"}, headers={"User-Agent": ua}, timeout=40).json()
    time.sleep(0.3)
    return int(((js.get("hits") or {}).get("total") or {}).get("value", 0))


def discovery_signals(themes, patents_key, sec_ua):
    """Per theme: 8 quarters of research papers, clinical trials, patents, company-filing mentions and news volume for its keywords."""
    qs = quarters_back(8)
    out = {}
    for th in themes:
        kws = [k for k in th.get("keywords", []) if k][:3]
        if not kws:
            continue
        log("  discovery", th["name"])
        if MOCK:
            random.seed("disc" + th["id"])
            g = lambda base: [int(base * (1 + random.uniform(-0.1, 0.4) * i / 7)) for i in range(8)]
            out[th["id"]] = {"papers": g(100), "trials": g(20) if th.get("trials") else None, "patents": g(40), "filings": g(25), "news": g(150), "keywords": kws}
            continue
        rec = {"keywords": kws}
        for name, fn, ok_ in (("papers", lambda k, a, b: count_pubmed(k, a, b) + (count_arxiv(k, a, b) if k == kws[0] else 0), True),
                              ("trials", count_trials, bool(th.get("trials"))),
                              ("patents", lambda k, a, b: count_patents(k, a, b, patents_key), bool(patents_key)),
                              ("filings", lambda k, a, b: count_filings(k, a, b, sec_ua), bool(sec_ua))):
            if not ok_:
                rec[name] = None
                continue
            try:
                rec[name] = [sum(fn(k, a, b) for k in kws) for a, b in qs]
            except Exception as e:  # noqa: BLE001
                fail(f"discovery {name} {th['id']}", e)
                rec[name] = None
        try:
            m = get_gdelt_months(" OR ".join(f'"{k}"' for k in kws), months=24)
            rec["news"] = [round(sum(m[i:i + 3]), 1) for i in range(0, 24, 3)] if m and len(m) >= 24 else None
        except Exception as e:  # noqa: BLE001
            fail(f"discovery news {th['id']}", e)
            rec["news"] = None
        out[th["id"]] = rec
    return out


# asset-class ETFs: id -> (label, [(part name, [tickers])])
ASSET_ETFS = {
    "cash": ("Cash and T-bill funds", [("T-bill ETFs", ["SGOV", "BIL", "USFR"])]),
    "govS": ("Short-term government bonds", [("US short-term Treasuries", ["SHY", "VGSH", "SCHO"])]),
    "govL": ("Long-term government bonds", [("US long-term Treasuries", ["TLT", "VGLT"]), ("US intermediate Treasuries", ["IEF"])]),
    "ig": ("Investment-grade corporate bonds", [("US investment grade", ["LQD", "VCIT"])]),
    "hy": ("High-yield and EM bonds", [("US high yield", ["HYG", "JNK"]), ("Emerging-market debt", ["EMB"])]),
    "energy": ("Energy commodities", [("Crude oil", ["USO", "BNO"]), ("Natural gas", ["UNG"])]),
    "ind": ("Industrial metals", [("Copper", ["CPER"]), ("Base metals basket", ["DBB"])])}
METALS = [("gold", "Gold", "GC=F", ["GLD", "IAU"]), ("silver", "Silver", "SI=F", ["SLV"]), ("platinum", "Platinum", "PL=F", ["PPLT"]), ("palladium", "Palladium", "PA=F", ["PALL"])]
