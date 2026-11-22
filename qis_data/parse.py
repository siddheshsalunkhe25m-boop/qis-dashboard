"""Parsers for Screener company pages, schedule JSON and chart JSON.

All parsers return plain dicts ("facts") in tidy long format:
  statement, parent, line_item, period_label, period_end, fiscal_year,
  period_type, period_months, basis, value, unit, source
"""
from __future__ import annotations

import calendar
import re
from collections import Counter
from datetime import date

from bs4 import BeautifulSoup

from . import config

MONTHS = {m: i for i, m in enumerate(calendar.month_abbr) if m}
PERIOD_RE = re.compile(r"^([A-Z][a-z]{2})\s+(\d{4})(?:\s+(\d{1,2})m)?$")
ANNUAL_SECTIONS = ("profit-loss", "balance-sheet", "cash-flow", "ratios")
SKIP_ROWS = {"Raw PDF"}


# ----------------------------------------------------------------- helpers
def parse_number(s):
    """'1,23,456' -> 123456.0 ; '-1,205' -> -1205.0 ; '12%' -> 12.0 ; '₹49 Cr' -> 49.0"""
    if s is None:
        return None
    if isinstance(s, (int, float)):
        return float(s)
    t = (str(s).replace("₹", "").replace("Cr.", "").replace("Cr", "")
         .replace(",", "").replace("%", "").replace("\xa0", " ").strip())
    if t in ("", "-", "--", "NA", "N/A"):
        return None
    try:
        return float(t)
    except ValueError:
        return None


def clean_label(s: str) -> str:
    s = (s or "").replace("\xa0", " ")
    s = re.sub(r"\s+", " ", s).strip()
    return s[:-1].strip() if s.endswith("+") else s


def parse_period(label: str):
    """'Mar 2025 (S)' -> dict(label='Mar 2025', end=date(2025,3,31), months=None, standalone=True)."""
    raw = re.sub(r"\s+", " ", label or "").strip()
    standalone = "(S)" in raw
    lab = raw.replace("(S)", "").strip()
    if lab.upper() == "TTM":
        return {"label": "TTM", "end": None, "months": 12, "standalone": standalone, "month": None}
    m = PERIOD_RE.match(lab)
    if not m:
        return None
    mon, yr = MONTHS.get(m.group(1)), int(m.group(2))
    if mon is None:
        return None
    end = date(yr, mon, calendar.monthrange(yr, mon)[1])
    months = int(m.group(3)) if m.group(3) else None
    return {"label": lab, "end": end, "months": months, "standalone": standalone, "month": mon}


def unit_for(statement: str, line_item: str) -> str:
    li = line_item.strip()
    if statement == "shareholding":
        return "count" if li.startswith("No. of") else "pct"
    if li.endswith("%") or "growth" in li.lower():   # "Sales growth" rows are shown as 8%
        return "pct"
    if statement == "ratios" and ("Days" in li or li == "Cash Conversion Cycle"):
        return "days"
    if li.startswith("EPS"):
        return "inr_per_share"
    if li == "CFO/EBITDA":          # displayed as "110%"
        return "pct"
    return "inr_cr"


def classify_periods(periods, statement):
    """Assign period_type and fiscal_year to the parsed header periods of one table."""
    if statement == "quarters":
        for p in periods:
            p["type"], p["fy"] = "quarter", None
        return periods, None
    # year-end month = most common month among the 6 most recent dated columns (ties -> most
    # recent), so a company that moved from a Dec to a Mar year-end is read on its current basis
    months = [p["month"] for p in periods if p and p["month"]]
    recent = months[-6:]
    cnt = Counter(recent)
    ye = max(cnt, key=lambda m: (cnt[m], max(i for i, x in enumerate(recent) if x == m))) if recent else None
    for p in periods:
        if p is None:
            continue
        if p["label"] == "TTM":
            p["type"], p["fy"] = "ttm", None
        elif p["month"] == ye:
            p["type"] = "annual"
            p["fy"] = p["end"].year
        else:  # e.g. balance-sheet half-year column "Sep 2026" for a March company
            p["type"] = "interim"
            p["fy"] = p["end"].year + (1 if ye and p["month"] > ye else 0)
    return periods, ye


def _fact(statement, parent, line_item, p, value, unit, source, basis_default):
    return {
        "statement": statement,
        "parent": parent or "",
        "line_item": line_item,
        "period_label": p["label"],
        "period_end": p["end"].isoformat() if p["end"] else None,
        "fiscal_year": p.get("fy"),
        "period_type": p.get("type"),
        "period_months": p.get("months") or (3 if p.get("type") == "quarter" else
                                            12 if p.get("type") in ("annual", "ttm") else None),
        "basis": "standalone" if p["standalone"] else basis_default,
        "value": value,
        "unit": unit,
        "source": source,
    }


# ----------------------------------------------------------------- page
SCHEDULE_ONCLICK = re.compile(r"showSchedule\(\s*['\"](.+?)['\"]\s*,\s*['\"](.+?)['\"]")


def parse_table(table, statement, basis_default):
    """Parse one Screener data table into facts + header periods."""
    heads = [th.get_text(" ", strip=True) for th in table.select("thead th")]
    periods = [parse_period(h) for h in heads[1:]]
    periods, ye = classify_periods(periods, statement)
    facts, expandable = [], []
    for tr in table.select("tbody tr"):
        tds = tr.find_all("td", recursive=False)
        if not tds:
            continue
        btn = tds[0].find("button")
        if btn is not None:
            label = clean_label(btn.get_text(" ", strip=True))
            m = SCHEDULE_ONCLICK.search(btn.get("onclick") or "")
            if m:
                expandable.append((m.group(1), m.group(2)))
        else:
            strings = list(tds[0].stripped_strings)
            label = clean_label(strings[0]) if strings else ""
        if not label or label in SKIP_ROWS:
            continue
        unit = unit_for(statement, label)
        for p, td in zip(periods, tds[1:]):
            if p is None:
                continue
            v = parse_number(td.get_text(" ", strip=True))
            if v is None:
                continue
            facts.append(_fact(statement, "", label, p, v, unit, "page", basis_default))
    return facts, periods, ye, expandable


def parse_top_ratios(soup):
    out = []
    for li in soup.select("#top-ratios li"):
        name_el = li.select_one(".name")
        if not name_el:
            continue
        name = clean_label(name_el.get_text(" ", strip=True))
        val_el = li.select_one(".value")
        vtext = val_el.get_text(" ", strip=True) if val_el else ""
        nums = [parse_number(n.get_text()) for n in li.select(".number")]
        unit = "inr_cr" if "Cr" in vtext else "pct" if "%" in vtext else "inr" if "₹" in vtext else "x"
        if any(n is None for n in nums):      # blank on the page (e.g. price feed missing)
            continue
        if name == "High / Low" and len(nums) == 2:
            out += [("52w High", nums[0], "inr"), ("52w Low", nums[1], "inr")]
        elif nums and nums[0] is not None:
            out.append((name, nums[0], unit))
    return out


def parse_company_page(html: str):
    """Returns dict with company meta, facts, schedule parents to fetch, layout."""
    soup = BeautifulSoup(html, "lxml")
    ci = soup.select_one("#company-info")
    if ci is None:
        raise ValueError("unexpected page: #company-info not found (blocked, login wall or layout change)")
    meta = {
        "screener_id": ci.get("data-company-id"),
        "warehouse_id": ci.get("data-warehouse-id"),
        "page_consolidated_flag": (ci.get("data-consolidated") or "").lower() == "true",
        "company_name": (soup.select_one("h1").get_text(" ", strip=True) if soup.select_one("h1") else None),
    }
    basis_default = "consolidated" if meta["page_consolidated_flag"] else "standalone"
    facts, expandable, period_map, year_end = [], [], {}, {}
    for sec in ("profit-loss", "balance-sheet", "cash-flow", "ratios", "quarters"):
        node = soup.find(id=sec)
        table = node.find("table") if node else None
        if table is None:
            continue
        f, periods, ye, exp = parse_table(table, sec, basis_default)
        facts += f
        expandable += [e for e in exp if e[1] == sec]
        period_map[sec] = {p["label"]: p for p in periods if p}
        year_end[sec] = ye
    # shareholding: two tables (quarterly / yearly)
    shp = soup.find(id="shareholding")
    if shp:
        for div_id, ptype in (("quarterly-shp", "quarter"), ("yearly-shp", "annual")):
            div = shp.find(id=div_id)
            table = div.find("table") if div else None
            if table is None:
                continue
            # yearly table's last column is the latest quarter -> classified 'interim'
            f, _, _, _ = parse_table(table, "shareholding", basis_default)
            for x in f:
                if ptype == "quarter":
                    x["period_type"], x["fiscal_year"], x["period_months"] = "quarter", None, 3
                x["basis"] = None  # shareholding is not a consolidation concept
                x["parent"] = "quarterly" if ptype == "quarter" else "yearly"
            facts += f
    # layout detection: lender layout has "Financing Profit" on the P&L
    pl_items = {f["line_item"] for f in facts if f["statement"] == "profit-loss"}
    bs_items = {f["line_item"] for f in facts if f["statement"] == "balance-sheet"}
    layout = "lender" if ("Financing Profit" in pl_items or "Deposits" in bs_items) else "standard"
    annual_pl = [p for p in period_map.get("profit-loss", {}).values() if p["type"] == "annual"]
    meta.update({
        "layout": layout,
        "year_end_month": year_end.get("profit-loss"),
        "n_annual_years": len(annual_pl),
        "first_fy": min((p["fy"] for p in annual_pl), default=None),
        "last_fy": max((p["fy"] for p in annual_pl), default=None),
        "latest_basis": ("standalone" if annual_pl and max(annual_pl, key=lambda p: p["end"])["standalone"]
                         else basis_default) if annual_pl else None,
    })
    top = parse_top_ratios(soup)
    # schedule parents to fetch (allow-list x what the page offers)
    wanted = []
    for parent, sec in expandable:
        if parent in config.SCHEDULE_PARENTS.get(sec, []) and (parent, sec) not in wanted:
            wanted.append((parent, sec))
    return {"meta": meta, "facts": facts, "top_ratios": top, "schedules": wanted,
            "period_map": period_map, "basis_default": basis_default}


# ----------------------------------------------------------------- schedules
TOOLTIP_KEY = "tooltips"


def schedule_children(js: dict):
    """Yield (child_name, values_by_period, tooltips, expandable) from a schedule JSON."""
    for child, vals in (js or {}).items():
        if not isinstance(vals, dict):
            continue
        tips = vals.get(TOOLTIP_KEY) if isinstance(vals.get(TOOLTIP_KEY), dict) else {}
        expandable = bool(vals.get("isExpandable"))
        periods = {k: v for k, v in vals.items()
                   if isinstance(k, str) and (k == "TTM" or PERIOD_RE.match(k.replace("(S)", "").strip()))}
        yield child, periods, tips, expandable


def parse_schedule(js: dict, section: str, parent: str, period_map: dict, basis_default: str):
    """Facts from one schedule JSON. Period types/bases are taken from the page header."""
    facts, nested = [], []
    pm = period_map.get(section, {})
    for child, vals, tips, expandable in schedule_children(js):
        if expandable:
            nested.append(child)
        for lab, raw in vals.items():
            p = pm.get(lab.replace("(S)", "").strip())
            if p is None:
                p = parse_period(lab)
                if p is None:
                    continue
                classify_periods([p], section)
            v = parse_number(raw)
            if child.endswith("%"):
                if v is not None:
                    facts.append(_fact(section, parent, child, p, v, "pct", "schedule", basis_default))
                tv = parse_number(tips.get(lab)) if tips else None
                if tv is not None:  # rupee amount behind the % (Expenses splits)
                    facts.append(_fact(section, parent, child[:-1].strip(), p, tv, "inr_cr",
                                       "schedule", basis_default))
            elif v is not None:
                facts.append(_fact(section, parent, child, p, v, unit_for(section, child),
                                   "schedule", basis_default))
    return facts, nested


# ----------------------------------------------------------------- chart
def parse_chart(js: dict):
    """Screener chart JSON -> list of (date, metric, value). Volume rows also carry delivery %."""
    rows = []
    for ds in (js or {}).get("datasets", []):
        metric = ds.get("metric") or ds.get("label")
        for pt in ds.get("values", []):
            if not pt or len(pt) < 2:
                continue
            v = parse_number(pt[1])
            if v is None:
                continue
            rows.append((pt[0], metric, v))
            if metric == "Volume" and len(pt) > 2 and isinstance(pt[2], dict) and "delivery" in pt[2]:
                d = parse_number(pt[2]["delivery"])
                if d is not None:
                    rows.append((pt[0], "Delivery %", d))
    return rows
