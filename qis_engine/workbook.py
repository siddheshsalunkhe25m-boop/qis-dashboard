"""Write the QIS calculation workbook: every number is a live Excel formula that
traces back to a Screener line item.

Sheets
  README      how to read the workbook, colour legend, formula definitions
  Config      weights / thresholds as named cells (edit to re-score), Altman sector map
  Companies   snapshot inputs per company (market cap, price, page URL)
  Inputs      company × FY panel of Screener line items (blue = source values)
  Sources     for each company × input: Screener statement / parent / line item / URL / fetch time
  Annual      annual ratios and rolling 3-yr windows (formulas on Inputs)
  REM         Roychowdhury discretionary-expense regression data (formulas on Inputs)
  REM_Coef    LINEST coefficients per sector group (live)
  Scores      Level, Trajectory, Re-rating Gap, Gate, QIS, class (formulas)
  Session_Tests  course worked examples recomputed with the same formulas
"""
from __future__ import annotations

from openpyxl import Workbook
from openpyxl.comments import Comment
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter as CL
from openpyxl.workbook.defined_name import DefinedName

from .config import Config
from .engine import LEVEL_HIGHER_BETTER, LEVEL_KEYS, Result
from .panel import FY_GRID, INPUT_MAP

FONT = "Arial"
F_IN = Font(name=FONT, size=9, color="0000FF")         # hardcoded inputs
F_CALC = Font(name=FONT, size=9, color="000000")       # formulas
F_LINK = Font(name=FONT, size=9, color="008000")       # cross-sheet links
F_HEAD = Font(name=FONT, size=9, bold=True, color="FFFFFF")
F_SUB = Font(name=FONT, size=8, italic=True, color="595959")
F_TITLE = Font(name=FONT, size=12, bold=True)
F_BODY = Font(name=FONT, size=9)
FILL_HEAD = PatternFill("solid", fgColor="1F3864")
FILL_KEY = PatternFill("solid", fgColor="FFFF00")
FILL_OUT = PatternFill("solid", fgColor="E2EFDA")
THIN = Border(bottom=Side(style="thin", color="BFBFBF"))

PCT = "0.0%;-0.0%;-"
NUM = "#,##0;(#,##0);-"
NUM2 = "0.00;-0.00;-"
SCORE = "0.0"
NA = '""'

CONFIG_ROWS = [  # (name, attr, description)
    ("W_LEVEL", "w_level", "QIS weight on Level"),
    ("W_TRAJ", "w_traj", "QIS weight on Trajectory"),
    ("W_GAP", "w_gap", "QIS weight on Re-rating Gap"),
    ("W_DELTA", "w_delta", "Trajectory weight on sector-relative improvement (Δ 3-yr windows)"),
    ("W_CONS", "w_consistency", "Trajectory weight on consistency (years improved of last 5)"),
    ("CONS_YEARS", "consistency_years", "Consistency look-back (structural: formulas use 5 terms)"),
    ("MIN_SECTOR", "min_sector_size", "Minimum sector size for sector-relative ranking (else universe)"),
    ("MIN_LEVEL_N", "min_level_components", "Minimum Level components available"),
    ("MIN_TRAJ_N", "min_traj_components", "Minimum Trajectory Δ components available"),
    ("MIN_HIST_N", "min_history_points", "Minimum own-history valuation points"),
    ("TAX_FLOOR", "tax_floor", "NOPAT tax rate floor"),
    ("TAX_CAP", "tax_cap", "NOPAT tax rate cap"),
    ("ROIIC_CAP", "roiic_cap", "ROIIC clamp (±)"),
    ("BENEISH_T", "beneish_threshold", "HARD flag: Beneish M above this (course: −2.22)"),
    ("ALTZ_CUT", "altman_z_distress", "HARD flag: Altman Z (manufacturing) below this"),
    ("ALTZ2_CUT", "altman_z2_distress", "HARD flag: Altman Z'' (non-manufacturing) below this"),
    ("PAY_DAYS", "payable_jump_days", "SOFT flag: payable days rise ≥ this many days"),
    ("PAY_REL", "payable_jump_rel", "SOFT flag: … or rise ≥ this % …"),
    ("PAY_REL_MIN", "payable_jump_rel_min_days", "… with at least this many days"),
    ("CAPEX_MULT", "capex_dep_multiple", "SOFT flag: capex below this × depreciation …"),
    ("CAPEX_FLAG_YRS", "capex_years_to_flag", "… while sales grew, in at least this many of the last 3 years"),
    ("DISX_PCTL", "disx_bottom_pct", "SOFT flag: abnormal discretionary expense percentile ≤ this"),
    ("OI_MAX", "other_income_share_max", "SOFT flag: other income (incl. exceptional) / PBT above this"),
    ("SOFT_FAIL", "soft_fail_count", "Gate fails at this many SOFT flags (any HARD flag fails)"),
    ("T_IMP", "t_improving", "Class: Trajectory ≥ this = improving"),
    ("T_DET", "t_deteriorating", "Class: Trajectory < this = deteriorating"),
    ("G_CHEAP", "g_cheap", "Class: Gap ≥ this = not yet re-rated (cheap)"),
    ("L_HIGH", "l_high", "Class: Level ≥ this = high quality"),
]


def _hdr(ws, row, headers, widths=None):
    for j, h in enumerate(headers, 1):
        c = ws.cell(row=row, column=j, value=h)
        c.font, c.fill = F_HEAD, FILL_HEAD
        c.alignment = Alignment(wrap_text=True, vertical="center")
        if widths:
            ws.column_dimensions[CL(j)].width = widths[j - 1] if j - 1 < len(widths) else widths[-1]


def _ifn(cond_refs, expr, n=None):
    """IF(COUNT(refs)=n, expr, "")  – NA propagation: blank or "" inputs give ""."""
    refs = ",".join(cond_refs)
    n = n if n is not None else len(cond_refs)
    return f'IF(COUNT({refs})={n},{expr},"")'


def build(res: Result, path: str, title_note: str = ""):
    cfg: Config = res.config
    wb = Workbook()
    readme = wb.active
    readme.title = "README"

    # ------------------------------------------------------------------ Config
    cs = wb.create_sheet("Config")
    cs["A1"], cs["A1"].font = "QIS configuration (edit the yellow cells; every score recalculates)", F_TITLE
    _hdr(cs, 3, ["Name", "Value", "Description"], [16, 10, 80])
    for i, (name, attr, desc) in enumerate(CONFIG_ROWS, start=4):
        cs.cell(row=i, column=1, value=name).font = F_BODY
        v = cs.cell(row=i, column=2, value=getattr(cfg, attr))
        v.font, v.fill = F_IN, FILL_KEY
        cs.cell(row=i, column=3, value=desc).font = F_BODY
        wb.defined_names[name] = DefinedName(name, attr_text=f"Config!$B${i}")
    r0 = 4 + len(CONFIG_ROWS) + 2
    cs.cell(row=r0, column=1, value="Altman model by NSE sector").font = Font(name=FONT, bold=True, size=9)
    _hdr(cs, r0 + 1, ["Sector", "Model", "Description"])
    sectors = sorted(set(res.companies.nse_industry.dropna()))
    for i, s in enumerate(sectors, start=r0 + 2):
        cs.cell(row=i, column=1, value=s).font = F_BODY
        m = cs.cell(row=i, column=2, value="Z" if s in cfg.manufacturing_sectors else "Z''")
        m.font, m.fill = F_IN, FILL_KEY
        cs.cell(row=i, column=3, value="manufacturing: Z = 1.2X1+1.4X2+3.3X3+0.6X4+1.0X5" if s in cfg.manufacturing_sectors
                else "non-manufacturing: Z'' = 6.56X1+3.26X2+6.72X3+1.05X4").font = F_BODY
    sec_first, sec_last = r0 + 2, r0 + 1 + len(sectors)
    SEC_RNG, MOD_RNG = f"Config!$A${sec_first}:$A${sec_last}", f"Config!$B${sec_first}:$B${sec_last}"

    # ------------------------------------------------------------------ Companies
    comp = res.companies
    syms = list(res.scores.index)
    co = wb.create_sheet("Companies")
    co_cols = ["Symbol", "Company", "NSE sector", "Screener page", "Year-end month", "Latest FY",
               "Consecutive FYs", "Market cap, Screener snapshot (₹ cr)", "Price, Screener snapshot (₹)",
               "Snapshot fetched (UTC)", "Last chart price (₹)", "Last chart date", "Market cap used (₹ cr)"]
    _hdr(co, 1, co_cols, [12, 34, 26, 48, 9, 9, 9, 14, 11, 22, 11, 11, 14])
    CO_ROW = {}
    for i, s in enumerate(syms, start=2):
        CO_ROW[s] = i
        c = comp.loc[s]
        vals = [s, c.company_name, c.nse_industry, c.page_url, c.year_end_month,
                None if c.latest_fy != c.latest_fy else int(c.latest_fy), int(c.consecutive_years),
                c.MCAP_SNAPSHOT, c.PRICE_SNAPSHOT, c.snapshot_at, c.CHART_LAST_PRICE, c.CHART_LAST_DATE]
        for j, v in enumerate(vals, 1):
            cell = co.cell(row=i, column=j, value=None if (v is None or v != v) else v)
            cell.font = F_IN if j >= 8 else F_BODY
        co.cell(row=i, column=8).number_format = NUM
        co.cell(row=i, column=13).number_format = NUM
    co.freeze_panes = "B2"

    # ------------------------------------------------------------------ Inputs
    keys = list(INPUT_MAP) + ["PRICE_FYE", "PRICE_DATE"]
    inp = wb.create_sheet("Inputs")
    inp["A1"], inp["A1"].font = "Inputs: Screener annual line items (₹ crore unless stated). Blue = source values; see Sources for URLs.", F_TITLE
    for j, k in enumerate(keys, start=4):
        if k in INPUT_MAP:
            st, par, li, unit, desc = INPUT_MAP[k]
            lab = f"{st} / {par + ' / ' if par else ''}{li} [{unit}]"
        elif k == "PRICE_FYE":
            lab = "price chart / Price at FY end (split-adjusted) [₹]"
        else:
            lab = "price chart / date of that price point"
        c = inp.cell(row=2, column=j, value=lab)
        c.font, c.alignment = F_SUB, Alignment(wrap_text=True, vertical="top")
    inp.row_dimensions[2].height = 48
    _hdr(inp, 3, ["Symbol", "FY", "Sector"] + keys, [11, 8, 18] + [10] * len(keys))
    COL = {k: CL(j) for j, k in enumerate(keys, start=4)}
    ROW = {}
    r = 4
    for s in syms:
        for fy in FY_GRID:
            ROW[(s, fy)] = r
            inp.cell(row=r, column=1, value=s).font = F_BODY
            inp.cell(row=r, column=2, value=f"FY{fy}").font = F_BODY
            inp.cell(row=r, column=3, value=comp.at[s, "nse_industry"]).font = F_BODY
            for k in keys:
                v = res.panel.at[(s, fy), k]
                if v is None or v != v:
                    continue
                c = inp.cell(row=r, column=keys.index(k) + 4, value=float(v) if k != "PRICE_DATE" else v)
                c.font = F_IN
                if k not in ("PRICE_DATE",):
                    c.number_format = "0.00" if k in ("TAXPCT", "EPS", "PRICE_FYE", "DPAY") else NUM
            r += 1
    inp.freeze_panes = "D4"
    BLOCK0 = {s: ROW[(s, FY_GRID[0])] for s in syms}

    def I(key, s, fy):  # noqa: E743  Inputs cell ref, or None outside the company's block
        if (s, fy) not in ROW:
            return None
        return f"Inputs!{COL[key]}{ROW[(s, fy)]}"

    def IR(key, s, fy0, fy1):
        if (s, fy0) not in ROW or (s, fy1) not in ROW:
            return None
        return f"Inputs!{COL[key]}{ROW[(s, fy0)]}:{COL[key]}{ROW[(s, fy1)]}"

    # ------------------------------------------------------------------ Sources
    so = wb.create_sheet("Sources")
    _hdr(so, 1, ["Symbol", "Input key", "Statement", "Parent row", "Screener line item", "Source URL", "Fetched (UTC)"],
         [11, 11, 14, 26, 36, 80, 22])
    for i, rr in enumerate(res.sources.sort_values(["symbol", "key"]).itertuples(), start=2):
        for j, v in enumerate([rr.symbol, rr.key, rr.statement, rr.parent, rr.line_item, rr.source_url, rr.fetched_at], 1):
            so.cell(row=i, column=j, value=v).font = F_BODY
    so.freeze_panes = "C2"

    # ------------------------------------------------------------------ Annual
    an = wb.create_sheet("Annual")
    acols = ["AVG_TA", "SLOAN", "CFO_PAT", "CFO_EBITDA", "CORE_SHARE", "NOPAT", "IC", "FCF", "SHARES",
             "MCAP_FYE", "EY_FYE", "CY_FYE", "FCFY_FYE", "CAPEX_LOW_GROW",
             "W_CFO_PAT", "W_SLOAN", "W_CFO_EBITDA", "W_CORE", "W_ROIIC"]
    adesc = {
        "AVG_TA": "(TA_t + TA_t−1)/2", "SLOAN": "(PAT − CFO)/avg TA  [S7-8 Sloan]",
        "CFO_PAT": "CFO/PAT (PAT>0)", "CFO_EBITDA": "CFO/Operating profit [S5-6 CCE]",
        "CORE_SHARE": "min(1, (PBT − Other income)/PBT)", "NOPAT": "(OP − Dep)×(1 − tax, clamped)",
        "IC": "Equity+Reserves+Borrowings+NCI − Cash − Investments", "FCF": "CFO + Fixed assets purchased",
        "SHARES": "Profit for EPS / EPS (cr shares); fallback mcap/price now", "MCAP_FYE": "FY-end price × shares",
        "EY_FYE": "PAT / FY-end mcap (=1/PE)", "CY_FYE": "CFO / FY-end mcap (=1/P-OCF)", "FCFY_FYE": "FCF / FY-end mcap",
        "CAPEX_LOW_GROW": "1 if |capex| < CAPEX_MULT×Dep and sales grew",
        "W_CFO_PAT": "3-yr ΣCFO/ΣPAT", "W_SLOAN": "3-yr average Sloan", "W_CFO_EBITDA": "3-yr ΣCFO/ΣOP",
        "W_CORE": "3-yr min(1, Σ(PBT−OI)/ΣPBT)", "W_ROIIC": "ΔNOPAT/ΔIC over 3 yrs (clamped ±ROIIC_CAP)",
    }
    an["A1"], an["A1"].font = "Annual ratios and rolling 3-year windows (row i = Inputs row i)", F_TITLE
    for j, k in enumerate(acols, start=4):
        c = an.cell(row=2, column=j, value=adesc[k])
        c.font, c.alignment = F_SUB, Alignment(wrap_text=True, vertical="top")
    an.row_dimensions[2].height = 48
    _hdr(an, 3, ["Symbol", "FY", "Sector"] + acols, [11, 8, 18] + [11] * len(acols))
    ACOL = {k: CL(j) for j, k in enumerate(acols, start=4)}

    def A(key, s, fy):
        if (s, fy) not in ROW:
            return None
        return f"{ACOL[key]}{ROW[(s, fy)]}"

    def AX(key, s, fy):   # cross-sheet ref to Annual
        a = A(key, s, fy)
        return None if a is None else f"Annual!{a}"

    pct_cols = {"SLOAN", "CFO_PAT", "CFO_EBITDA", "CORE_SHARE", "EY_FYE", "CY_FYE", "FCFY_FYE",
                "W_CFO_PAT", "W_SLOAN", "W_CFO_EBITDA", "W_CORE", "W_ROIIC"}
    for s in syms:
        mc, pr = f"Companies!$H${CO_ROW[s]}", f"Companies!$I${CO_ROW[s]}"   # snapshot (share-count fallback)
        for fy in FY_GRID:
            rr = ROW[(s, fy)]
            an.cell(row=rr, column=1, value=s).font = F_BODY
            an.cell(row=rr, column=2, value=f"FY{fy}").font = F_BODY
            an.cell(row=rr, column=3, value=comp.at[s, "nse_industry"]).font = F_BODY
            i = lambda k, y=fy: I(k, s, y)  # noqa: E731
            f = {}
            if i("TA", fy - 1):
                f["AVG_TA"] = _ifn([i("TA"), i("TA", fy - 1)], f"({i('TA')}+{i('TA', fy - 1)})/2")
            f["SLOAN"] = (f'IF(AND(COUNT({i("PAT")},{i("CFO")})=2,ISNUMBER({A("AVG_TA", s, fy)})),'
                          f'IF({A("AVG_TA", s, fy)}>0,({i("PAT")}-{i("CFO")})/{A("AVG_TA", s, fy)},""),"")') if "AVG_TA" in f else None
            f["CFO_PAT"] = _ifn([i("CFO"), i("PAT")], f'IF({i("PAT")}>0,{i("CFO")}/{i("PAT")},"")')
            f["CFO_EBITDA"] = _ifn([i("CFO"), i("OP")], f'IF({i("OP")}>0,{i("CFO")}/{i("OP")},"")')
            f["CORE_SHARE"] = _ifn([i("PBT"), i("OI")], f'IF({i("PBT")}>0,MIN(1,({i("PBT")}-{i("OI")})/{i("PBT")}),"")')
            f["NOPAT"] = _ifn([i("OP"), i("DEP"), i("TAXPCT")],
                              f'({i("OP")}-{i("DEP")})*(1-MIN(MAX({i("TAXPCT")}/100,TAX_FLOOR),TAX_CAP))')
            f["IC"] = _ifn([i(k) for k in ("EQ", "RES", "BORR", "NCI", "CASH", "INVEST")],
                           f'{i("EQ")}+{i("RES")}+{i("BORR")}+{i("NCI")}-{i("CASH")}-{i("INVEST")}')
            f["FCF"] = _ifn([i("CFO"), i("CAPEX")], f'{i("CFO")}+{i("CAPEX")}')
            fb = f'IF(AND(ISNUMBER({mc}),N({pr})>0),{mc}/{pr},"")'
            f["SHARES"] = f'IF(AND(COUNT({i("PAT_EPS")},{i("EPS")})=2,N({i("EPS")})>0),{i("PAT_EPS")}/{i("EPS")},{fb})'
            f["MCAP_FYE"] = _ifn([i("PRICE_FYE"), A("SHARES", s, fy)], f'{i("PRICE_FYE")}*{A("SHARES", s, fy)}')
            m = A("MCAP_FYE", s, fy)
            f["EY_FYE"] = _ifn([i("PAT"), m], f'IF({m}>0,{i("PAT")}/{m},"")')
            f["CY_FYE"] = _ifn([i("CFO"), m], f'IF({m}>0,{i("CFO")}/{m},"")')
            f["FCFY_FYE"] = _ifn([A("FCF", s, fy), m], f'IF({m}>0,{A("FCF", s, fy)}/{m},"")')
            if i("SALES", fy - 1):
                f["CAPEX_LOW_GROW"] = _ifn([i("CAPEX"), i("DEP"), i("SALES"), i("SALES", fy - 1)],
                                           f'IF(AND(ABS({i("CAPEX")})<CAPEX_MULT*{i("DEP")},{i("SALES")}>{i("SALES", fy - 1)}),1,0)')
            if (s, fy - 2) in ROW:
                cr, pr_, opr = IR("CFO", s, fy - 2, fy), IR("PAT", s, fy - 2, fy), IR("OP", s, fy - 2, fy)
                pbt, oi = IR("PBT", s, fy - 2, fy), IR("OI", s, fy - 2, fy)
                f["W_CFO_PAT"] = f'IF(COUNT({cr},{pr_})=6,IF(SUM({pr_})>0,SUM({cr})/SUM({pr_}),""),"")'
                sl = f"{ACOL['SLOAN']}{ROW[(s, fy - 2)]}:{ACOL['SLOAN']}{rr}"
                f["W_SLOAN"] = f'IF(COUNT({sl})=3,AVERAGE({sl}),"")'
                f["W_CFO_EBITDA"] = f'IF(COUNT({cr},{opr})=6,IF(SUM({opr})>0,SUM({cr})/SUM({opr}),""),"")'
                f["W_CORE"] = f'IF(COUNT({pbt},{oi})=6,IF(SUM({pbt})>0,MIN(1,(SUM({pbt})-SUM({oi}))/SUM({pbt})),""),"")'
            if (s, fy - 3) in ROW:
                n1, n0, c1, c0 = A("NOPAT", s, fy), A("NOPAT", s, fy - 3), A("IC", s, fy), A("IC", s, fy - 3)
                f["W_ROIIC"] = _ifn([n1, n0, c1, c0],
                                    f'IF({c1}-{c0}<=0,IF({n1}-{n0}>0,ROIIC_CAP,-ROIIC_CAP),'
                                    f'MAX(-ROIIC_CAP,MIN(ROIIC_CAP,({n1}-{n0})/({c1}-{c0}))))')
            for k, expr in f.items():
                if expr:
                    c = an.cell(row=rr, column=acols.index(k) + 4, value="=" + expr)
                    c.font = F_CALC
                    c.number_format = PCT if k in pct_cols else ("0" if k == "CAPEX_LOW_GROW" else NUM)
    an.freeze_panes = "D4"
    # Companies: market cap used = snapshot, else last chart price × shares at latest FY
    for s in syms:
        t = comp.at[s, "latest_fy"]
        i = CO_ROW[s]
        if t == t and t is not None and (s, int(t)) in ROW:
            sh = f"Annual!{ACOL['SHARES']}{ROW[(s, int(t))]}"
            f = f'=IF(ISNUMBER(H{i}),H{i},IF(AND(ISNUMBER(K{i}),ISNUMBER({sh})),K{i}*{sh},""))'
        else:
            f = f'=IF(ISNUMBER(H{i}),H{i},"")'
        c = co.cell(row=i, column=13, value=f)
        c.font, c.number_format = F_LINK, NUM

    # ------------------------------------------------------------------ REM regression
    dr = res.scores.attrs["disx_rows"].sort_values(["reg_group", "symbol", "fy"]).reset_index(drop=True)
    rem = wb.create_sheet("REM")
    rem["A1"] = ("Roychowdhury (2006) normal discretionary expense: DISX_t/TA_t−1 = α + β1(1/TA_t−1) + β2(Sales_t−1/TA_t−1) + ε ; "
                 "DISX = Other Expenses (Screener's SG&A split needs login). ε = abnormal DISX; low ε = expense cut.")
    rem["A1"].font = Font(name=FONT, bold=True, size=9)
    _hdr(rem, 3, ["Symbol", "FY", "Sector", "Regression group", "y = DISX/TA_t−1", "x1 = 1/TA_t−1",
                  "x2 = Sales_t−1/TA_t−1", "Fitted", "Abnormal DISX (ε)"], [11, 8, 22, 22, 13, 13, 13, 12, 13])
    REM_ROW, grp_rows = {}, {}
    for idx, d in dr.iterrows():
        rr = 4 + idx
        REM_ROW[(d.symbol, int(d.fy))] = rr
        grp_rows.setdefault(d.reg_group, []).append(rr)
        s, fy = d.symbol, int(d.fy)
        for j, v in enumerate([s, f"FY{fy}", d.sector, d.reg_group], 1):
            rem.cell(row=rr, column=j, value=v).font = F_BODY
        ta1, sal1, dx = I("TA", s, fy - 1), I("SALES", s, fy - 1), I("OTHEREXP", s, fy)
        rem.cell(row=rr, column=5, value=f"={dx}/{ta1}").font = F_LINK
        rem.cell(row=rr, column=6, value=f"=1/{ta1}").font = F_LINK
        rem.cell(row=rr, column=7, value=f"={sal1}/{ta1}").font = F_LINK
        g = f"MATCH($D{rr},REM_Coef!$A$4:$A$40,0)"
        rem.cell(row=rr, column=8, value=f"=INDEX(REM_Coef!$B$4:$B$40,{g})+INDEX(REM_Coef!$C$4:$C$40,{g})*F{rr}"
                                         f"+INDEX(REM_Coef!$D$4:$D$40,{g})*G{rr}").font = F_LINK
        rem.cell(row=rr, column=9, value=f"=E{rr}-H{rr}").font = F_CALC
        for j in (5, 6, 7, 8, 9):
            rem.cell(row=rr, column=j).number_format = "0.0000;-0.0000"
    last_rem = 3 + len(dr)
    rc = wb.create_sheet("REM_Coef")
    rc["A1"], rc["A1"].font = "LINEST coefficients per regression group (sectors with < 3 companies use UNIVERSE)", F_TITLE
    _hdr(rc, 3, ["Regression group", "α (intercept)", "β1 (1/TA)", "β2 (Sales/TA)", "Observations"], [26, 14, 14, 14, 12])
    groups = ["UNIVERSE"] + sorted(g for g in grp_rows if g != "UNIVERSE")
    for i, gname in enumerate(groups, start=4):
        rc.cell(row=i, column=1, value=gname).font = F_BODY
        if gname == "UNIVERSE":
            y, x = f"REM!$E$4:$E${last_rem}", f"REM!$F$4:$G${last_rem}"
        else:
            rows = grp_rows[gname]
            y, x = f"REM!$E${rows[0]}:$E${rows[-1]}", f"REM!$F${rows[0]}:$G${rows[-1]}"
        for j, pos in ((2, 3), (3, 2), (4, 1)):
            c = rc.cell(row=i, column=j, value=f"=INDEX(LINEST({y},{x},TRUE,FALSE),1,{pos})")
            c.font, c.number_format = F_LINK, "0.000000"
        rc.cell(row=i, column=5, value=f"=COUNT({y})").font = F_LINK

    # ------------------------------------------------------------------ Scores
    sc = wb.create_sheet("Scores")
    cols = []   # (key, header, kind, formula_builder)
    n = len(syms)
    FIRST, LAST = 5, 4 + n

    def rng(key):
        return f"${SCOL[key]}${FIRST}:${SCOL[key]}${LAST}"

    def pct_univ(x, key, higher=True):
        # exact numeric comparison (COUNTIF's "<"&x criterion converts x to text and loses precision)
        op = "<" if higher else ">"
        R = rng(key)
        return (f'IF(ISNUMBER({x}),IF(COUNT({R})=1,50,(SUMPRODUCT(ISNUMBER({R})*({R}{op}{x}))'
                f'+(SUMPRODUCT(ISNUMBER({R})*({R}={x}))-1)/2)/(COUNT({R})-1)*100),"")')

    def pct_sector(x, key, secref):
        R, S = rng(key), rng("SECTOR")
        nsec = f'SUMPRODUCT(ISNUMBER({R})*({S}={secref}))'
        sect = (f'IF({nsec}=1,50,(SUMPRODUCT(ISNUMBER({R})*({S}={secref})*({R}<{x}))'
                f'+(SUMPRODUCT(ISNUMBER({R})*({S}={secref})*({R}={x}))-1)/2)/({nsec}-1)*100)')
        univ = (f'IF(COUNT({R})=1,50,(SUMPRODUCT(ISNUMBER({R})*({R}<{x}))'
                f'+(SUMPRODUCT(ISNUMBER({R})*({R}={x}))-1)/2)/(COUNT({R})-1)*100)')
        return f'IF(ISNUMBER({x}),IF({nsec}>=MIN_SECTOR,{sect},{univ}),"")'

    headers = [
        ("SYMBOL", "Symbol"), ("NAME", "Company"), ("SECTOR", "NSE sector"), ("LATEST_FY", "Latest FY"),
        ("CLASS", "Class"), ("QIS", "QIS"), ("GATE", "Gate"), ("GATE_REASON", "Gate reason"),
        ("LEVEL", "Level (0-100)"), ("TRAJECTORY", "Trajectory (0-100)"), ("GAP", "Re-rating Gap (0-100)"),
    ]
    for k in LEVEL_KEYS:
        headers += [(k, f"{k} now"), (k + "_BASE", f"{k} 3 yrs ago"), ("D_" + k, f"Δ {k} (improvement)"),
                    ("P_" + k, f"Level pctl {k}"), ("PD_" + k, f"Sector pctl Δ {k}"), ("CONS_" + k, f"Yrs improved {k} (of 5)")]
    headers += [("TRAJ_DELTA", "Mean sector pctl Δ"), ("CONSISTENCY", "Consistency (0-100)"),
                ("MCAP_NOW", "Mcap now (₹ cr)")]
    for k, lab in (("EY", "Earnings yield (1/PE)"), ("CY", "Cash yield (1/P-OCF)"), ("FCFY", "FCF yield")):
        headers += [(k + "_NOW", f"{lab} now"), (k + "_HIST_N", f"{k} history points"), (k + "_HIST_MED", f"{k} 5-yr median"),
                    (k + "_OWN", f"{k} vs own history (0-100)"), (k + "_SECTOR", f"{k} vs sector (0-100)"),
                    (k + "_SCORE", f"{k} gap score")]
    headers += [("PE_NOW", "P/E now (x)"), ("POCF_NOW", "P/OCF now (x)")]
    # gate
    headers += [("DPAY_T", "Days payable t"), ("DPAY_T1", "Days payable t−1"), ("CAPEX_LOW_YEARS", "Yrs capex<dep & growing (of 3)"),
                ("OI_SHARE", "Other income / PBT"), ("ABN_DISX", "Abnormal DISX (ε)"), ("DISX_PCT", "Abn DISX pctl")]
    bkeys = ["DSRI", "GMI", "AQI", "SGI", "DEPI", "SGAI", "LVGI"]
    for k in bkeys:
        headers += [(f"BC_{k}", f"{k} ratio t"), (f"BP_{k}", f"{k} ratio t−1"), (f"B_{k}", k)]
    headers += [("B_TATA", "TATA"), ("BENEISH_M", "Beneish M"),
                ("ALT_MODEL", "Altman model"), ("ALT_WC", "WC (Other assets − CL)"), ("ALT_EBIT", "EBIT (PBT+Interest)"),
                ("ALT_TL", "Total liabilities (ex equity)"), ("ALTMAN", "Altman score"), ("ALTMAN_CUTOFF", "Distress cut-off"),
                ("F_PAYABLES", "SOFT payable-days jump"), ("F_CAPEX", "SOFT capex<dep while growing"),
                ("F_DISX", "SOFT abnormal discretionary exp."), ("F_OTHER_INCOME", "SOFT other-income profit"),
                ("F_BENEISH", "HARD Beneish M"), ("F_ALTMAN", "HARD Altman distress"),
                ("SOFT_FLAGS", "# soft flags"), ("HARD_FLAGS", "# hard flags")]
    SCOL = {k: CL(j) for j, (k, _) in enumerate(headers, start=1)}
    sc["A1"] = ("QIS = Gate × (W_LEVEL·Level + W_TRAJ·Trajectory + W_GAP·Re-rating Gap). "
                "Level/Δ/valuation percentiles are mid-rank COUNTIF percentiles; Trajectory Δ and valuation are sector-relative "
                "(universe when the sector has < MIN_SECTOR companies).")
    sc["A1"].font = Font(name=FONT, bold=True, size=9)
    sc["A2"] = title_note
    sc["A2"].font = F_SUB
    _hdr(sc, 4, [h for _, h in headers], [11, 26, 18, 8, 20, 7, 6, 60] + [10] * (len(headers) - 8))
    sc.row_dimensions[4].height = 54

    for idx, s in enumerate(syms):
        rr = FIRST + idx
        X = lambda k, rr=rr: f"{SCOL[k]}{rr}"  # noqa: E731
        t = res.companies.at[s, "latest_fy"]
        t = None if t != t else int(t)
        F_ = {}
        F_["SYMBOL"], F_["NAME"], F_["SECTOR"] = s, comp.at[s, "company_name"], comp.at[s, "nse_industry"]
        F_["LATEST_FY"] = f"FY{t}" if t else "n/a"
        F_["MCAP_NOW"] = f'=IF(ISNUMBER(Companies!$M${CO_ROW[s]}),Companies!$M${CO_ROW[s]},"")'
        if t:
            i = lambda k, y=t: I(k, s, y)  # noqa: E731
            for k in LEVEL_KEYS:
                now, base = AX(k, s, t), AX(k, s, t - 3)
                F_[k] = f'=IF(ISNUMBER({now}),{now},"")'
                F_[k + "_BASE"] = f'=IF(ISNUMBER({base}),{base},"")' if base else '=""'
                F_["D_" + k] = (f'=IF(COUNT({X(k)},{X(k + "_BASE")})=2,'
                                + (f'{X(k)}-{X(k + "_BASE")}' if LEVEL_HIGHER_BETTER[k] else f'{X(k + "_BASE")}-{X(k)}') + ',"")')
                F_["P_" + k] = "=" + pct_univ(X(k), k, LEVEL_HIGHER_BETTER[k])
                F_["PD_" + k] = "=" + pct_sector(X("D_" + k), "D_" + k, X("SECTOR"))
                series = {"W_CFO_PAT": "CFO_PAT", "W_SLOAN": "SLOAN", "W_CFO_EBITDA": "CFO_EBITDA",
                          "W_CORE": "CORE_SHARE", "W_ROIIC": "W_ROIIC"}[k]
                op = ">" if LEVEL_HIGHER_BETTER[k] else "<"
                terms = []
                for y in range(t - 4, t + 1):
                    c, p = AX(series, s, y), AX(series, s, y - 1)
                    if c and p:
                        terms.append(f'IF(AND(ISNUMBER({c}),ISNUMBER({p})),IF({c}{op}{p},1,0),0)')
                F_["CONS_" + k] = "=" + ("+".join(terms) if terms else "0")
            F_["LEVEL"] = (f'=IF(COUNT({",".join(X("P_" + k) for k in LEVEL_KEYS)})>=MIN_LEVEL_N,'
                           f'AVERAGE({",".join(X("P_" + k) for k in LEVEL_KEYS)}),"")')
            F_["TRAJ_DELTA"] = (f'=IF(COUNT({",".join(X("PD_" + k) for k in LEVEL_KEYS)})>=MIN_TRAJ_N,'
                                f'AVERAGE({",".join(X("PD_" + k) for k in LEVEL_KEYS)}),"")')
            F_["CONSISTENCY"] = f'=AVERAGE({",".join(X("CONS_" + k) for k in LEVEL_KEYS)})/CONS_YEARS*100'
            F_["TRAJECTORY"] = f'=IF(COUNT({X("TRAJ_DELTA")},{X("CONSISTENCY")})=2,W_DELTA*{X("TRAJ_DELTA")}+W_CONS*{X("CONSISTENCY")},"")'
            # valuation
            mc = X("MCAP_NOW")
            F_["EY_NOW"] = "=" + _ifn([i("PAT"), mc], f'IF({mc}>0,{i("PAT")}/{mc},"")')
            F_["CY_NOW"] = "=" + _ifn([i("CFO"), mc], f'IF({mc}>0,{i("CFO")}/{mc},"")')
            F_["FCFY_NOW"] = "=" + _ifn([AX("FCF", s, t), mc], f'IF({mc}>0,{AX("FCF", s, t)}/{mc},"")')
            F_["PE_NOW"] = f'=IF(N({X("EY_NOW")})>0,1/{X("EY_NOW")},"")'
            F_["POCF_NOW"] = f'=IF(N({X("CY_NOW")})>0,1/{X("CY_NOW")},"")'
            y0 = max(t - 4, FY_GRID[0])
            for k in ("EY", "CY", "FCFY"):
                h = f"Annual!{ACOL[k + '_FYE']}{ROW[(s, y0)]}:{ACOL[k + '_FYE']}{ROW[(s, t)]}"
                now = X(k + "_NOW")
                F_[k + "_HIST_N"] = f"=COUNT({h})"
                F_[k + "_HIST_MED"] = f'=IF(COUNT({h})>0,MEDIAN({h}),"")'
                F_[k + "_OWN"] = (f'=IF(AND(ISNUMBER({now}),COUNT({h})>=MIN_HIST_N),'
                                  f'(SUMPRODUCT(ISNUMBER({h})*({h}<{now}))+0.5*SUMPRODUCT(ISNUMBER({h})*({h}={now})))'
                                  f'/COUNT({h})*100,"")')
                F_[k + "_SECTOR"] = "=" + pct_sector(now, k + "_NOW", X("SECTOR"))
                F_[k + "_SCORE"] = f'=IF(COUNT({X(k + "_OWN")},{X(k + "_SECTOR")})=0,"",AVERAGE({X(k + "_OWN")},{X(k + "_SECTOR")}))'
            F_["GAP"] = f'=IF(COUNT({X("EY_SCORE")},{X("CY_SCORE")},{X("FCFY_SCORE")})>=2,AVERAGE({X("EY_SCORE")},{X("CY_SCORE")},{X("FCFY_SCORE")}),"")'
            # gate inputs
            F_["DPAY_T"] = f'=IF(ISNUMBER({i("DPAY")}),{i("DPAY")},"")'
            F_["DPAY_T1"] = f'=IF(ISNUMBER({i("DPAY", t - 1)}),{i("DPAY", t - 1)},"")' if i("DPAY", t - 1) else '=""'
            a_, b_ = X("DPAY_T"), X("DPAY_T1")
            F_["F_PAYABLES"] = (f'=IF(COUNT({a_},{b_})=2,OR({a_}-{b_}>=PAY_DAYS,'
                                f'IF({b_}>0,AND(({a_}-{b_})/{b_}>=PAY_REL,{a_}-{b_}>=PAY_REL_MIN),FALSE)),"")')
            cy0 = max(t - 2, FY_GRID[0])
            cr = f"Annual!{ACOL['CAPEX_LOW_GROW']}{ROW[(s, cy0)]}:{ACOL['CAPEX_LOW_GROW']}{ROW[(s, t)]}"
            F_["CAPEX_LOW_YEARS"] = f'=IF(COUNT({cr})=0,"",SUM({cr}))'
            F_["F_CAPEX"] = f'=IF(ISNUMBER({X("CAPEX_LOW_YEARS")}),{X("CAPEX_LOW_YEARS")}>=CAPEX_FLAG_YRS,"")'
            F_["OI_SHARE"] = "=" + _ifn([i("OI"), i("PBT")], f'IF({i("PBT")}>0,{i("OI")}/{i("PBT")},"")')
            F_["F_OTHER_INCOME"] = f'=IF(ISNUMBER({X("OI_SHARE")}),{X("OI_SHARE")}>OI_MAX,"")'
            F_["ABN_DISX"] = f"=REM!I{REM_ROW[(s, t)]}" if (s, t) in REM_ROW else '=""'
            F_["DISX_PCT"] = "=" + pct_univ(X("ABN_DISX"), "ABN_DISX", True)
            F_["F_DISX"] = f'=IF(ISNUMBER({X("DISX_PCT")}),{X("DISX_PCT")}<=DISX_PCTL,"")'
            # Beneish
            has_prev = (s, t - 1) in ROW

            def ratio(num, den):
                return _ifn([num, den], f'IF({den}>0,{num}/{den},"")')

            def soft(y):
                ks = ("TA", "FA", "INVEST", "REC", "CASH", "INVENTORY")
                return _ifn([I(k, s, y) for k in ks],
                            f'{I("TA", s, y)}-({I("INVENTORY", s, y)}+{I("REC", s, y)}+{I("CASH", s, y)}+{I("FA", s, y)}+{I("INVEST", s, y)})')

            def liab(y):
                return _ifn([I(k, s, y) for k in ("BORR", "OTHLIAB", "NCI")],
                            f'{I("BORR", s, y)}+{I("OTHLIAB", s, y)}-{I("NCI", s, y)}')

            def gm(y):
                sl, cg = I("SALES", s, y), I("MATERIAL", s, y)
                return _ifn([sl, cg], f'IF({sl}>0,({sl}-{cg})/{sl},"")')

            def deprate(y):
                d, p = I("DEP", s, y), I("FA", s, y)
                return _ifn([d, p], f'IF({d}+{p}>0,{d}/({d}+{p}),"")')

            def soft_ratio(y):
                return f'IF(AND(ISNUMBER({soft(y)}),N({I("TA", s, y)})>0),({soft(y)})/{I("TA", s, y)},"")'

            def liab_ratio(y):
                return f'IF(AND(ISNUMBER({liab(y)}),N({I("TA", s, y)})>0),({liab(y)})/{I("TA", s, y)},"")'

            if has_prev:
                p = t - 1
                comp_f = {
                    "DSRI": (ratio(I("REC", s, t), I("SALES", s, t)), ratio(I("REC", s, p), I("SALES", s, p)), False),
                    "GMI": (gm(t), gm(p), True),          # GMI = GM_{t−1} / GM_t
                    "AQI": (soft_ratio(t), soft_ratio(p), False),
                    "SGI": (f'IF(ISNUMBER({I("SALES", s, t)}),{I("SALES", s, t)},"")',
                            f'IF(ISNUMBER({I("SALES", s, p)}),{I("SALES", s, p)},"")', False),
                    "DEPI": (deprate(t), deprate(p), True),  # DEPI = rate_{t−1} / rate_t
                    "SGAI": (ratio(I("OTHEREXP", s, t), I("SALES", s, t)), ratio(I("OTHEREXP", s, p), I("SALES", s, p)), False),
                    "LVGI": (liab_ratio(t), liab_ratio(p), False),
                }
                for k, (fc, fp, inverted) in comp_f.items():
                    F_[f"BC_{k}"], F_[f"BP_{k}"] = "=" + fc, "=" + fp
                    num, den = (X(f"BP_{k}"), X(f"BC_{k}")) if inverted else (X(f"BC_{k}"), X(f"BP_{k}"))
                    # neutral 1.0 when undefined or <= 0 (Beneish convention for missing data)
                    F_[f"B_{k}"] = (f'=IF(ISNUMBER({I("SALES", s, p)}),IF(AND(ISNUMBER({num}),ISNUMBER({den})),'
                                    f'IF({den}=0,1,IF({num}/{den}<=0,1,{num}/{den})),1),"")')
                ni, cf, ta = i("PAT"), i("CFO"), i("TA")
                F_["B_TATA"] = "=" + _ifn([ni, cf, ta], f'IF({ta}>0,({ni}-{cf})/{ta},"")')
                F_["BENEISH_M"] = (f'=IF(AND(ISNUMBER({I("SALES", s, p)}),ISNUMBER({X("B_TATA")})),'
                                   f'-4.84+0.92*{X("B_DSRI")}+0.528*{X("B_GMI")}+0.404*{X("B_AQI")}+0.892*{X("B_SGI")}'
                                   f'+0.115*{X("B_DEPI")}-0.172*{X("B_SGAI")}+4.679*{X("B_TATA")}-0.327*{X("B_LVGI")},"")')
            else:
                F_["BENEISH_M"] = '=""'
            F_["F_BENEISH"] = f'=IF(ISNUMBER({X("BENEISH_M")}),{X("BENEISH_M")}>BENEISH_T,"")'
            # Altman
            F_["ALT_MODEL"] = f'=INDEX({MOD_RNG},MATCH({X("SECTOR")},{SEC_RNG},0))'
            clf = _ifn([i("OTHLIAB"), i("NCI"), i("STB")], f'{i("OTHLIAB")}-{i("NCI")}+{i("STB")}')
            F_["ALT_WC"] = f'=IF(AND(ISNUMBER({clf}),ISNUMBER({i("OTHASSET")})),{i("OTHASSET")}-({clf}),"")'
            F_["ALT_EBIT"] = "=" + _ifn([i("PBT"), i("INTEREST")], f'{i("PBT")}+{i("INTEREST")}')
            F_["ALT_TL"] = "=" + liab(t)
            wc, eb, tl, ta, rs = X("ALT_WC"), X("ALT_EBIT"), X("ALT_TL"), i("TA"), i("RES")
            z = (f'IF(COUNT({wc},{rs},{eb},{mc},{tl},{i("SALES")},{ta})=7,IF(AND({ta}>0,{tl}>0),'
                 f'1.2*{wc}/{ta}+1.4*{rs}/{ta}+3.3*{eb}/{ta}+0.6*{mc}/{tl}+1*{i("SALES")}/{ta},""),"")')
            z2 = (f'IF(COUNT({wc},{rs},{eb},{i("EQ")},{tl},{ta})=6,IF(AND({ta}>0,{tl}>0),'
                  f'6.56*{wc}/{ta}+3.26*{rs}/{ta}+6.72*{eb}/{ta}+1.05*({i("EQ")}+{rs})/{tl},""),"")')
            F_["ALTMAN"] = f'=IF({X("ALT_MODEL")}="Z",{z},{z2})'
            F_["ALTMAN_CUTOFF"] = f'=IF({X("ALT_MODEL")}="Z",ALTZ_CUT,ALTZ2_CUT)'
            F_["F_ALTMAN"] = f'=IF(ISNUMBER({X("ALTMAN")}),{X("ALTMAN")}<{X("ALTMAN_CUTOFF")},"")'
        soft_rng = f'{X("F_PAYABLES")}:{X("F_OTHER_INCOME")}'
        hard_rng = f'{X("F_BENEISH")}:{X("F_ALTMAN")}'
        F_["SOFT_FLAGS"] = f"=COUNTIF({soft_rng},TRUE)"
        F_["HARD_FLAGS"] = f"=COUNTIF({hard_rng},TRUE)"
        F_["GATE"] = f'=IF(OR({X("HARD_FLAGS")}>0,{X("SOFT_FLAGS")}>=SOFT_FAIL),"FAIL","PASS")'
        F_["GATE_REASON"] = ("=" + X("GATE") + '&": "&'
                             f'IF(COUNTIF({soft_rng},TRUE)+COUNTIF({hard_rng},TRUE)=0,"no flags",'
                             f'IF({X("F_BENEISH")}=TRUE,"HARD Beneish M "&TEXT({X("BENEISH_M")},"0.00")&"; ","")'
                             f'&IF({X("F_ALTMAN")}=TRUE,"HARD Altman "&{X("ALT_MODEL")}&" "&TEXT({X("ALTMAN")},"0.00")&" (distress); ","")'
                             f'&IF({X("F_PAYABLES")}=TRUE,"soft payable days "&TEXT({X("DPAY_T1")},"0")&"->"&TEXT({X("DPAY_T")},"0")&"; ","")'
                             f'&IF({X("F_CAPEX")}=TRUE,"soft capex<dep while growing "&{X("CAPEX_LOW_YEARS")}&"/3 yrs; ","")'
                             f'&IF({X("F_DISX")}=TRUE,"soft abnormal discretionary exp. pctl "&TEXT({X("DISX_PCT")},"0")&"; ","")'
                             f'&IF({X("F_OTHER_INCOME")}=TRUE,"soft other income "&TEXT({X("OI_SHARE")},"0%")&" of PBT; ",""))')
        L, T, G = X("LEVEL"), X("TRAJECTORY"), X("GAP")
        F_["QIS"] = f'=IF(COUNT({L},{T},{G})=3,IF({X("GATE")}="PASS",1,0)*(W_LEVEL*{L}+W_TRAJ*{T}+W_GAP*{G}),"")'
        F_["CLASS"] = (f'=IF(COUNT({L},{T},{G})<3,"Insufficient data",IF({X("GATE")}="FAIL",'
                       f'IF({T}>=T_IMP,"Fake Improver",IF({G}>=G_CHEAP,"Value Trap","Deteriorating Glamour")),'
                       f'IF({T}>=T_IMP,IF({G}>=G_CHEAP,"Emerging Quality","Established Quality"),'
                       f'IF({T}<T_DET,IF({G}>=G_CHEAP,"Value Trap","Deteriorating Glamour"),'
                       f'IF({L}>=L_HIGH,"Established Quality",IF({G}>=G_CHEAP,"Value Trap","Deteriorating Glamour"))))))')
        for k, _h in headers:
            v = F_.get(k, '=""' if k not in ("SYMBOL", "NAME", "SECTOR", "LATEST_FY") else None)
            c = sc.cell(row=rr, column=list(SCOL).index(k) + 1, value=v)
            c.font = F_BODY if k in ("SYMBOL", "NAME", "SECTOR", "LATEST_FY") else (
                F_LINK if isinstance(v, str) and ("Inputs!" in v or "Annual!" in v or "Companies!" in v or "REM!" in v) and k not in ("GATE_REASON",) else F_CALC)
            if k in ("QIS", "LEVEL", "TRAJECTORY", "GAP"):
                c.fill = FILL_OUT
                c.font = Font(name=FONT, size=9, bold=True)
            if k in LEVEL_KEYS or k.endswith("_BASE") or k.startswith("D_W") or k in ("EY_NOW", "CY_NOW", "FCFY_NOW", "OI_SHARE") \
                    or k.endswith("_HIST_MED"):
                c.number_format = PCT
            elif k in ("PE_NOW", "POCF_NOW"):
                c.number_format = '0.0"x"'
            elif k.startswith("B") and k not in ("BENEISH_M",) or k in ("BENEISH_M", "ALTMAN", "ALTMAN_CUTOFF"):
                c.number_format = "0.000"
            elif k in ("MCAP_NOW", "ALT_WC", "ALT_EBIT", "ALT_TL"):
                c.number_format = NUM
            elif k == "ABN_DISX":
                c.number_format = "0.0000"
            else:
                c.number_format = SCORE
    sc.freeze_panes = "C5"
    sc.auto_filter.ref = f"A4:{CL(len(headers))}{LAST}"

    _session_tests(wb)
    _readme(readme, res, len(syms))
    wb.move_sheet("Scores", offset=1 - wb.sheetnames.index("Scores"))
    wb.save(path)
    return {"scores_first_row": FIRST, "scores_cols": SCOL, "annual_cols": ACOL, "rows": ROW}


SLIDE_TOL = {'Apex accrual ratio (S5-6)': 0.0005, 'Apex cash conversion CFO/EBITDA (S5-6)': 0.005, 'Apex OCF ratio (S5-6)': 0.005, 'BS accrual ratio, NOA 12,000 vs 10,000 (S7-8)': 0.005, 'CF accrual ratio (S7-8)': 0.0005, 'Healthy Pharma accruals FY26 (S7-8)': 0.0005, 'Growth Pharma accruals FY26 (S7-8)': 0.0005, 'Company A NOA accrual (S7-8)': 0.0005, 'Company B NOA accrual (S7-8)': 0.0005, 'Power company ROIIC (S7-8)': 0.005, 'Ohlson T=0.564 -> probability (S9-10)': 0.0005, 'Classification shifting: core share, original (S11-12)': 0.005}


def _session_tests(wb):
    ws = wb.create_sheet("Session_Tests")
    ws["A1"], ws["A1"].font = "Course worked examples recomputed with the engine's formulas (blue = slide inputs)", F_TITLE
    _hdr(ws, 3, ["Example (session)", "Formula", "In 1", "In 2", "In 3", "In 4", "Result", "Slide answer", "Match",
                 "Tolerance (slide rounding)"], [44, 40, 10, 10, 10, 10, 11, 11, 8, 12])
    tests = [
        ("Apex accrual ratio (S5-6)", "(NI−CFO)/((TA+TA_prev)/2)", [105, 45, 1500, 1200], "=(C{r}-D{r})/((E{r}+F{r})/2)", 0.044),
        ("Apex cash conversion CFO/EBITDA (S5-6)", "CFO/EBITDA", [45, 225], "=C{r}/D{r}", 0.20),
        ("Apex OCF ratio (S5-6)", "CFO/current liabilities", [45, 450], "=C{r}/D{r}", 0.10),
        ("BS accrual ratio, NOA 12,000 vs 10,000 (S7-8)", "ΔNOA/avg NOA", [12000, 10000], "=(C{r}-D{r})/((C{r}+D{r})/2)", 0.18),
        ("CF accrual ratio (S7-8)", "[NI−(CFO+CFI)]/avg NOA", [10000, 8500, 500, 30000], "=(C{r}-(D{r}+E{r}))/F{r}", 0.033),
        ("Healthy Pharma accruals FY26 (S7-8)", "(NI−CFO)/avg NOA", [200, 220, 1250, 1320], "=(C{r}-D{r})/((E{r}+F{r})/2)", -0.016),
        ("Growth Pharma accruals FY26 (S7-8)", "(NI−CFO)/avg NOA", [200, 20, 1250, 2030], "=(C{r}-D{r})/((E{r}+F{r})/2)", 0.110),
        ("Company A NOA accrual (S7-8)", "ΔNOA/avg NOA; NOA = rec+inv+PPE − payables", [800, 850], "=(D{r}-C{r})/((C{r}+D{r})/2)", 0.061),
        ("Company B NOA accrual (S7-8)", "ΔNOA/avg NOA", [800, 1300], "=(D{r}-C{r})/((C{r}+D{r})/2)", 0.476),
        ("Power company ROIIC (S7-8)", "ΔNOPAT/ΔIC", [250, 5000], "=C{r}/D{r}", 0.05),
        ("Ohlson T=0.564 -> probability (S9-10)", "e^T/(1+e^T)", [0.564], "=EXP(C{r})/(1+EXP(C{r}))", 0.637),
        ("Classification shifting: core share, original (S11-12)", "(PBT−OI)/PBT", [400, 800], "=(C{r}-D{r})/C{r}", -1.0),
    ]
    for i, (name, formula, ins, f, ans) in enumerate(tests, start=4):
        ws.cell(row=i, column=1, value=name).font = F_BODY
        ws.cell(row=i, column=2, value=formula).font = F_BODY
        for j, v in enumerate(ins, start=3):
            ws.cell(row=i, column=j, value=v).font = F_IN
        c = ws.cell(row=i, column=7, value=f.format(r=i))
        c.font, c.number_format = F_CALC, "0.000"
        a = ws.cell(row=i, column=8, value=ans)
        a.font, a.number_format = F_IN, "0.000"
        # half a unit of the precision the slide prints (18% -> ±0.5pp; 4.4% -> ±0.05pp; 63.7% -> ±0.05pp)
        tol = SLIDE_TOL[name]
        tcell = ws.cell(row=i, column=10, value=tol)
        tcell.font, tcell.number_format = F_IN, "0.0000"
        ws.cell(row=i, column=9, value=f'=IF(ABS(G{i}-H{i})<=J{i}+1E-12,"OK","CHECK")').font = F_CALC
    ws.cell(row=len(tests) + 5, column=1,
            value="Beneish and Altman have no worked inputs in the decks; see tests/test_formulas.py for hand-worked cases.").font = F_SUB


def _readme(ws, res: Result, n):
    cfg = res.config
    lines = [
        ("Quality Inflection Score (QIS): calculation workbook", F_TITLE),
        (f"{n} non-financial Nifty 200 companies. Data: Screener.in public pages (consolidated where available), "
         f"via the qis_data layer. Generated by qis_engine; every score below is a live formula.", F_BODY),
        ("", F_BODY),
        ("HOW TO TRACE A NUMBER", Font(name=FONT, bold=True, size=10)),
        ("Scores (one row per company) -> Annual (ratios per company-year) -> Inputs (Screener line items) -> Sources (statement / line item / URL / fetch time).", F_BODY),
        ("Colours: blue = source value or editable assumption; black = formula; green = formula linking another sheet; yellow = Config assumptions.", F_BODY),
        ("Edit Config (weights, thresholds) and the workbook recalculates every score, gate and class.", F_BODY),
        ("", F_BODY),
        ("DEFINITIONS (t = latest fiscal year; windows are 3 years)", Font(name=FONT, bold=True, size=10)),
        ("Level (0-100) = mean of universe percentiles of five 3-yr quality ratios (min 3 available):", F_BODY),
        ("   1. ΣCFO/ΣPAT (t−2..t)   2. average Sloan accruals (PAT−CFO)/avg TA (lower better)   3. ΣCFO/ΣOperating profit (CFO/EBITDA)", F_BODY),
        ("   4. core profit share min(100%, Σ(PBT − Other income)/ΣPBT)   5. incremental ROIC = ΔNOPAT/ΔInvested capital (t vs t−3)", F_BODY),
        (f"Trajectory (0-100) = {cfg.w_delta:.0%} × mean sector percentile of Δ(window ending t − window ending t−3) "
         f"+ {cfg.w_consistency:.0%} × consistency (years improved of last 5, averaged over the five ratios).", F_BODY),
        ("Re-rating Gap (0-100) = mean over earnings yield (1/PE), cash yield (1/P-OCF) and FCF yield of: "
         "average(position vs own last-5 FY-end values, sector percentile). High = cheap vs own history and peers.", F_BODY),
        ("Integrity Gate: FAIL if any HARD flag (Beneish M > threshold; Altman distress) or >= SOFT_FAIL soft flags "
         "(payable-days jump; capex < depreciation while sales grew; abnormal discretionary expenses bottom decile; other income share of PBT).", F_BODY),
        (f"QIS = Gate(1/0) × ({cfg.w_level}·Level + {cfg.w_traj}·Trajectory + {cfg.w_gap}·Gap).", F_BODY),
        ("Classes: Gate FAIL & T>=T_IMP -> Fake Improver; FAIL otherwise -> Value Trap (G>=G_CHEAP) or Deteriorating Glamour. "
         "PASS: T>=T_IMP -> Emerging Quality (G>=G_CHEAP) / Established Quality; T<T_DET -> Value Trap / Deteriorating Glamour; "
         "in between -> Established Quality if L>=L_HIGH, else Value Trap / Deteriorating Glamour.", F_BODY),
        ("", F_BODY),
        ("PROXIES AND LIMITS (Screener's public data)", Font(name=FONT, bold=True, size=10)),
        ("COGS = Material cost; SG&A / discretionary expense = Other expenses (Screener's finer split needs a login).", F_BODY),
        ("Current assets = Other Assets; current liabilities = Other liabilities − NCI + short-term borrowings; Retained earnings = Reserves.", F_BODY),
        ("Beneish soft assets = TA − (inventories + receivables + cash + net fixed assets + investments). Undefined indices are set to 1 (neutral).", F_BODY),
        ("Altman uses the latest FY balance sheet with today's market cap; Z for manufacturing sectors, Z'' otherwise (Config map).", F_BODY),
        ("Historical market cap = FY-end split-adjusted price × (Profit for EPS / EPS).", F_BODY),
        ("Percentiles are mid-rank: (#worse + (#ties−1)/2)/(n−1)×100, so they are robust to outliers.", F_BODY),
    ]
    for i, (txt, font) in enumerate(lines, start=1):
        c = ws.cell(row=i, column=1, value=txt)
        c.font = font
        c.alignment = Alignment(wrap_text=True, vertical="top")
    ws.column_dimensions["A"].width = 160
