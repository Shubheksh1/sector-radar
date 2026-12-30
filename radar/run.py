"""Sector Radar jobs.

Usage:  python radar/run.py <part> [<part> ...]      (from the repository root)
Parts:
  universe   weekly    largest companies in each market (Yahoo screener) + your hand-picked lists
  companies  weekly    fundamentals, health, analyst data, industry, headlines for every company
  weekly     weekly    Japan investor types and cross-border flows, India FPI by sector, EDINET,
                       sector and theme news, discovery radar
  quarterly  quarterly 13F smart-money moves
  daily      daily     India FII/DII and deals, FRED macro, market news
  build      always    downloads prices, assembles site/data.json, writes the run report
Set RADAR_MOCK=1 (or add --mock) to test offline with generated data.
Every source is optional: a failure is logged in the run report and the rest carries on.
"""
import datetime as dt
import gzip
import json
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import lib  # noqa: E402
from lib import CFG, MOCK, N, ORDER, TODAY, YSECT, aligned, chg, fail, log, market_of, monthly_flows, ohlc_tail, r, sig  # noqa: E402

import pandas as pd  # noqa: E402

CACHE, SITE, OUT = "cache", "site", "out"
for d in (CACHE, SITE, OUT):
    os.makedirs(d, exist_ok=True)

EMAIL = os.environ.get("SEC_EMAIL", "").strip()
SEC_UA = f"SectorRadar personal research {EMAIL}" if "@" in EMAIL else ""
if not SEC_UA:
    ua0 = (CFG.get("smart_money") or {}).get("sec_user_agent", "")
    SEC_UA = ua0 if "@" in ua0 and "example.com" not in ua0 else ""
EDINET_KEY = os.environ.get("EDINET_KEY", "").strip() or (CFG.get("smart_money") or {}).get("edinet_key", "")
PATENTS_KEY = os.environ.get("PATENTS_KEY", "").strip()
EXCLUDE = {x.strip().upper() for x in CFG.get("exclude", []) if x.strip()}


def load(name, default=None):
    try:
        with open(f"{CACHE}/{name}.json", encoding="utf-8") as f:
            return json.load(f)
    except Exception:  # noqa: BLE001
        return default


def save(name, obj):
    with open(f"{CACHE}/{name}.json", "w", encoding="utf-8") as f:
        json.dump(obj, f, separators=(",", ":"), ensure_ascii=False)


STATUS = load("status", {}) or {}


def record(part, started, extra=None):
    errs = list(lib.ERRORS)
    lib.ERRORS.clear()
    STATUS[part] = {"ran": dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%d %H:%M UTC"), "minutes": round((time.time() - started) / 60, 1),
                    "skipped": len(errs), "errors": errs[:60], **(extra or {})}
    save("status", STATUS)
    log(f"== {part}: {len(errs)} skipped items, {STATUS[part]['minutes']} min")


def all_themes():
    return CFG.get("themes_chains", []) + CFG.get("watch", [])


def theme_tickers():
    chains = CFG.get("themes_chains", [])
    return list(dict.fromkeys([t for ch in chains for L in ch.get("layers", []) for t in L.get("cos", [])]))


# ---------------------------------------------------------------- parts
GD = {"ok": None}


def news_feed(q, market=None):
    """GDELT when it answers; Google News when GDELT is unavailable (it often blocks GitHub's servers)."""
    if GD["ok"] is not False and (CFG.get("news") or {}).get("gdelt_feeds", True):
        f = lib.gdelt_feed(q)
        if f.get("articles") or f.get("days"):
            GD["ok"] = True
            return f
        if GD["ok"] is None:
            GD["ok"] = False
            log("GDELT gave no data: using Google News for news feeds in this run")
    return lib.gnews_feed(q, market)


def news_months(q):
    return lib.get_gdelt_months(q) if GD["ok"] is not False else None


def merge_days(old, new):
    """Per day keep the larger count: a later search sees a day more completely."""
    out = dict(old or {})
    for d, v in (new or {}).items():
        if d not in out or v[0] >= out[d][0]:
            out[d] = v
    return out


def trim_days(h, keep=120):
    cut = (TODAY - dt.timedelta(days=keep)).isoformat()
    return {d: v for d, v in (h or {}).items() if d >= cut}


def part_themenews():
    """Daily news volume and tone per theme keyword, and which theme companies the headlines name."""
    t0 = time.time()
    comp = load("companies", {}) or {}
    tn = load("theme_news", {}) or {}
    aliases = CFG.get("news_aliases", {})
    cut7 = (TODAY - dt.timedelta(days=7)).isoformat()
    for k in ("kw", "articles", "cos", "capped"):
        tn.setdefault(k, {})
    for th in all_themes():
        tid = th["id"]
        kws = list(dict.fromkeys(th.get("keywords") or [th["name"]]))[:8]
        cos = list(dict.fromkeys([t for L in th.get("layers", []) for t in L.get("cos", [])] + th.get("cos", [])))
        pats = {t: lib.name_patterns((comp.get(t) or {}).get("name") or t, aliases.get(t)) for t in cos}
        names = [lib.clean_name((comp.get(t) or {}).get("name") or t) for t in cos][:8] or [th.get("name", tid)]
        hist = tn["kw"].setdefault(tid, {})
        arts = {a["title"]: a for a in (tn["articles"].get(tid) or []) if a.get("date", "") >= cut7}
        capped = []
        for kw in kws:
            items = lib.gnews_search(f'"{kw}"', days=2 if hist.get(kw) else 7, mock_names=names)
            if len(items) >= 100:
                capped.append(kw)
            hist[kw] = trim_days(merge_days(hist.get(kw), lib.daily_counts(items)))
            for a in items:
                x = arts.setdefault(a["title"], dict(a, kws=[]))
                if kw not in x["kws"]:
                    x["kws"].append(kw)
        for kw in [k for k in hist if k not in kws]:
            hist.pop(kw)
        per = {}
        for a in arts.values():
            a["cos"] = [t for t, ps in pats.items() if any(p.search(a["title"]) for p in ps)]
            for t in a["cos"]:
                per.setdefault(t, {}).setdefault(a["date"], 0)
                per[t][a["date"]] += 1
        cm = tn["cos"].setdefault(tid, {})
        for t in cos:
            cm[t] = trim_days(merge_days(cm.get(t), {d: [n] for d, n in (per.get(t) or {}).items()}))
        tn["articles"][tid] = sorted(arts.values(), key=lambda a: a.get("date", ""), reverse=True)[:250]
        tn["capped"][tid] = capped
    keep = {th["id"] for th in all_themes()}
    for k in ("kw", "articles", "cos", "capped"):
        tn[k] = {t: v for t, v in tn[k].items() if t in keep}
    save("theme_news", tn)
    record("themes", t0, {"themes": len(keep)})


def part_sentiment():
    """Daily headline sentiment for theme companies and the largest companies in each market."""
    t0 = time.time()
    comp, uni = load("companies", {}) or {}, load("universe", {}) or {}
    cs = load("company_sent", {}) or {}
    top = int((CFG.get("news") or {}).get("sentiment_top", 10))
    cut30 = (TODAY - dt.timedelta(days=30)).isoformat()
    tks = [t for t in dict.fromkeys(theme_tickers() + [x["tk"] for v in uni.values() for x in v[:top]]) if t.upper() not in EXCLUDE]
    aliases = CFG.get("news_aliases", {})
    done = 0
    for tk in tks:
        nm = (comp.get(tk) or {}).get("name")
        if not nm:
            continue
        q = " OR ".join(f'"{x}"' for x in [lib.clean_name(nm)] + list(aliases.get(tk) or []))
        rec = cs.setdefault(tk, {"d": {}, "h": []})
        items = lib.gnews_search(q, days=2 if rec["d"] else 7, market=market_of(tk), mock_names=[lib.clean_name(nm)])
        rec["d"] = trim_days(merge_days(rec["d"], lib.daily_counts(items)))
        heads = {a["title"]: a for a in rec["h"] + items if a.get("date", "") >= cut30}
        rec["h"] = sorted(heads.values(), key=lambda a: a.get("date", ""), reverse=True)[:8]
        done += 1
    cs = {t: v for t, v in cs.items() if t in set(tks)}
    save("company_sent", cs)
    record("sentiment", t0, {"companies": done})


def part_orderbooks():
    """Weekly: order backlog (remaining performance obligations) for US-listed companies from SEC filings."""
    t0 = time.time()
    uni = load("universe", {}) or {}
    tks = [t for t in dict.fromkeys([x["tk"] for x in uni.get("us", [])] + theme_tickers()) if "." not in t and t.upper() not in EXCLUDE]
    found = lib.sec_backlogs(tks, SEC_UA)
    old = load("orderbooks", {}) or {}
    old.update(found)
    save("orderbooks", old)
    record("orderbooks", t0, {"checked": len(tks), "withBacklog": len(found)})


def part_inorders():
    """Daily: new orders and contracts announced on NSE (India). The first run backfills 13 weeks."""
    t0 = time.time()
    hist = load("in_orders", []) or []
    seen = {(h["tk"], h["date"], h["text"][:80]) for h in hist}
    end = TODAY
    start = TODAY - dt.timedelta(days=3 if hist else 91)
    while start <= end:
        stop = min(end, start + dt.timedelta(days=6))
        for h in lib.nse_order_wins(start, stop):
            k = (h["tk"], h["date"], h["text"][:80])
            if k not in seen:
                seen.add(k)
                hist.append(h)
        start = stop + dt.timedelta(days=1)
        time.sleep(2)
    cut = (TODAY - dt.timedelta(days=400)).isoformat()
    hist = sorted([h for h in hist if h["date"] >= cut], key=lambda h: h["date"], reverse=True)
    save("in_orders", hist)
    record("inorders", t0, {"announcements": len(hist), "withAmount": sum(1 for h in hist if h.get("cr"))})


OB = {}


def order_health(tk, info):
    """Company health plus order book: your config entry first, then SEC backlog (US), plus NSE order wins (India)."""
    if not OB:
        OB["sec"] = load("orderbooks", {}) or {}
        by = {}
        for h in load("in_orders", []) or []:
            by.setdefault(h["tk"], []).append(h)
        OB["in"] = by
    hl = dict(info.get("health") or {})
    rev = hl.get("revenue")
    man = (CFG.get("order_books") or {}).get(tk)
    sec_ = OB["sec"].get(tk)
    if man and man.get("value"):
        hl.update({"obval": man["value"], "obasof": man.get("asOf"), "obsrc": "Your config.json: " + (man.get("source") or "results presentation")})
        if man.get("revenue") or rev:
            hl["obcover"] = round(man["value"] / (man.get("revenue") or rev), 2)
    elif sec_ and sec_.get("value"):
        hl.update({"obval": sec_["value"], "obcur": sec_.get("currency"), "obasof": sec_.get("asOf"), "obyoy": sec_.get("yoy"), "obsrc": sec_.get("src"),
                   "obhist": sec_.get("hist")})
        if rev and (sec_.get("currency") or "USD") == (info.get("currency") or "USD"):
            hl["obcover"] = round(sec_["value"] / rev, 2)
    wins = OB["in"].get(tk)
    if wins:
        cut90, cut365 = (TODAY - dt.timedelta(days=90)).isoformat(), (TODAY - dt.timedelta(days=365)).isoformat()
        y = [w for w in wins if w["date"] >= cut365]
        q = [w for w in y if w["date"] >= cut90]
        cr = sum(w.get("cr") or 0 for w in y)
        hl["orders"] = {"n90": len(q), "cr90": round(sum(w.get("cr") or 0 for w in q), 1), "n365": len(y), "cr365": round(cr, 1),
                        "priced": sum(1 for w in y if w.get("cr")), "since": min(w["date"] for w in wins),
                        "last": [{k: w.get(k) for k in ("date", "text", "cr", "url")} for w in wins[:6]]}
        if rev and cr and (info.get("currency") or "INR") == "INR":
            hl["orders"]["toRev"] = round(cr * 1e7 / rev, 2)
    return hl


def part_universe():
    t0 = time.time()
    sizes = CFG.get("universe_size", {"default": 30})
    prev = load("universe", {}) or {}
    uni = {}
    for m in CFG["markets"]:
        n = int(sizes.get(m["id"], sizes.get("default", 30)) or 0)
        lst = lib.screen_market(m["id"], n) if n else []
        if not lst and prev.get(m["id"]):
            fail(f"universe {m['id']}", "screener returned nothing; kept last week's list")
            lst = prev[m["id"]]
        have = {x["tk"] for x in lst}
        u = CFG.get("universe", {}).get(m["id"])
        if u:
            for lst2 in u.get("sectors", {}).values():
                for t in lst2:
                    tk = t + u.get("suffix", "")
                    if tk not in have:
                        lst.append({"tk": tk, "name": t, "mcap": None, "hand": True})
                        have.add(tk)
        uni[m["id"]] = [x for x in lst if x["tk"].upper() not in EXCLUDE and x["tk"].split(".")[0].upper() not in EXCLUDE]
        log(f"  {m['name']}: {len(uni[m['id']])} companies")
    save("universe", uni)
    record("universe", t0, {"companies": sum(len(v) for v in uni.values())})


def company_record(tk, d, prev):
    i = d.get("info") or {}
    if not i.get("shortName") and not i.get("longName") and prev:
        return prev  # Yahoo returned nothing this time: keep last week's record
    rc = d.get("rec") or {}
    tot = sum(rc.values()) if rc else 0
    hl = dict(d.get("health") or {})
    fcf = hl.pop("_fcf", None)
    if fcf is not None and i.get("marketCap"):
        hl["fcfy"] = round(fcf / i["marketCap"] * 100, 2)
    ob = CFG.get("order_books", {}).get(tk)
    if ob and ob.get("value") and (ob.get("revenue") or hl.get("revenue")):
        hl["obcover"] = round(ob["value"] / (ob.get("revenue") or hl["revenue"]), 2)
    news = d.get("news") or []
    for a in news:
        a["score"] = lib.headline_score(a.get("title", ""))
    return {"name": i.get("shortName") or i.get("longName") or tk, "sector": YSECT.get(i.get("sector") or ""), "industry": i.get("industry") or "",
            "currency": i.get("currency"), "mcapLocal": i.get("marketCap"), "pe": r(i.get("trailingPE"), 1),
            "roe": r((i.get("returnOnEquity") or 0) * 100, 1) if i.get("returnOnEquity") is not None else None,
            "de": r((i.get("debtToEquity") or 0) / 100, 2) if i.get("debtToEquity") is not None else None,
            "epsg": r(i.get("earningsGrowth"), 3), "divy": r(i.get("trailingAnnualDividendYield"), 4),
            "rating": r(6 - i["recommendationMean"], 1) if i.get("recommendationMean") else None,
            "buyPct": r((rc.get("strongBuy", 0) + rc.get("buy", 0)) / tot, 2) if tot else None,
            "target": i.get("targetMeanPrice"), "instHeld": r(i.get("heldPercentInstitutions"), 3), "insider": d.get("insider"),
            "summary": (i.get("longBusinessSummary") or "")[:600] or None, "health": hl, "news": news[:8], "updated": TODAY.isoformat()}


def part_companies():
    t0 = time.time()
    uni = load("universe")
    if not uni:
        part_universe()
        uni = load("universe", {})
    comp = load("companies", {}) or {}
    tks = [x["tk"] for v in uni.values() for x in v] + theme_tickers()
    tks = list(dict.fromkeys(tks))
    log(f"Companies: {len(tks)}")
    week = TODAY.isocalendar()[1]
    for k, tk in enumerate(tks):
        if k % 50 == 0:
            log(f"  {k}/{len(tks)}")
        prev = comp.get(tk)
        # financial statements change quarterly: refresh half the companies each week, and any company without them
        stmts = not prev or not prev.get("health") or (sum(map(ord, tk)) + week) % 2 == 0
        try:
            rec = company_record(tk, lib.get_company(tk, statements=stmts), prev)
            if not stmts and prev and prev.get("health"):
                rec["health"] = prev["health"]
            comp[tk] = rec
        except Exception as e:  # noqa: BLE001
            fail(f"company {tk}", e)
    # Google News headlines for the companies people look at most: theme companies + the largest per market
    top = int((CFG.get("news") or {}).get("company_rss_top", 25))
    if (CFG.get("news") or {}).get("company_rss", True):
        pick = theme_tickers() + [x["tk"] for v in uni.values() for x in v[:top]]
        for tk in dict.fromkeys(pick):
            c = comp.get(tk)
            if not c:
                continue
            seen = {a["title"] for a in c.get("news", [])}
            extra = [a for a in lib.company_headlines(c["name"], market_of(tk)) if a["title"] not in seen]
            c["news"] = sorted(c.get("news", []) + extra, key=lambda a: a.get("date") or "", reverse=True)[:12]
    capex = {}
    for ch in CFG.get("themes_chains", []):
        for t, _nm in (ch.get("driver") or {}).get("spenders", []):
            q = lib.capex_quarters(t)
            if q:
                capex[t] = q
    comp["_capex"] = capex or comp.get("_capex", {})
    keep = set(tks) | {"_capex"}
    comp = {k: v for k, v in comp.items() if k in keep}
    save("companies", comp)
    record("companies", t0, {"companies": len(comp) - 1, "classified": sum(1 for k, v in comp.items() if k != "_capex" and v.get("sector"))})


def part_weekly():
    t0 = time.time()
    wk = load("weekly", {}) or {}
    fs = CFG.get("flow_sources", {})
    if fs.get("jpx_weekly", True):
        try:
            wk["jpWho"] = lib.jpx_weekly() or wk.get("jpWho")
        except Exception as e:  # noqa: BLE001
            fail("JPX weekly", e)
    if fs.get("mof_weekly", True):
        try:
            wk["jpX"] = lib.mof_weekly() or wk.get("jpX")
        except Exception as e:  # noqa: BLE001
            fail("MOF weekly", e)
    if fs.get("nsdl_sector", True):
        try:
            wk["inSector"] = lib.nsdl_sector() or wk.get("inSector")
        except Exception as e:  # noqa: BLE001
            fail("NSDL sector", e)
    sm = dict(CFG.get("smart_money") or {})
    sm["edinet_key"] = EDINET_KEY
    try:
        wk["jpLocal"] = lib.japan_large_holdings(sm) or wk.get("jpLocal")
    except Exception as e:  # noqa: BLE001
        fail("EDINET", e)
    comp = load("companies", {}) or {}
    uni = load("universe", {}) or {}
    news_cfg = CFG.get("news") or {}
    sec_news = {}
    if True:
        terms = CFG.get("sector_news_terms", {})
        for m in CFG["markets"]:
            if m["id"] not in news_cfg.get("sector_feed_markets", ["us", "in", "jp"]):
                continue
            secs = {(comp.get(x["tk"]) or {}).get("sector") for x in uni.get(m["id"], [])}
            for sec in ORDER:
                if sec not in secs:
                    continue
                q = f'"{m["name"]}" "{terms.get(sec, sec)}"'
                sec_news[f"{m['id']}|{sec}"] = {"feed": news_feed(q, m["name"]), "months": news_months(q)}
    wk["sectorNews"] = sec_news or wk.get("sectorNews", {})
    lay = {}
    for ch in CFG.get("themes_chains", []):
        for L in ch.get("layers", []):
            if L.get("news"):
                lay[f"{ch['id']}|{L['id']}"] = news_months(L["news"])
    wk["layerNews"] = lay or wk.get("layerNews", {})
    save("weekly", wk)
    themes = [{**t, "trials": t.get("trials", False)} for t in all_themes()]
    disc = lib.discovery_signals(themes, PATENTS_KEY, SEC_UA)
    old = load("discovery", {}) or {}
    old.update({k: v for k, v in disc.items() if v})
    save("discovery", old)
    record("weekly", t0)
    part_orderbooks()


def part_quarterly():
    t0 = time.time()
    comp = load("companies", {}) or {}
    known = {k: (v.get("sector"), market_of(k)) for k, v in comp.items() if k != "_capex"}
    sm = dict(CFG.get("smart_money") or {})
    sm["sec_user_agent"] = SEC_UA
    g = lib.smart_money_global(sm, {k: v for k, v in known.items() if "." not in k})
    q = load("quarterly", {}) or {}
    if g:
        q["global"] = g
    save("quarterly", q)
    record("quarterly", t0, {"investors": len(g)})


def part_daily():
    t0 = time.time()
    dl = load("daily", {}) or {}
    fs = CFG.get("flow_sources", {})
    if fs.get("nse_fii_dii", True):
        try:
            dl["inWho"] = lib.india_who() or dl.get("inWho")
        except Exception as e:  # noqa: BLE001
            fail("India FII/DII", e)
    comp = load("companies", {}) or {}
    known_in = {k: (v.get("sector"), "India") for k, v in comp.items() if k.endswith(".NS")}
    try:
        dl["inDeals"] = lib.india_deals(CFG.get("smart_money") or {}, known_in) or dl.get("inDeals")
    except Exception as e:  # noqa: BLE001
        fail("India deals", e)
    dl["fred"] = {sid: lib.get_fred(sid) or (dl.get("fred") or {}).get(sid) for sid in ("DGS10", "DTWEXBGS", "DCOILBRENTEU")}
    mn = {}
    for m in CFG["markets"]:
        q = m.get("news_query") or f'"{m["name"]}" (stocks OR economy OR market)'
        mn[m["id"]] = {"feed": news_feed(q, m["name"]), "months": news_months(q) or ((dl.get("marketNews") or {}).get(m["id"]) or {}).get("months")}
    dl["marketNews"] = mn or dl.get("marketNews", {})
    save("daily", dl)
    record("daily", t0)
    part_themenews()
    part_sentiment()
    part_inorders()


# ---------------------------------------------------------------- build
def compact(vals, digits=4):
    return [sig(v, digits) for v in vals] if vals else vals


def part_build():
    t0 = time.time()
    if not load("universe"):
        log("No company list yet: building it first (this first run takes longer).")
        part_universe()
        part_companies()
    uni, comp = load("universe", {}), load("companies", {})
    wk, q, dl, disc = load("weekly", {}) or {}, load("quarterly", {}) or {}, load("daily", {}) or {}, load("discovery", {}) or {}
    mk = CFG["markets"]
    us_etfs = (CFG.get("universe", {}).get("us") or {}).get("sector_etfs", {})
    chains_cfg = CFG.get("themes_chains", [])
    theme_etfs = [e for ch in chains_cfg for e in ch.get("etfs", [])]
    asset_tk = [t for _, parts in lib.ASSET_ETFS.values() for _, ts in parts for t in ts]
    metal_tk = [m[2] for m in lib.METALS] + [t for m in lib.METALS for t in m[3]]
    fx_tickers = sorted({f"{m['currency']}=X" for m in mk if m.get("currency")} | {"KRW=X", "TWD=X", "JPY=X", "INR=X", "EUR=X", "GBP=X"})
    cos = [tk for v in uni.values() for tk in (x["tk"] for x in v) if (comp.get(tk) or {}).get("sector")] + theme_tickers()
    tickers = list(dict.fromkeys([CFG["world_proxy"]] + [m["proxy"] for m in mk] + fx_tickers + list(us_etfs.values()) + theme_etfs + asset_tk + metal_tk + cos))
    log(f"Downloading prices for {len(tickers)} tickers")
    P = lib.get_prices(tickers)
    if CFG["world_proxy"] not in P:
        raise SystemExit("World index has no prices; stopping so the published data stays as it was.")
    idx = pd.to_datetime(P[CFG["world_proxy"]].index).tz_localize(None).normalize()
    idx = idx[~idx.duplicated()][-N:]
    fxv = {t: aligned(P.get(t), idx) for t in fx_tickers}

    def usd_rate(cur):
        if not cur or cur == "USD":
            return 1.0
        v = [x for x in (fxv.get(f"{cur}=X") or []) if x]
        return v[-1] if v else None

    shares_cache = {}
    fund_hist = load("fund_history", {}) or {}
    flow_src = {"Yahoo share history": 0, "daily records": 0, "none yet": 0}

    def flows_of(t):
        if t not in shares_cache:
            sz = lib.fund_size(t)
            if sz:
                fund_hist.setdefault(t, {})[TODAY.isoformat()] = sz
            f = monthly_flows(lib.get_shares(t), P.get(t))
            if f:
                flow_src["Yahoo share history"] += 1
            else:
                f = monthly_flows(lib.recorded_shares(fund_hist.get(t)), P.get(t))
                flow_src["daily records" if f else "none yet"] += 1
            shares_cache[t] = f
        return shares_cache[t]

    built = {}

    def co_rec(tk, market=None):
        if tk in built:
            return built[tk]
        c = aligned(P.get(tk), idx)
        info = comp.get(tk) or {}
        if not c or not info:
            return None
        v = aligned(P.get(tk), idx, "Volume")
        rate = usd_rate(info.get("currency")) or 1.0
        last20 = [a * b for a, b in zip(c[-20:], (v or [0] * 20)[-20:]) if a and b]
        tgt = info.get("target")
        rec = {"tk": tk.split(".")[0] if "." in tk else tk, "yfTicker": tk, "name": info.get("name") or tk, "sub": info.get("industry") or "",
               "close": compact(c), "vol": [sig((x or 0) / 1000, 3) for x in v] if v else None,
               "advUsd": r(sum(last20) / len(last20) / rate / 1e6, 2) if last20 else None,
               "mcap": r((info.get("mcapLocal") or 0) / rate / 1e9, 1) if info.get("mcapLocal") else None,
               "pe": info.get("pe"), "roe": info.get("roe"), "de": info.get("de"), "epsg": info.get("epsg"), "divy": info.get("divy"),
               "street": {"rating": info.get("rating"), "buyPct": info.get("buyPct"), "upside": r(tgt / c[-1] - 1, 3) if tgt and c[-1] else None,
                          "inst": None, "instHeld": info.get("instHeld"), "insider": info.get("insider")},
               "health": order_health(tk, info), "news": info.get("news") or [], "summary": info.get("summary")}
        if market:
            rec["market"] = market
        built[tk] = rec
        return rec

    events = CFG.get("policy_events", [])
    month_ends = pd.date_range(end=pd.Timestamp(TODAY) + pd.offsets.MonthEnd(0), periods=8, freq="ME")

    def policy_counts(mid, sec=None):
        return [sum(1 for e in events if e.get("market") == mid and (sec is None or e.get("sector") == sec)
                    and (me - pd.offsets.MonthBegin(1)).date() <= dt.date.fromisoformat(e["date"]) <= me.date()) for me in month_ends]

    markets = []
    mnews = dl.get("marketNews", {})
    for m in mk:
        px = P.get(m["proxy"])
        close = aligned(px, idx)
        if not close:
            fail(f"market {m['name']}", "no prices for its ETF")
            continue
        fx = fxv.get(f"{m['currency']}=X") if m.get("currency") else None
        fx3m = -chg(fx, 63) if fx and chg(fx, 63) is not None else (0.0 if not m.get("currency") else None)
        o = ohlc_tail(px, idx)
        rec = {"id": m["id"], "name": m["name"], "proxy": m["proxy"], "close": compact(close), "ohlc": {k: compact(v) for k, v in o.items()} if o else None,
               "flows": flows_of(m["proxy"]), "fx3m": r(fx3m), "news": (mnews.get(m["id"]) or {}).get("months"),
               "newsFeed": (mnews.get(m["id"]) or {}).get("feed"), "sectors": []}
        if m["id"] == "jp":
            rec["tier"] = "B"
            rec["who"], rec["xborder"] = wk.get("jpWho"), wk.get("jpX")
        if m["id"] == "in":
            rec["tier"] = "A"
            rec["who"], rec["sectorObs"] = dl.get("inWho"), wk.get("inSector")
        groups = {}
        for x in uni.get(m["id"], []):
            sec = (comp.get(x["tk"]) or {}).get("sector")
            if sec:
                groups.setdefault(sec, []).append(x["tk"])
        for sec in ORDER:
            cs = [c for c in (co_rec(tk) for tk in groups.get(sec, [])) if c]
            if not cs:
                continue
            etf = us_etfs.get(sec) if m["id"] == "us" else None
            sn = (wk.get("sectorNews") or {}).get(f"{m['id']}|{sec}") or {}
            rec["sectors"].append({"id": str(ORDER.index(sec)), "name": sec, "subs": [],
                                   "close": compact(aligned(P.get(etf), idx)) if etf else None, "flows": flows_of(etf) if etf else None,
                                   "earn": None, "policy": policy_counts(m["id"], sec), "news": sn.get("months"), "newsFeed": sn.get("feed"),
                                   "investors": None, "companies": cs})
        markets.append(rec)
        log(f"  {m['name']}: {sum(len(s['companies']) for s in rec['sectors'])} companies in {len(rec['sectors'])} sectors")

    chains = []
    for ch in chains_cfg:
        layers = []
        for L in ch.get("layers", []):
            cs = [c for c in (co_rec(t, market_of(t)) for t in L.get("cos", [])) if c]
            cs = [dict(c, market=market_of(c["yfTicker"])) for c in cs]
            layers.append({"id": L["id"], "name": L["name"], "why": L.get("why", ""), "companies": cs, "news": (wk.get("layerNews") or {}).get(f"{ch['id']}|{L['id']}")})
        spend = [{"tk": t, "name": nm, **comp["_capex"][t]} for t, nm in (ch.get("driver") or {}).get("spenders", []) if t in (comp.get("_capex") or {})]
        ef = None
        for e in ch.get("etfs", []):
            f = flows_of(e)
            if f:
                ef = f if ef is None else [round((a or 0) + (b or 0), 1) for a, b in zip(ef[-len(f):], f[-len(ef):])]
        chains.append({"id": ch["id"], "name": ch["name"], "parent": ch.get("parent"), "keywords": ch.get("keywords", []), "thesis": ch.get("thesis", ""),
                       "etfs": ch.get("etfs", []), "etfFlows": ef, "driver": {"label": (ch.get("driver") or {}).get("label", ""), "unit": "US$bn", "spenders": spend},
                       "guidance": CFG.get("capex_guidance", []) if ch["id"] == "ai" else [], "layers": layers})

    # asset classes and precious metals
    def last3(f):
        v = [x for x in (f or [])[-3:] if x is not None]
        return sum(v) if v else None

    classes = {}
    for cid, (label, parts) in lib.ASSET_ETFS.items():
        prt, tot_f = [], None
        for pname, ts in parts:
            pf, pr = None, []
            for t in ts:
                f = last3(flows_of(t))
                if f is not None:
                    pf = (pf or 0.0) + f / 1000
                c = aligned(P.get(t), idx)
                if c and chg(c, 63) is not None:
                    pr.append(chg(c, 63))
            prt.append({"name": pname, "flow": r(pf, 2), "ret3m": r(sum(pr) / len(pr), 4) if pr else None, "src": f"{', '.join(ts)} creations and redemptions (observed)"})
            if pf is not None:
                tot_f = (tot_f or 0.0) + pf
        rets = [p["ret3m"] for p in prt if p["ret3m"] is not None]
        classes[cid] = {"flow": r(tot_f, 2), "aum": None, "ret3m": r(sum(rets) / len(rets), 4) if rets else None, "parts": prt}
    metals = []
    for mid, name, fut, etfs in lib.METALS:
        c = aligned(P.get(fut), idx)
        if not c:
            continue
        fl = None
        for e in etfs:
            f = flows_of(e)
            if f:
                fl = f if fl is None else [round((a or 0) + (b or 0), 1) for a, b in zip(fl[-len(f):], f[-len(fl):])]
        metals.append({"id": mid, "name": name, "tk": fut, "etf": ", ".join(etfs), "close": compact(c), "flows": fl, "cb": None})
    gf = [last3(mt["flows"]) for mt in metals if last3(mt["flows"]) is not None]
    classes["gold"] = {"flow": r(sum(gf) / 1000, 2) if gf else None, "aum": None,
                       "ret3m": r(chg(metals[0]["close"], 63), 4) if metals else None, "parts": []}

    # smart money
    known = {c["yfTicker"]: c for c in built.values()}
    g = q.get("global") or []
    for inv in g:
        for hd in inv.get("holdings", []):
            if hd.get("tk") in known:
                hd["key"] = hd["tk"]
    local = {}
    if dl.get("inDeals"):
        local["in"] = dl["inDeals"]
    if wk.get("jpLocal"):
        local["jp"] = wk["jpLocal"]
    us = [x for x in g if x.get("home") == "United States"]
    if us:
        local["us"] = {"unit": "US$m", "src": "SEC 13F filings of the US-based investors tracked",
                       "top": [{"name": x["name"], "type": x["type"], "buy": sum(h["dv"] for h in x["holdings"] if h["dv"] > 0), "sell": -sum(h["dv"] for h in x["holdings"] if h["dv"] < 0),
                                "net": x.get("netFlow"), "stocks": [h["name"] for h in sorted(x["holdings"], key=lambda h: -abs(h["dv"]))[:3]]} for x in us][:10],
                       "moves": [{"date": x["quarter"], "investor": x["name"], "side": "Buy" if h["dv"] > 0 else "Sell", "tk": h.get("tk"), "name": h["name"], "key": h.get("key"),
                                  "sector": h.get("sector"), "value": abs(h["dv"])} for x in us for h in x["holdings"] if h["action"] != "hold"][:200]}
    investors = {"quarter": max((x["quarter"] for x in g), default=None), "asOf": (STATUS.get("quarterly") or {}).get("ran", "")[:10], "global": g, "local": local} if (g or local) else None

    macro = []
    for sid, label, fmt in [("DGS10", "US 10-yr yield", "{:.2f}%"), ("DTWEXBGS", "US dollar (broad index)", "{:.1f}"), ("DCOILBRENTEU", "Brent crude", "${:.1f}")]:
        rows = (dl.get("fred") or {}).get(sid)
        if rows:
            last, first = rows[-1], rows[max(0, len(rows) - 64)]
            ch_ = last["value"] - first["value"] if sid == "DGS10" else last["value"] / first["value"] - 1
            macro.append({"label": label, "value": fmt.format(last["value"]), "change": f"{ch_:+.2f} pts over 3 months" if sid == "DGS10" else f"{ch_ * 100:+.1f}% over 3 months",
                          "asOf": str(last["date"])[:10], "src": "FRED, St. Louis Fed"})
    if metals:
        gc = metals[0]["close"]
        macro.append({"label": "Gold", "value": f"${gc[-1]:,.0f} /oz", "change": f"{chg(gc, 63) * 100:+.1f}% over 3 months" if chg(gc, 63) is not None else "",
                      "asOf": idx[-1].date().isoformat(), "src": "Yahoo Finance (COMEX futures)"})

    errors = [f"{p}: {e}" for p, s in STATUS.items() for e in s.get("errors", [])] + list(lib.ERRORS)
    # theme news and company sentiment
    tn, csd = load("theme_news", {}) or {}, load("company_sent", {}) or {}
    cut60 = (TODAY - dt.timedelta(days=60)).isoformat()

    def rows(h, n=3):
        return [[d] + list(v)[:n - 1] for d, v in sorted((h or {}).items()) if d >= cut60]
    theme_news = {}
    for th in all_themes():
        tid = th["id"]
        if tid not in (tn.get("kw") or {}):
            continue
        theme_news[tid] = {"kw": {k: rows(v) for k, v in tn["kw"][tid].items()}, "capped": (tn.get("capped") or {}).get(tid, []),
                           "cos": {t: rows(v, 2) for t, v in ((tn.get("cos") or {}).get(tid) or {}).items() if v},
                           "articles": [{k: a.get(k) for k in ("date", "title", "src", "url", "score", "kws", "cos")} for a in (tn.get("articles") or {}).get(tid, [])[:30]]}
    names = {t: (comp.get(t) or {}).get("name") or t for t in csd}
    sentiment = {t: {"name": names[t], "market": market_of(t), "d": rows(v.get("d")), "h": (v.get("h") or [])[:5]} for t, v in csd.items() if v.get("d")}
    out = {"schema": 2, "dates": [d.date().isoformat() for d in idx], "asOf": idx[-1].date().isoformat(), "generated": dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%MZ"),
           "macro": macro, "themes": CFG.get("themes", []), "world": {"close": compact(aligned(P[CFG["world_proxy"]], idx))}, "markets": markets, "chains": chains,
           "watch": CFG.get("watch", []), "discovery": disc, "assets": {"period": "3M", "classes": classes}, "metals": metals, "investors": investors,
           "themeNews": theme_news, "sentiment": sentiment, "newsSource": "gdelt" if GD["ok"] else "google",
           "notes": {"errors": errors[:200], "errorCount": len(errors)}}
    with open(f"{SITE}/data.json", "w", encoding="utf-8") as f:
        json.dump(out, f, separators=(",", ":"), ensure_ascii=False)
    size = os.path.getsize(f"{SITE}/data.json") / 1e6
    cutoff = (TODAY - dt.timedelta(days=400)).isoformat()
    save("fund_history", {t: {d: v for d, v in rec.items() if d >= cutoff} for t, rec in fund_hist.items()})
    since = min((d for rec in fund_hist.values() for d in rec), default=None)
    record("build", t0, {"companies": len(built), "markets": len(markets), "sizeMB": round(size, 1), "asOf": out["asOf"],
                         "fundFlows": flow_src, "fundRecordsSince": since})
    write_site(out)
    write_snapshot(out)
    log(f"Wrote site/data.json ({size:.1f} MB): {len(markets)} markets, {len(built)} companies")


def write_site(out):
    import shutil
    shutil.copy("index.html", f"{SITE}/index.html")
    open(f"{SITE}/robots.txt", "w").write("User-agent: *\nDisallow: /\n")
    open(f"{SITE}/.nojekyll", "w").write("")
    rows = []
    for part in ("universe", "companies", "weekly", "quarterly", "daily", "build"):
        s = STATUS.get(part)
        if not s:
            rows.append(f"<tr><td>{part}</td><td colspan='4'>Not run yet</td></tr>")
            continue
        errs = "".join(f"<li>{e.replace('<', '&lt;')}</li>" for e in s.get("errors", [])[:40])
        extra = ", ".join(f"{k}: {v}" for k, v in s.items() if k not in ("ran", "minutes", "skipped", "errors"))
        rows.append(f"<tr><td><b>{part}</b></td><td>{s['ran']}</td><td>{s['minutes']} min</td><td>{s['skipped']}</td><td>{extra}</td></tr>"
                    + (f"<tr><td></td><td colspan='4'><details><summary>Skipped items</summary><ul>{errs}</ul></details></td></tr>" if errs else ""))
    html = ("<!doctype html><html><head><meta charset='utf-8'><meta name='robots' content='noindex'><meta name='viewport' content='width=device-width,initial-scale=1'>"
            "<title>Sector Radar run report</title><style>body{font:14px system-ui;margin:24px;max-width:1000px}td,th{padding:6px 8px;border-bottom:1px solid #ddd;text-align:left;vertical-align:top}</style></head><body>"
            f"<h1>Run report</h1><p>Data as of <b>{out['asOf']}</b>, built {out['generated']}. <a href='./'>Open Sector Radar</a></p>"
            "<table><tr><th>Job part</th><th>Last run</th><th>Time</th><th>Skipped</th><th>Details</th></tr>" + "".join(rows) + "</table>"
            "<p>A few skipped items each run are normal (a ticker with no data that day). Many, or a part that keeps failing, usually means a source changed: send the skipped list to Claude.</p></body></html>")
    open(f"{SITE}/status.html", "w", encoding="utf-8").write(html)


def write_snapshot(out):
    """A slim daily copy without price histories, to build history for fundamentals, flows and smart money."""
    def strip(o):
        if isinstance(o, dict):
            return {k: strip(v) for k, v in o.items() if k not in ("close", "vol", "ohlc", "dates", "feed", "newsFeed", "summary")}
        if isinstance(o, list):
            return [strip(v) for v in o]
        return o
    slim = strip(out)
    slim["lastClose"] = {c["yfTicker"]: c["close"][-1] for m in out["markets"] for s in m["sectors"] for c in s["companies"] if c.get("close")}
    path = f"{OUT}/snapshot-{out['asOf']}.json.gz"
    with gzip.open(path, "wt", encoding="utf-8") as f:
        json.dump(slim, f, separators=(",", ":"))
    log(f"Snapshot: {path}")


PARTS = {"universe": part_universe, "companies": part_companies, "weekly": part_weekly, "quarterly": part_quarterly, "daily": part_daily, "build": part_build}

if __name__ == "__main__":
    want = [a for a in sys.argv[1:] if not a.startswith("--")]
    bad = [a for a in want if a not in PARTS]
    if not want or bad:
        raise SystemExit(__doc__)
    log(f"Sector Radar jobs {want} on {TODAY}{' (mock)' if MOCK else ''}")
    for p in want:
        try:
            PARTS[p]()
        except SystemExit:
            raise
        except Exception as e:  # noqa: BLE001
            fail(f"part {p}", repr(e))
            record(p, time.time())
            if p == "build":
                raise
