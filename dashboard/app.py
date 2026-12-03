"""QIS dashboard for a portfolio manager.

Run from the project folder:
    streamlit run dashboard/app.py
"""
from __future__ import annotations

import io
import os
import sys

import numpy as np
import pandas as pd
import plotly.graph_objects as go
import streamlit as st
from plotly.subplots import make_subplots

sys.path.insert(0, os.path.dirname(__file__))


def _secrets_to_env():
    """Hosted deployments keep the API key (and an optional app password) in Streamlit secrets.
    Copy them into environment variables so the rest of the code reads one place."""
    try:
        for k in ("ANTHROPIC_API_KEY", "QIS_AI_MODEL", "QIS_APP_PASSWORD", "QIS_REQUIRE_PASSWORD"):
            if not os.environ.get(k) and k in st.secrets:
                os.environ[k] = str(st.secrets[k])
    except Exception:  # noqa: BLE001 – no secrets file locally is normal
        pass


_secrets_to_env()
import service as S  # noqa: E402
import ai_ui  # noqa: E402

st.set_page_config(page_title="Quality Inflection Screen", page_icon="◆", layout="wide",
                   initial_sidebar_state="auto")


def _password_gate():
    """Optional password screen. OFF by default (the owner chose an open link).
    To switch it back on, add both secrets: QIS_REQUIRE_PASSWORD = "true" and QIS_APP_PASSWORD = "...".
    Protects the Anthropic key from being spent by anyone who finds the public link."""
    import hmac
    if os.environ.get("QIS_REQUIRE_PASSWORD", "").strip().lower() not in ("1", "true", "yes"):
        return
    pw = os.environ.get("QIS_APP_PASSWORD", "")
    if not pw or st.session_state.get("_auth"):
        return
    st.title("Quality Inflection Screen")
    st.caption("This hosted copy is password-protected.")
    with st.form("login"):
        given = st.text_input("Password", type="password")
        if st.form_submit_button("Open dashboard", type="primary"):
            if hmac.compare_digest(given.encode(), pw.encode()):
                st.session_state._auth = True
                st.rerun()
            st.error("Wrong password.")
    st.stop()


_password_gate()

# ------------------------------------------------------------------ design tokens
INK, INK2, MUTED, GRID, SURF = "#0b0b0b", "#52514e", "#8a8984", "#e6e5e1", "#ffffff"
C_EMERGING, C_FAIL, C_OTHER = "#2a78d6", "#eb6834", "#c4c3bd"
CLASS_BADGE = {"Emerging Quality": "blue", "Established Quality": "violet", "Value Trap": "orange",
               "Deteriorating Glamour": "gray", "Fake Improver": "red", "Insufficient data": "gray"}
CLASS_HELP = {
    "Emerging Quality": "Gate passed, quality improving faster than sector peers, and the stock is still cheap vs its own history and sector.",
    "Established Quality": "Gate passed and quality high or improving, but the market already prices it (little re-rating gap).",
    "Value Trap": "Cheap, but quality is deteriorating or the company fails the Integrity Gate.",
    "Deteriorating Glamour": "Expensive while quality is weak or fading.",
    "Fake Improver": "Reported quality is improving, but forensic checks (Beneish / Altman / red flags) fail.",
    "Insufficient data": "Not enough consecutive history (new listing, losses or a year-end change) to score all three pillars.",
}
RATIOS = [("W_CFO_PAT", "CFO_PAT", "CFO / PAT", True, "x"),
          ("W_SLOAN", "SLOAN", "Sloan accruals", False, "%"),
          ("W_CFO_EBITDA", "CFO_EBITDA", "CFO / EBITDA", True, "%"),
          ("W_CORE", "CORE_SHARE", "Core profit share", True, "%"),
          ("W_ROIIC", "W_ROIIC", "Incremental ROIC", True, "%")]
BENEISH_MANIP_MEAN = {"DSRI": 1.465, "GMI": 1.193, "AQI": 1.254, "SGI": 1.607, "DEPI": 1.077,
                      "SGAI": 1.041, "LVGI": 1.111, "TATA": 0.031}   # Beneish (1999) manipulator-sample means

st.html("""<style>
.block-container {padding-top: 3.6rem; padding-bottom: 2rem; max-width: 1400px;}
h1 {font-size: 1.65rem !important; font-weight: 650 !important; letter-spacing: -0.01em;}
h2 {font-size: 1.15rem !important; font-weight: 600 !important;}
h3 {font-size: 1.0rem !important; font-weight: 600 !important;}
[data-testid="stMetricValue"] {font-size: 1.55rem; font-weight: 600;}
[data-testid="stMetricLabel"] p {color: #52514e; font-size: 0.82rem;}
.qis-sub {color: #52514e; font-size: 0.92rem; margin-top: -0.6rem; margin-bottom: 0.6rem;}
.qis-small {color: #52514e; font-size: 0.82rem;}
.qis-item {font-size: 0.9rem; line-height: 1.45; margin: 0.15rem 0;}
.qis-item b {font-weight: 600;}
</style>""")


# ------------------------------------------------------------------ data
def _key():
    snap_t = os.path.getmtime(S.SNAP) if os.path.exists(S.SNAP) else 0
    db_t = os.path.getmtime(S.DB) if os.path.exists(S.DB) else 0
    return snap_t, db_t


@st.cache_resource(show_spinner="Loading scores…")
def get_bundle(_key):
    return S.load_bundle()


def settings() -> S.Settings:
    if "settings" not in st.session_state:
        st.session_state.settings = S.Settings()
    return st.session_state.settings


try:
    B = get_bundle(_key())
except RuntimeError as e:
    st.error(f"**No data available.** {e}\n\nRun `python -m qis_data refresh` once with internet access, "
             "or copy `dashboard/snapshot/bundle.pkl` into the project.")
    st.stop()

SC = S.apply_settings(B.scores, settings())
ACTS = S.load_actions()


def fmt_pct(v, d=0):
    return "–" if v is None or pd.isna(v) else f"{v * 100:.{d}f}%"


def fmt_x(v, d=1):
    return "–" if v is None or pd.isna(v) or v <= 0 else f"{v:.{d}f}x"


def fmt_n(v, d=0):
    return "–" if v is None or pd.isna(v) else f"{v:.{d}f}"


def label(sym):
    n = SC.at[sym, "company_name"] if sym in SC.index else sym
    return f"{n} ({sym})"


def short_reason(r):
    txt = str(r).split(": ", 1)[-1]
    return txt.replace("HARD ", "").replace("soft ", "")


def select(sym):
    st.session_state.sel = sym


def set_action(sym, action, note=""):
    _, ok = S.save_action(sym, action, note)
    if not ok:
        st.toast("Could not write actions.json (read-only folder); action kept for this session only.", icon="⚠️")


def action_of(sym):
    return ACTS.get(sym, {}).get("action", "")


# ------------------------------------------------------------------ sidebar
def sidebar():
    sb = st.sidebar
    sb.markdown("### Data")
    as_of = str(B.data_as_of)[:16].replace("T", " ")
    src = "cached snapshot" if B.origin == "snapshot" else "re-scored from the database"
    sb.markdown(f"<div class='qis-small'>Screener.in data fetched <b>{as_of} UTC</b><br>Showing: {src}</div>",
                unsafe_allow_html=True)
    for n in B.notes:
        sb.warning(n, icon="⚠️")
    if sb.button("Refresh live data", icon="🔄", width="stretch"):
        refresh_dialog()
    sb.divider()
    sb.markdown("### Filters")
    sectors = sorted(SC.sector.dropna().unique())
    st.session_state.f_sectors = sb.multiselect("Sector", sectors, default=st.session_state.get("f_sectors", []),
                                                placeholder="All sectors")
    st.session_state.f_mcap = sb.select_slider("Minimum market cap (₹ cr)", [0, 10000, 25000, 50000, 100000, 250000],
                                               value=st.session_state.get("f_mcap", 0),
                                               format_func=lambda v: "Any" if v == 0 else f"{v:,.0f}")
    with sb.expander("Model settings"):
        s = settings()
        st.caption("Weights are normalised to 100%. Defaults follow the course specification.")
        wl = st.slider("Level weight", 0.0, 1.0, s.w_level, 0.05)
        wt = st.slider("Trajectory weight", 0.0, 1.0, s.w_traj, 0.05)
        wg = st.slider("Re-rating Gap weight", 0.0, 1.0, s.w_gap, 0.05)
        thr = st.radio("Beneish M threshold", [-2.22, -1.78], index=0 if s.beneish_threshold == -2.22 else 1,
                       format_func=lambda v: f"{v} ({'course' if v == -2.22 else 'Beneish 1999'})", horizontal=True)
        hard = st.toggle("Beneish fails the Gate on its own (hard flag)", value=s.beneish_hard)
        new = S.Settings(wl, wt, wg, thr, hard)
        if new != s:
            st.session_state.settings = new
            st.rerun()
        if not s.is_default() and st.button("Reset to course defaults"):
            st.session_state.settings = S.Settings()
            st.rerun()
    if not settings().is_default():
        sb.info("Custom model settings are active.", icon="⚙️")
    sb.divider()
    sb.markdown("### AI analyst")
    ai_ui.status_line(sb)
    sb.divider()
    sb.markdown("### Downloads")
    downloads(sb)


def downloads(where):
    ok, msg = S.calc_workbook_status()
    if os.path.exists(S.CALC_XLSX):
        with open(S.CALC_XLSX, "rb") as f:
            where.download_button("Calculation workbook (.xlsx)", f.read(), "QIS_calculation.xlsx",
                                  "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                                  icon="📊", width="stretch",
                                  help="Every score as a live Excel formula traced to Screener line items.")
    where.caption(f"Workbook {msg}." + ("" if ok else " It reflects default settings."))
    if not ok and where.button("Rebuild workbook from current data", width="stretch"):
        with st.spinner("Building the calculation workbook (about a minute)…"):
            good, m = S.build_calc_workbook()
        (st.success if good else st.error)(f"Workbook {m}.")
    cols = ["company_name", "sector", "latest_fy", "CLASS", "QIS", "GATE", "LEVEL", "TRAJECTORY", "GAP",
            "PE_NOW", "POCF_NOW", "FCFY_NOW", "BENEISH_M", "ALTMAN", "GATE_REASON"]
    out = SC[cols].copy()
    out.insert(0, "action", [action_of(s) for s in out.index])
    where.download_button("Scores (.csv)", out.to_csv().encode(), "qis_scores.csv", "text/csv",
                          icon="⬇️", width="stretch")


@st.dialog("Refresh live data", width="medium")
def refresh_dialog():
    st.write("Fetches the latest statements and prices from Screener.in (public pages, 1 request per second) "
             "and re-scores. If the site cannot be reached, nothing changes and the cached data stays on screen.")
    stale_n = None
    try:
        from qis_data import DataLayer
        stale_n = len(DataLayer(S.DB, S.UNIVERSE).stale_symbols())
    except Exception:  # noqa: BLE001
        pass
    options = {"stale": f"Companies not fetched in the last 7 days ({stale_n if stale_n is not None else '?'}"
                        f" companies, ≈{(stale_n or 0) * 13 / 60:.0f} min)",
               "one": "One company only (≈15 s)",
               "all": "Everything (≈45 min for 200 companies)"}
    mode = st.radio("Scope", list(options), format_func=options.get)
    sym = None
    if mode == "one":
        sym = st.selectbox("Company", sorted(SC.index), index=sorted(SC.index).index(st.session_state.get("sel", SC.index[0]))
                           if st.session_state.get("sel") in SC.index else 0, format_func=label)
    if st.button("Start refresh", type="primary"):
        bar = st.progress(0.0, text="Checking connection to Screener.in…")

        def prog(i, n, s, eta):
            bar.progress((i - 1) / n, text=f"{i}/{n}: {s}" + (f" · about {eta / 60:.0f} min left" if eta else ""))
        res = S.refresh_live([sym] if mode == "one" else None, force=(mode == "all"), progress=prog)
        bar.empty()
        if res.get("ok"):
            st.success(res.get("message") or f"Refreshed {len(res.get('fetched', []))} companies: {res.get('n_ok', 0)} complete, "
                                              f"{res.get('n_partial', 0)} partial, {res.get('n_failed', 0)} failed. Scores updated.")
            get_bundle.clear()
        else:
            st.warning(res["error"], icon="📡")
    st.caption("Tip: the dashboard always opens from the cached snapshot, so it works offline.")


def filtered(df):
    d = df
    if st.session_state.get("f_sectors"):
        d = d[d.sector.isin(st.session_state.f_sectors)]
    if st.session_state.get("f_mcap", 0):
        d = d[pd.to_numeric(d.MCAP_NOW, errors="coerce") >= st.session_state.f_mcap]
    return d


# ------------------------------------------------------------------ overview
def scatter(d, sel):
    d = d[d[["LEVEL", "TRAJECTORY", "GAP"]].notna().all(axis=1)].copy()
    d["group"] = np.where(d.GATE == "FAIL", "Fails Integrity Gate",
                          np.where(d.CLASS == "Emerging Quality", "Emerging Quality", "Other classes"))
    spec = [("Other classes", C_OTHER, "circle", 0.55), ("Fails Integrity Gate", C_FAIL, "diamond", 0.75),
            ("Emerging Quality", C_EMERGING, "circle", 0.9)]
    fig = go.Figure()
    for name, color, symbol, op in spec:
        g = d[d.group == name]
        if g.empty:
            continue
        size = (9 + 0.32 * g.GAP.clip(0, 100)) if name != "Fails Integrity Gate" else pd.Series(9, index=g.index)
        fig.add_trace(go.Scatter(
            x=g.LEVEL, y=g.TRAJECTORY, mode="markers", name=f"{name} ({len(g)})",
            marker=dict(size=size, color=color, symbol=symbol, opacity=op, line=dict(width=1.5, color="#ffffff")),
            customdata=np.stack([g.index, g.company_name, g.CLASS, g.GAP.round(0), g.QIS.round(1), g.sector], axis=1),
            hovertemplate="<b>%{customdata[1]}</b> (%{customdata[0]})<br>%{customdata[5]}<br>"
                          "Level %{x:.0f} · Trajectory %{y:.0f} · Gap %{customdata[3]}<br>"
                          "QIS %{customdata[4]} · %{customdata[2]}<extra></extra>"))
    if sel in d.index:
        r = d.loc[sel]
        fig.add_trace(go.Scatter(x=[r.LEVEL], y=[r.TRAJECTORY], mode="markers+text", text=[f"  {sel}"],
                                 textposition="middle right", textfont=dict(color=INK, size=12),
                                 marker=dict(size=9 + 0.32 * min(max(r.GAP, 0), 100) + 8, color="rgba(0,0,0,0)",
                                             line=dict(width=2.5, color=INK)),
                                 hoverinfo="skip", showlegend=False))
    for v in (50,):
        fig.add_hline(y=v, line=dict(color=GRID, width=1.5))
        fig.add_vline(x=v, line=dict(color=GRID, width=1.5))
    for x, y, t in ((2, 99, "Improving from a low base"), (98, 99, "High and improving"),
                    (2, 1, "Low and fading"), (98, 1, "High but fading")):
        fig.add_annotation(x=x, y=y, text=t, showarrow=False, font=dict(color=MUTED, size=11),
                           xanchor="left" if x < 50 else "right", yanchor="top" if y > 50 else "bottom")
    fig.update_layout(height=470, margin=dict(l=10, r=10, t=10, b=10), plot_bgcolor=SURF, paper_bgcolor=SURF,
                      legend=dict(orientation="h", yanchor="bottom", y=1.01, x=0, font=dict(size=12, color=INK2)),
                      font=dict(color=INK2), hoverlabel=dict(bgcolor="#ffffff", font_color=INK))
    fig.update_xaxes(title="Quality Level (percentile, 0–100)", range=[-3, 103], gridcolor="#f1f0ed", zeroline=False)
    fig.update_yaxes(title="Quality Trajectory (0–100)", range=[-3, 103], gridcolor="#f1f0ed", zeroline=False)
    return fig


def company_card(sym, where, key):
    r = SC.loc[sym]
    with where.container(border=True):
        st.markdown(f"**{r.company_name}** <span class='qis-small'>· {sym} · {r.sector}</span>", unsafe_allow_html=True)
        b1, b2 = st.columns([1.4, 1])
        b1.badge(r.CLASS, color=CLASS_BADGE.get(r.CLASS, "gray"))
        b2.badge("Gate pass" if r.GATE == "PASS" else "Gate fail", icon=":material/check:" if r.GATE == "PASS" else ":material/close:",
                 color="green" if r.GATE == "PASS" else "red")
        m = st.columns(4)
        m[0].metric("QIS", fmt_n(r.QIS))
        m[1].metric("Level", fmt_n(r.LEVEL))
        m[2].metric("Trajectory", fmt_n(r.TRAJECTORY))
        m[3].metric("Gap", fmt_n(r.GAP))
        st.markdown(f"<div class='qis-small'>{CLASS_HELP.get(r.CLASS, '')}</div>", unsafe_allow_html=True)
        reason = short_reason(r.GATE_REASON)
        if reason != "no flags":
            st.markdown(f"<div class='qis-item'>⚑ <b>Flags:</b> {reason}</div>", unsafe_allow_html=True)
        st.markdown(f"<div class='qis-item'>P/E {fmt_x(r.PE_NOW)} · P/OCF {fmt_x(r.POCF_NOW)} · FCF yield {fmt_pct(r.FCFY_NOW, 1)}</div>",
                    unsafe_allow_html=True)
        cur = action_of(sym) or None
        a = st.segmented_control("Action", S.ACTION_CHOICES, default=cur, key=f"{key}_act_{sym}")
        if a != cur:
            set_action(sym, a)
            st.rerun()
        if st.button("Open company drill-down", key=f"{key}_open_{sym}", icon="🔎", width="stretch"):
            select(sym)
            st.switch_page(PAGES["drill"])


def table(d, cols, key, height=None):
    show = d[cols].copy()
    show.insert(0, "Company", [str(n).replace(" Ltd.", "").replace(" Ltd", "") for n in d.company_name])
    show["Action"] = [action_of(s) or "–" for s in show.index]
    show.index.name = "Symbol"
    cfg = {"Company": st.column_config.TextColumn(width="medium"),
           "QIS": st.column_config.ProgressColumn("QIS", min_value=0, max_value=100, format="%.0f"),
           "LEVEL": st.column_config.NumberColumn("Level", format="%.0f"),
           "TRAJECTORY": st.column_config.NumberColumn("Traj.", format="%.0f"),
           "GAP": st.column_config.NumberColumn("Gap", format="%.0f"),
           "PE_NOW": st.column_config.NumberColumn("P/E", format="%.1fx"),
           "POCF_NOW": st.column_config.NumberColumn("P/OCF", format="%.1fx"),
           "sector": st.column_config.TextColumn("Sector"),
           "CLASS": st.column_config.TextColumn("Class"),
           "WHY": st.column_config.TextColumn("Why avoid", width="large"),
           "Action": st.column_config.TextColumn("Action", width="small"),
           "BENEISH_M": st.column_config.NumberColumn("Beneish M", format="%.2f")}
    ev = st.dataframe(show, column_config=cfg, width="stretch", hide_index=False, height=height,
                      on_select="rerun", selection_mode="single-row", key=key)
    rows = ev.selection.rows if ev and ev.selection else []
    if rows:
        sym = show.index[rows[0]]
        if st.session_state.get("sel") != sym:
            select(sym)
            st.rerun()


def page_overview():
    d = filtered(SC)
    scored = d[d.QIS.notna()]
    emerging = scored[scored.CLASS == "Emerging Quality"].sort_values("QIS", ascending=False)
    fails = d[d.GATE == "FAIL"]
    fake = d[d.CLASS == "Fake Improver"]
    st.title("Quality Inflection Screen")
    flt = " · filtered" if (st.session_state.get("f_sectors") or st.session_state.get("f_mcap")) else ""
    st.markdown(f"<div class='qis-sub'>Nifty 200 non-financial companies{flt} · {len(scored)} scored of {len(d)} · "
                f"Screener.in data of {str(B.data_as_of)[:10]} · QIS = Integrity Gate × (Level, Trajectory, Re-rating Gap)</div>",
                unsafe_allow_html=True)
    st.markdown("Finds companies whose **cash-backed earnings quality is improving** while the **stock is still cheap**, "
                "after removing companies with **forensic red flags**.")
    m = st.columns(4)
    m[0].metric("Emerging Quality", len(emerging), help="Gate passed, improving, not yet re-rated: the research shortlist.")
    m[1].metric("Fail Integrity Gate", len(fails), help="Beneish M, Altman distress, or 2+ soft red flags.")
    m[2].metric("Fake Improvers", len(fake), help="Look like they are improving, but fail the forensic checks.")
    m[3].metric("My actions", sum(1 for s in d.index if action_of(s)),
                help="Companies you marked Watchlist, Deep-dive or Avoid.")

    # ---- what to do now
    with st.container(border=True):
        st.markdown("#### What to do now")
        c1, c2, c3 = st.columns(3)
        with c1:
            st.markdown("**Investigate first**")
            for s, r in emerging.head(3).iterrows():
                st.markdown(f"<div class='qis-item'><b>{r.company_name}</b> · QIS {r.QIS:.0f}<br>"
                            f"<span class='qis-small'>Level {r.LEVEL:.0f} · Trajectory {r.TRAJECTORY:.0f} · Gap {r.GAP:.0f}</span></div>",
                            unsafe_allow_html=True)
            if emerging.empty:
                st.caption("No Emerging Quality companies in this filter.")
        with c2:
            st.markdown("**Avoid or re-check**")
            av = fake.sort_values("TRAJECTORY", ascending=False).head(3)
            for s, r in av.iterrows():
                st.markdown(f"<div class='qis-item'><b>{r.company_name}</b><br><span class='qis-small'>{short_reason(r.GATE_REASON)}</span></div>",
                            unsafe_allow_html=True)
            if av.empty:
                st.caption("No Fake Improvers in this filter.")
        with c3:
            st.markdown("**Main risks in this universe**")
            n = max(len(d), 1)
            for f, lab in (("F_BENEISH", "Beneish M above threshold"), ("F_OTHER_INCOME", "Profit driven by other income"),
                           ("F_CAPEX", "Capex below depreciation while growing"), ("F_PAYABLES", "Payable days jumped"),
                           ("F_ALTMAN", "Altman distress zone"), ("F_DISX", "Abnormal cut in discretionary spend")):
                k = int((d[f] == True).sum())  # noqa: E712
                if k:
                    st.markdown(f"<div class='qis-item'>{lab}: <b>{k}</b> <span class='qis-small'>({k / n:.0%})</span></div>",
                                unsafe_allow_html=True)
        st.info("**How to use it:** in point-in-time back-tests (2020–25) the QIS predicted next-year cash conversion "
                "(6 of 6 years) but **not** 12-month returns. Use it to rank research priorities and screen out "
                "red flags, not as a buy signal.", icon="ℹ️")

    # ---- scatter + card
    if "sel" not in st.session_state or st.session_state.sel not in SC.index:
        st.session_state.sel = emerging.index[0] if len(emerging) else SC.QIS.idxmax()
    left, right = st.columns([2.1, 1])
    with left:
        st.markdown("#### Quality Level vs Trajectory")
        st.caption("Bubble size = Re-rating Gap (bigger = cheaper vs own history and sector); Gate failures are drawn small "
                   "because their QIS is 0. Click a company to see it on the right.")
        ev = st.plotly_chart(scatter(d, st.session_state.sel), width="stretch", on_select="rerun",
                             selection_mode="points", key="scatter", config={"displayModeBar": False})
        pts = (ev.selection.points if ev and ev.selection else []) or []
        if pts:
            sym = pts[0]["customdata"][0]
            if sym != st.session_state.sel:
                select(sym)
                st.rerun()
    with right:
        st.markdown("#### Selected company")
        company_card(st.session_state.sel, st, "ov")

    # ---- lists
    l, r = st.columns(2)
    with l:
        st.markdown("#### Top-10 shortlist: Emerging Quality")
        st.caption("Ranked by QIS. Select a row to load it in the panel above.")
        if emerging.empty:
            st.info("No Emerging Quality companies match the filters.")
        else:
            table(emerging.head(10), ["QIS", "LEVEL", "TRAJECTORY", "GAP", "PE_NOW", "POCF_NOW", "sector"], "short", height=388)
    with r:
        st.markdown("#### Avoid list")
        st.caption("Fake Improvers first, then other companies failing a hard check.")
        hard = d[(d.GATE == "FAIL") & (d.HARD_FLAGS > 0) & (d.CLASS != "Fake Improver")]
        av = pd.concat([fake.sort_values("TRAJECTORY", ascending=False), hard.sort_values("BENEISH_M", ascending=False)])
        av = av.assign(WHY=[short_reason(x) for x in av.GATE_REASON])
        if av.empty:
            st.info("Nothing to avoid in this filter.")
        else:
            table(av.head(10), ["WHY", "CLASS"], "avoid", height=388)


# ------------------------------------------------------------------ drill-down
def trend_chart(sym):
    a = B.annual
    t = int(SC.at[sym, "latest_fy"])
    yrs = list(range(t - 4, t + 1))
    fig = make_subplots(rows=1, cols=5, subplot_titles=[f"{n}<br><span style='font-size:10px;color:{MUTED}'>"
                                                        f"{'higher' if hib else 'lower'} is better</span>"
                                                        for _, _, n, hib, _ in RATIOS], horizontal_spacing=0.06)
    uni = B.annual.reset_index()
    for i, (wkey, akey, name, hib, unit) in enumerate(RATIOS, 1):
        w = [a.at[(sym, y), wkey] if (sym, y) in a.index else np.nan for y in yrs]
        yr = [a.at[(sym, y), akey] if (sym, y) in a.index else np.nan for y in yrs]
        med = [uni[(uni.fy == y)][wkey].median() for y in yrs]
        mult = 1 if unit == "x" else 100
        lab = [f"FY{str(y)[2:]}" for y in yrs]
        fig.add_trace(go.Scatter(x=lab, y=np.array(med) * mult, mode="lines", line=dict(color=C_OTHER, width=2, dash="dot"),
                                 name="Universe median (3-yr)", showlegend=(i == 1), hovertemplate="%{y:.2f}<extra>median</extra>"), 1, i)
        if akey != wkey:
            fig.add_trace(go.Scatter(x=lab, y=np.array(yr, dtype=float) * mult, mode="markers",
                                     marker=dict(color=C_EMERGING, size=8, opacity=0.35), name="Single year",
                                     showlegend=(i == 1), hovertemplate="%{y:.2f}<extra>single year</extra>"), 1, i)
        fig.add_trace(go.Scatter(x=lab, y=np.array(w, dtype=float) * mult, mode="lines+markers",
                                 line=dict(color=C_EMERGING, width=2.5), marker=dict(size=7),
                                 name="3-year window (scored)", showlegend=(i == 1),
                                 hovertemplate="%{y:.2f}<extra>3-yr window</extra>"), 1, i)
        fig.update_yaxes(ticksuffix="" if unit == "x" else "%", gridcolor="#f1f0ed", zeroline=True,
                         zerolinecolor=GRID, row=1, col=i)
    fig.update_layout(height=300, margin=dict(l=10, r=10, t=60, b=10), plot_bgcolor=SURF, paper_bgcolor=SURF,
                      legend=dict(orientation="h", y=-0.18, x=0, font=dict(size=11, color=INK2)), font=dict(color=INK2, size=11))
    fig.update_annotations(font=dict(size=12, color=INK))
    return fig


def gate_table(r):
    s = settings()
    def res(flag):
        v = r.get(flag)
        return "–  n/a" if v is None or (isinstance(v, float) and np.isnan(v)) else ("✕  Fail" if v in (True, 1) else "✓  Pass")
    beneish_type = "Hard" if s.beneish_hard else "Soft"
    rows = [
        ("Beneish M-score", beneish_type, fmt_n(r.BENEISH_M, 2), f"> {s.beneish_threshold}", res("F_BENEISH")),
        (f"Altman {r.ALT_MODEL}", "Hard", fmt_n(r.ALTMAN, 2), f"< {r.ALTMAN_CUTOFF}", res("F_ALTMAN")),
        ("Payable days jump", "Soft", f"{fmt_n(r.DPAY_T1)} → {fmt_n(r.DPAY_T)} days", "+20 days (or +25%)", res("F_PAYABLES")),
        ("Capex below depreciation while sales grow", "Soft", f"{fmt_n(r.CAPEX_LOW_YEARS)} of 3 years", "≥ 2 of 3 years", res("F_CAPEX")),
        ("Abnormal discretionary expenses", "Soft", f"percentile {fmt_n(r.DISX_PCT)}", "≤ 10th percentile", res("F_DISX")),
        ("Other income / one-off share of PBT", "Soft", fmt_pct(r.OI_SHARE), "> 25%", res("F_OTHER_INCOME")),
    ]
    d = pd.DataFrame(rows, columns=["Check", "Type", "Value", "Flag if", "Result"])
    return d[["Check", "Result", "Value", "Flag if", "Type"]]


def red_flags(r):
    out = []
    for f, txt in (("F_BENEISH", f"Beneish M {fmt_n(r.BENEISH_M, 2)} signals elevated manipulation likelihood."),
                   ("F_ALTMAN", f"Altman {r.ALT_MODEL} {fmt_n(r.ALTMAN, 2)} is in the distress zone."),
                   ("F_PAYABLES", f"Payable days rose from {fmt_n(r.DPAY_T1)} to {fmt_n(r.DPAY_T)}: suppliers may be financing cash flow."),
                   ("F_CAPEX", "Capex has been below depreciation while sales grew: under-investment can flatter FCF."),
                   ("F_DISX", "Discretionary spending is abnormally low for its sector (possible real earnings management)."),
                   ("F_OTHER_INCOME", f"Other income and one-offs are {fmt_pct(r.OI_SHARE)} of PBT.")):
        if r.get(f) is True or r.get(f) == True:  # noqa: E712
            out.append(("flag", txt))
    for k, mean in BENEISH_MANIP_MEAN.items():
        v = r.get("B_" + k)
        if v is not None and not pd.isna(v) and v > mean:
            out.append(("watch", f"Beneish {k} = {v:.2f}, above the manipulator-sample mean of {mean} (Beneish 1999)."))
    if not pd.isna(r.W_CFO_PAT) and r.W_CFO_PAT < 0.8:
        out.append(("watch", f"3-year CFO/PAT is {r.W_CFO_PAT:.2f}: less than 80% of profit turned into cash."))
    if not pd.isna(r.W_SLOAN) and r.W_SLOAN > 0.10:
        out.append(("watch", f"Sloan accruals average {r.W_SLOAN:.1%}: high-risk band (>10%)."))
    return out


def page_drill():
    opts = list(SC.sort_values("company_name").index)
    q = st.query_params.get("symbol")
    if q in opts and st.session_state.get("_q_used") != q:      # shareable link: /company?symbol=TCS
        st.session_state.sel, st.session_state._q_used = q, q
    if st.session_state.get("sel") not in opts:
        st.session_state.sel = SC.QIS.astype(float).idxmax()
    sym = st.selectbox("Company", opts, index=opts.index(st.session_state.sel), format_func=label)
    if sym != st.session_state.sel:
        select(sym)
        st.rerun()
    st.query_params["symbol"] = sym
    r = SC.loc[sym]
    st.title(r.company_name)
    st.markdown(f"<div class='qis-sub'>{sym} · {r.sector} · latest fiscal year FY{fmt_n(r.latest_fy)} · "
                f"market cap ₹{r.MCAP_NOW:,.0f} cr</div>" if not pd.isna(r.MCAP_NOW) else "</div>", unsafe_allow_html=True)
    b = st.columns([1, 1, 4])
    b[0].badge(r.CLASS, color=CLASS_BADGE.get(r.CLASS, "gray"))
    b[1].badge("Integrity Gate: pass" if r.GATE == "PASS" else "Integrity Gate: fail",
               icon=":material/check:" if r.GATE == "PASS" else ":material/close:",
               color="green" if r.GATE == "PASS" else "red")
    st.markdown(CLASS_HELP.get(r.CLASS, ""))
    n_scored = int(SC.QIS.notna().sum())
    m = st.columns(6)
    m[0].metric("QIS", fmt_n(r.QIS), help="0 when the Integrity Gate fails.")
    m[0].caption(f"Rank {fmt_n(r.QIS_RANK)} of {n_scored}" if not pd.isna(r.QIS) else "not scored")
    m[1].metric("Level", fmt_n(r.LEVEL), help="Percentile of five 3-year cash-quality ratios.")
    m[2].metric("Trajectory", fmt_n(r.TRAJECTORY), help="Improvement vs 3 years ago, ranked within sector, plus consistency.")
    m[3].metric("Re-rating Gap", fmt_n(r.GAP), help="Cheapness on earnings, cash-flow and FCF yield vs own history and sector.")
    m[4].metric("P/E", fmt_x(r.PE_NOW))
    m[5].metric("P/OCF", fmt_x(r.POCF_NOW))

    with st.container(border=True):
        a1, a2, a3 = st.columns([1.3, 2.4, 0.8], vertical_alignment="bottom")
        cur = ACTS.get(sym, {})
        act = a1.segmented_control("Your action", S.ACTION_CHOICES, default=cur.get("action") or None, key=f"dd_act_{sym}")
        note = a2.text_input("Note", value=cur.get("note", ""), placeholder="Why? What to check next?", key=f"dd_note_{sym}")
        if a3.button("Save", type="primary", width="stretch", key=f"dd_save_{sym}"):
            set_action(sym, act, note)
            st.toast(f"{sym}: {act or 'action cleared'}", icon="✅")
            st.rerun()
        if cur:
            st.caption(f"Saved: {cur['action']} · {cur.get('updated', '')}" + (f" · “{cur['note']}”" if cur.get("note") else ""))

    t1, t2, t3, t4, t5 = st.tabs(["5-year quality trend", "Integrity Gate & red flags", "Valuation", "Source data",
                                  "AI explanation & memo"])
    with t5:
        ai_ui.company_panel(sym, SC, B, settings())
    with t1:
        if pd.isna(r.latest_fy):
            st.info("No usable fiscal year.")
        else:
            st.plotly_chart(trend_chart(sym), width="stretch", config={"displayModeBar": False})
            st.caption("Solid line: the 3-year window the score uses. Dots: single years. Dotted: universe median of the 3-year window.")
    with t2:
        c1, c2 = st.columns([1.35, 1])
        with c1:
            st.markdown("**Gate checks**")
            st.dataframe(gate_table(r), hide_index=True, width="stretch")
            st.caption(f"Gate {r.GATE}: any hard flag, or 2+ soft flags, fails the company.")
        with c2:
            st.markdown("**Red flags to investigate**")
            fl = red_flags(r)
            if not fl:
                st.success("No red flags or watch items.", icon="✅")
            for kind, txt in fl:
                st.markdown(f"<div class='qis-item'>{'⚑' if kind == 'flag' else '◦'} {txt}</div>", unsafe_allow_html=True)
            st.caption("⚑ tripped Gate check · ◦ watch item (not part of the Gate)")
        bk = ["DSRI", "GMI", "AQI", "SGI", "DEPI", "SGAI", "LVGI", "TATA"]
        bt = pd.DataFrame({"Index": bk, "Value": [r.get("B_" + k) for k in bk],
                           "Manipulator mean (Beneish 1999)": [BENEISH_MANIP_MEAN[k] for k in bk]})
        with st.expander("Beneish M-score components"):
            st.dataframe(bt, hide_index=True, width="stretch",
                         column_config={"Value": st.column_config.NumberColumn(format="%.3f")})
    with t3:
        v = pd.DataFrame({
            "Measure": ["Earnings yield (1/PE)", "Cash-flow yield (1/P-OCF)", "FCF yield"],
            "Now": [r.EY_NOW, r.CY_NOW, r.FCFY_NOW],
            "Own 5-yr median": [r.EY_HIST_MED, r.CY_HIST_MED, r.FCFY_HIST_MED],
            "Cheaper than own history (0-100)": [r.EY_OWN, r.CY_OWN, r.FCFY_OWN],
            "Vs sector (0-100)": [r.EY_SECTOR, r.CY_SECTOR, r.FCFY_SECTOR]})
        st.dataframe(v, hide_index=True, width="stretch", column_config={
            "Now": st.column_config.NumberColumn(format="percent"),
            "Own 5-yr median": st.column_config.NumberColumn(format="percent"),
            "Cheaper than own history (0-100)": st.column_config.ProgressColumn(min_value=0, max_value=100, format="%.0f"),
            "Vs sector (0-100)": st.column_config.ProgressColumn(min_value=0, max_value=100, format="%.0f")})
        st.caption("Higher yield = cheaper. A high Re-rating Gap means the market has not yet re-rated the company.")
    with t4:
        if not pd.isna(r.latest_fy):
            t = int(r.latest_fy)
            keys = ["SALES", "OP", "OI", "PBT", "PAT", "CFO", "CAPEX", "DEP", "TA", "REC", "INVENTORY", "PAYABLES", "BORR"]
            names = {"SALES": "Sales", "OP": "Operating profit (EBITDA)", "OI": "Other income", "PBT": "Profit before tax",
                     "PAT": "Net profit", "CFO": "Cash from operations", "CAPEX": "Fixed assets purchased", "DEP": "Depreciation",
                     "TA": "Total assets", "REC": "Trade receivables", "INVENTORY": "Inventories",
                     "PAYABLES": "Trade payables", "BORR": "Borrowings"}
            p = B.panel
            src = B.sources[B.sources.symbol == sym].set_index("key")
            rows = []
            for k in keys:
                rec = {"Line item (₹ cr)": names[k],
                       "Screener row": (src.at[k, "parent"] + " › " if k in src.index and src.at[k, "parent"] else "")
                       + (src.at[k, "line_item"] if k in src.index else "")}
                for y in range(t - 4, t + 1):
                    v = p.at[(sym, y), k] if (sym, y) in p.index else np.nan
                    rec[f"FY{y}"] = v
                rows.append(rec)
            st.dataframe(pd.DataFrame(rows), hide_index=True, width="stretch",
                         column_config={f"FY{y}": st.column_config.NumberColumn(format="localized") for y in range(t - 4, t + 1)})
            page = SC.loc[sym]
            url = B.companies.at[sym, "page_url"] if sym in B.companies.index else None
            if url:
                st.markdown(f"Source page: [{url}]({url})  ·  every input's URL and fetch time is on the *Sources* sheet of the calculation workbook.")
        from qis_engine.explain import explain
        try:
            txt = explain(type("R", (), {"scores": B.scores, "panel": B.panel, "annual": B.annual,
                                         "config": S.Config()})(), sym)
            st.download_button("Download calculation trace (.txt)", txt, f"{sym}_qis_trace.txt", icon="⬇️")
        except Exception:  # noqa: BLE001
            pass


# ------------------------------------------------------------------ lenders
def page_lenders():
    st.title("Banks & NBFCs (QIS-L)")
    st.markdown("<div class='qis-sub'>A simpler variant for lenders: profitability, capital and valuation ratios only.</div>",
                unsafe_allow_html=True)
    st.warning("**Limitation:** this is a profitability and valuation screen, not an earnings-quality detector. "
               "Screener's public data has no provisions, capital adequacy (CRAR) or CASA, and shows Net NPA for only "
               "some lenders. Consolidated banks include their insurance subsidiaries. The Gate rarely trips.", icon="⚠️")
    L = B.lenders
    if L is None or L.empty:
        st.info("No lender data in the current snapshot.")
        return
    grp = st.pills("Peer group", ["bank", "non-bank lender"], selection_mode="multi", default=["bank", "non-bank lender"],
                   format_func={"bank": "Banks", "non-bank lender": "NBFCs / other lenders"}.get)
    d = L[L.peer_group.isin(grp or [])].copy().sort_values("QIS_L", ascending=False)
    show = d[["company_name", "peer_group", "QIS_L", "LEVEL", "TRAJECTORY", "GAP", "L_ROA", "L_ROE", "NNPA_LATEST",
              "PB_NOW", "PE_NOW", "GATE"]].copy()
    for c in ("QIS_L", "LEVEL", "TRAJECTORY", "GAP", "L_ROA", "L_ROE", "NNPA_LATEST", "PB_NOW", "PE_NOW"):
        show[c] = pd.to_numeric(show[c], errors="coerce")
    show["L_ROA"] *= 100
    show["L_ROE"] *= 100
    show["company_name"] = show.company_name.str.replace(" Ltd.", "", regex=False)
    show["peer_group"] = show.peer_group.map({"bank": "Bank", "non-bank lender": "NBFC / other"})
    show = show.set_index("company_name")
    show.index.name = "Company"
    st.dataframe(show, width="stretch", height=38 + 35 * len(show), column_config={
        "company_name": st.column_config.TextColumn("Company", width="medium"),
        "peer_group": "Peer group",
        "QIS_L": st.column_config.ProgressColumn("QIS-L", min_value=0, max_value=100, format="%.0f"),
        "LEVEL": st.column_config.NumberColumn("Level", format="%.0f"),
        "TRAJECTORY": st.column_config.NumberColumn("Traj.", format="%.0f"),
        "GAP": st.column_config.NumberColumn("Gap", format="%.0f"),
        "L_ROA": st.column_config.NumberColumn("ROA 3-yr", format="%.2f%%"),
        "L_ROE": st.column_config.NumberColumn("ROE 3-yr", format="%.1f%%"),
        "NNPA_LATEST": st.column_config.NumberColumn("Net NPA %", format="%.2f"),
        "PB_NOW": st.column_config.NumberColumn("P/B", format="%.1fx"),
        "PE_NOW": st.column_config.NumberColumn("P/E", format="%.1fx"),
        "GATE": "Gate"})
    st.caption("Net NPA % shows 'None' where Screener does not publish it. IREDA and Tata Capital lack enough history "
               "for a Trajectory score. Gate detail: "
               + "; ".join(f"{i}: {r}" for i, r in d.GATE_REASON.items() if r != "no flags") or "no lender trips a flag.")


# ------------------------------------------------------------------ actions
def page_actions():
    st.title("My actions")
    st.markdown("<div class='qis-sub'>Watchlist, Deep-dive and Avoid decisions, saved in dashboard/actions.json.</div>",
                unsafe_allow_html=True)
    if not ACTS:
        st.info("No actions yet. Use the action buttons on the Overview or a company drill-down.")
        return
    rows = []
    for s, a in ACTS.items():
        r = SC.loc[s] if s in SC.index else None
        rows.append({"Symbol": s, "Company": r.company_name if r is not None else s, "Action": a["action"],
                     "Note": a.get("note", ""), "Updated": a.get("updated", ""),
                     "Class now": r.CLASS if r is not None else "–", "Gate now": r.GATE if r is not None else "–",
                     "QIS now": r.QIS if r is not None else np.nan})
    d = pd.DataFrame(rows)
    alerts = d[((d.Action.isin(["Watchlist", "Deep-dive"])) & (d["Gate now"] == "FAIL"))]
    for _, a in alerts.iterrows():
        st.error(f"**{a.Company}** is on your {a.Action} list but now **fails the Integrity Gate**.", icon="🚩")
    for act in S.ACTION_CHOICES:
        g = d[d.Action == act]
        st.markdown(f"#### {act} ({len(g)})")
        if g.empty:
            st.caption("None.")
            continue
        st.dataframe(g.drop(columns=["Action"]), hide_index=True, width="stretch", column_config={
            "QIS now": st.column_config.ProgressColumn(min_value=0, max_value=100, format="%.0f")})
    st.download_button("Download actions (.csv)", d.to_csv(index=False).encode(), "qis_actions.csv", "text/csv", icon="⬇️")
    with st.expander("Remove an action"):
        s = st.selectbox("Company", list(ACTS), format_func=label)
        if st.button("Remove"):
            set_action(s, None)
            st.rerun()


# ------------------------------------------------------------------ method & evidence
def page_method():
    st.title("Method & evidence")
    c1, c2 = st.columns([1, 1.15])
    with c1:
        st.markdown("""
**QIS = Integrity Gate × (35% Level + 35% Trajectory + 30% Re-rating Gap)**. Each pillar is 0–100.

* **Level**: universe percentiles of five 3-year ratios: CFO/PAT, Sloan accruals, CFO/EBITDA, core profit
  share (excluding other income), and incremental ROIC.
* **Trajectory**: each ratio's 3-year window now vs 3 years ago, ranked within the NSE sector, plus how many of
  the last 5 years improved.
* **Re-rating Gap**: earnings, cash-flow and FCF yields vs the company's own last 5 year-ends and its sector.
* **Integrity Gate**:
  * Hard flags: Beneish M > −2.22; Altman distress.
  * Soft flags (2 fail the Gate): payable-days jump, capex below depreciation while growing, abnormal
    discretionary expenses, other income above 25% of PBT.

Source: Screener.in public consolidated statements. Every number is traceable in the calculation workbook.
""")
    with c2:
        st.markdown("**What the validation showed** (point-in-time back-test, Sep 2020–Sep 2025)")
        ev = pd.DataFrame([
            ("Next-year CFO/PAT, top vs bottom quintile", "+0.29", "6 of 6 years"),
            ("12-month excess return, top vs bottom quintile", "−3.4%", "3 of 6 years"),
            ("Same, Gate-pass companies only", "+8.8%", "5 of 6 (not signif.)"),
            ("Trajectory pillar alone", "no signal", "–"),
            ("Known cases flagged before the event", "2 of 4", "see note")],
            columns=["Test", "Result", "Years"])
        st.dataframe(ev, hide_index=True, width="stretch", column_config={"Test": st.column_config.TextColumn(width="large")})
        st.caption("Cases: ZEEL (2017–18) and Kore Digital (2025–26) were flagged before their events; Coffee Day (2017–18) "
                   "and ZEEL (before the 2023 SEBI order) were missed. Biases: today's Nifty 200 list applied to past years "
                   "(survivorship), restated financials, 6 cohorts only, price-only returns. Details in the validation report.")
    st.markdown("#### Downloads")
    d1, d2, d3 = st.columns(3)
    downloads(d1)
    for (name, path), col in zip(S.DOCS.items(), (d2, d3)):
        if os.path.exists(path):
            with open(path, "rb") as f:
                col.download_button(name, f.read(), os.path.basename(path), "text/markdown", icon="📄", width="stretch")


def page_ai():
    ai_ui.page(SC, B, settings(), open_company)


def open_company(sym):
    select(sym)
    st.switch_page(PAGES["drill"])


PAGES = {
    "overview": st.Page(page_overview, title="Overview", icon=":material/dashboard:", default=True),
    "drill": st.Page(page_drill, title="Company drill-down", icon=":material/search:", url_path="company"),
    "lenders": st.Page(page_lenders, title="Banks & NBFCs", icon=":material/account_balance:", url_path="lenders"),
    "ai": st.Page(page_ai, title="AI analyst", icon=":material/auto_awesome:", url_path="ai"),
    "actions": st.Page(page_actions, title="My actions", icon=":material/bookmark:", url_path="actions"),
    "method": st.Page(page_method, title="Method & evidence", icon=":material/menu_book:", url_path="method"),
}
nav = st.navigation(list(PAGES.values()), position="top")
sidebar()
nav.run()
