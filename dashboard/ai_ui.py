"""Streamlit UI for the AI layer (AI analyst page + drill-down panel).

The model is only called when the user presses a button; results are cached in
the session so reruns don't spend tokens. Every call is logged by qis_ai.
"""
from __future__ import annotations

import io
import json
import os
import sys

import pandas as pd
import streamlit as st

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, ROOT)

from qis_ai import AIClient, Context  # noqa: E402
from qis_ai.appendix import build_markdown, log_frame  # noqa: E402
from qis_ai.features import (ANOMALY_THEMES, SCREEN_FIELDS, anomaly_briefing, deep_dive_memo,  # noqa: E402
                             describe_spec, detect_anomalies, explain_improvement, nl_screen)
from qis_engine.config import Config  # noqa: E402

EXAMPLES = ["Emerging quality in capital goods",
            "Clean IT companies with QIS above 55",
            "Cheap improving healthcare names",
            "Fake improvers with high Beneish scores, top 10"]
MODE_COLOR = {"ai": "blue", "ai-corrected": "blue", "template": "gray", "template-fallback": "orange"}


@st.cache_resource
def get_client() -> AIClient:
    return AIClient()


def config_for(s) -> Config:
    tot = s.w_level + s.w_traj + s.w_gap
    wl, wt, wg = (s.w_level / tot, s.w_traj / tot, s.w_gap / tot) if tot > 0 else (1 / 3, 1 / 3, 1 / 3)
    return Config(w_level=wl, w_traj=wt, w_gap=wg, beneish_threshold=s.beneish_threshold)


def context(SC, B, s) -> Context:
    return Context(SC, B.annual, B.panel, config_for(s), str(B.data_as_of))


def _cache():
    return st.session_state.setdefault("ai_cache", {})


def run_cached(key: tuple, fn, refresh: bool = False):
    c = _cache()
    if refresh or key not in c:
        with st.spinner("Writing… (numbers are checked against the data before display)"):
            c[key] = fn()
    return c[key]


def status_line(where=None):
    cl = get_client()
    where = where or st
    if cl.available:
        where.markdown(f"<div class='qis-small'>AI: <b>{cl.model}</b> via Anthropic API<br>"
                       "Every number is checked against the data.</div>", unsafe_allow_html=True)
    else:
        where.markdown("<div class='qis-small'>AI: <b>template mode</b> – set <code>ANTHROPIC_API_KEY</code> "
                       "and restart to enable AI-written text.</div>", unsafe_allow_html=True)


def _demote(md: str) -> str:
    """Display-only: shrink Markdown headings so a memo sits inside the page hierarchy."""
    import re
    return re.sub(r"(?m)^(#{1,2}) ", lambda m: "#" * (len(m.group(1)) + 2) + " ", md)


def render(res, key: str, download_name: str | None = None, facts_title: str | None = None):
    v = res.verification
    c = st.columns([1.5, 2.2, 1.3], vertical_alignment="center")
    c[0].badge(res.badge(), color=MODE_COLOR.get(res.mode, "gray"),
               icon=":material/auto_awesome:" if res.is_ai else ":material/description:")
    checked = v.counts().get("verified", 0) + v.counts().get("matched", 0)
    if v.ok:
        c[1].badge(f"Numbers verified: {checked} of {checked} match the data", color="green", icon=":material/check:")
    else:
        c[1].badge(f"Number check failed: {len(v.failures)} unverified", color="red", icon=":material/close:")
    show_ids = c[2].toggle("Show fact IDs", key=f"ids_{key}", help="Each number cites the fact it came from.")
    if res.note and res.mode != "template":
        st.caption(res.note)
    with st.container(border=True):
        st.markdown(_demote(res.text if show_ids else res.clean))
    if download_name:
        st.download_button("Download (.md)", res.clean, download_name, "text/markdown", icon="⬇️", key=f"dl_{key}")
    e1, e2 = st.columns(2)
    with e1.expander("Number check details"):
        rows = pd.DataFrame(v.rows())
        if rows.empty:
            st.caption("No numbers in the text.")
        else:
            st.dataframe(rows[["number", "status", "fact", "fact value", "fact label", "note"]], hide_index=True,
                         width="stretch", height=min(400, 38 + 35 * len(rows)))
        st.caption("verified = cited fact matches · matched = equals a fact (uncited) · structural = years, window "
                   "lengths, list numbers · unverified/miscited = fails.")
        for w in v.warnings:
            st.warning(w)
    with e2.expander(f"{facts_title or 'Facts available to the model'} ({len(res.fact_pack.facts)})"):
        fp = pd.DataFrame(res.fact_pack.records())
        if not fp.empty:
            st.dataframe(fp[["id", "label", "display"]], hide_index=True, width="stretch", height=300)
        if res.fact_pack.context:
            st.caption(" · ".join(res.fact_pack.context[:12]))
    if res.rejected_draft:
        with st.expander("Rejected AI draft (failed the number check – not shown above)"):
            st.markdown(res.rejected_draft)
    st.caption(f"Logged as `{res.log_id}` in the AI-usage log.")


# ------------------------------------------------------------------ drill-down panel
def company_panel(sym: str, SC, B, s, banner: bool = True):
    ctx = context(SC, B, s)
    cl = get_client()
    if banner and not cl.available:
        st.info("Template mode: no `ANTHROPIC_API_KEY` found, so the text below is built by rules from the same "
                "numbers. With a key, the model writes it and the same number check applies.", icon="ℹ️")
    b1, b2, b3 = st.columns([1.3, 1.3, 2.4])
    skey = (sym, repr(s), ctx.data_as_of)
    go_exp = b1.button("Why did quality change?", icon=":material/psychology:", key=f"ai_exp_{sym}", width="stretch")
    go_memo = b2.button("One-page memo", icon=":material/article:", key=f"ai_memo_{sym}", width="stretch")
    regen = b3.checkbox("Regenerate (ignore cached result)", key=f"ai_regen_{sym}")
    if go_exp:
        st.session_state[f"ai_view_{sym}"] = "explain"
        run_cached(("explain",) + skey, lambda: explain_improvement(sym, ctx, cl), regen)
    if go_memo:
        st.session_state[f"ai_view_{sym}"] = "memo"
        run_cached(("memo",) + skey, lambda: deep_dive_memo(sym, ctx, cl), regen)
    view = st.session_state.get(f"ai_view_{sym}")
    res = _cache().get((view,) + skey) if view else None
    if res is None:
        st.caption("Press a button to generate. The model sees only the numbers listed under *Facts available to "
                   "the model*; anything else it writes is rejected by the number check.")
        return
    render(res, f"{view}_{sym}", f"{sym}_QIS_memo.md" if view == "memo" else None)


# ------------------------------------------------------------------ AI analyst page
def page(SC, B, s, open_company):
    st.title("AI analyst")
    st.markdown("<div class='qis-sub'>Plain-English screening, explanations, memos and an anomaly scan – written "
                "from the QIS numbers only, with every figure checked against the data.</div>", unsafe_allow_html=True)
    cl = get_client()
    ctx = context(SC, B, s)
    if not cl.available:
        st.info(f"**Template mode** ({cl.status()}). Everything works offline with rule-based text; set the "
                "environment variable `ANTHROPIC_API_KEY` and restart the dashboard to let the model write.",
                icon="ℹ️")
    t1, t2, t3, t4 = st.tabs(["Screen in plain English", "Explain & memo", "Anomaly scan", "AI log & appendix"])

    with t1:
        st.pills("Examples", EXAMPLES, key="ai_ex", label_visibility="collapsed",
                 on_change=lambda: st.session_state.update(ai_q_input=st.session_state.get("ai_ex") or ""))
        q = st.text_input("What are you looking for?", placeholder="e.g. emerging quality in capital goods",
                          key="ai_q_input")
        if st.button("Run screen", type="primary", icon=":material/filter_alt:", disabled=not q.strip()):
            st.session_state.ai_q = q
            st.session_state.ai_screen_key = ("screen", q.strip(), repr(s), ctx.data_as_of)
            run_cached(st.session_state.ai_screen_key, lambda: nl_screen(q.strip(), ctx, cl), True)
        k = st.session_state.get("ai_screen_key")
        res = _cache().get(k) if k else None
        if res is not None:
            interp = res.spec.get("interpretation", "")
            if interp and not interp.startswith("Screen:"):
                st.markdown(f"**Understood as:** {interp}")
            st.caption("Filter applied by Python: " + describe_spec(res.spec) +
                       ("" if res.is_ai else " (keyword parser – no model call)"))
            if res.spec.get("unsupported"):
                st.caption("Not applied: " + res.spec["unsupported"])
            render(res, "screen", facts_title="Numbers in this summary – the screen model sees none")
            d = res.data
            if d is not None and len(d):
                extra = [f["field"] for f in res.spec.get("filters") or [] if f["field"] not in
                         ("QIS", "LEVEL", "TRAJECTORY", "GAP")]
                cols = ["company", "sector", "class", "gate", "QIS", "LEVEL", "TRAJECTORY", "GAP"] + extra
                ev = st.dataframe(d[cols], width="stretch", on_select="rerun", selection_mode="single-row",
                                  key="ai_screen_tbl",
                                  column_config={c: st.column_config.NumberColumn(format="%.1f")
                                                 for c in ["QIS", "LEVEL", "TRAJECTORY", "GAP"] + extra})
                st.caption("Select a row to open the company drill-down.")
                if ev.selection.rows:
                    st.session_state.pop("ai_screen_tbl", None)
                    open_company(d.index[ev.selection.rows[0]])

    with t2:
        opts = list(SC[SC.QIS.notna()].sort_values("QIS", ascending=False).index)
        cur = st.session_state.get("sel")
        sym = st.selectbox("Company", opts, index=opts.index(cur) if cur in opts else 0,
                           format_func=lambda x: f"{SC.at[x, 'company_name']} ({x}) – {SC.at[x, 'CLASS']}",
                           key="ai_company")
        company_panel(sym, SC, B, s, banner=False)

    with t3:
        an_key = ("anoms", repr(s), ctx.data_as_of)
        an = _cache().get(an_key)
        if an is None:
            an = _cache()[an_key] = detect_anomalies(ctx)
        if an.empty:
            st.success("No anomalies with the current rules.")
        else:
            m = st.columns(3)
            m[0].metric("Anomalies", len(an))
            m[1].metric("Companies affected", an.symbol.nunique())
            m[2].metric("Themes", an.theme.nunique())
            themes = st.multiselect("Theme", list(ANOMALY_THEMES.values()), placeholder="All themes", key="ai_an_th")
            view = an[an.theme_label.isin(themes)] if themes else an
            tbl = view.assign(evidence=view.facts.apply(lambda fs: "; ".join(
                f"{lab}: {_fmt(v, u)}" for lab, v, u in fs)),
                company=view.company.str.replace(r"\s+Ltd\.?$", "", regex=True))[
                ["company", "theme_label", "evidence", "class", "gate", "severity"]]
            ev = st.dataframe(tbl.rename(columns={"theme_label": "theme"}), hide_index=True, width="stretch",
                              height=360, on_select="rerun", selection_mode="single-row", key="ai_an_tbl",
                              column_config={"severity": st.column_config.ProgressColumn(min_value=0, max_value=6,
                                                                                         format="%.1f", width="small"),
                                             "company": st.column_config.TextColumn(width="medium"),
                                             "theme": st.column_config.TextColumn(width="medium"),
                                             "evidence": st.column_config.TextColumn(width="large")})
            if ev.selection.rows:
                st.session_state.pop("ai_an_tbl", None)
                open_company(view.symbol.iloc[ev.selection.rows[0]])
            st.caption("Detected by Python rules (profit vs cash, payables, receivables, other income, capex, distress, "
                       "robust z-score outliers). Screening prompts, not findings.")
            c1, c2 = st.columns([1.2, 3])
            top = c2.slider("Anomalies to include in the briefing", 5, 25, 15, key="ai_an_top")
            if c1.button("Write briefing", type="primary", icon=":material/auto_awesome:"):
                st.session_state.ai_brief_key = ("brief", top) + an_key
                run_cached(st.session_state.ai_brief_key, lambda: anomaly_briefing(ctx, cl, top), True)
            bk = st.session_state.get("ai_brief_key")
            if bk and bk in _cache():
                render(_cache()[bk], "brief", "QIS_anomaly_briefing.md")

    with t4:
        log_tab(cl)


def _fmt(v, u):
    from qis_ai.facts import display
    try:
        return display(v, u)
    except (TypeError, ValueError):
        return "–"


def log_tab(cl: AIClient):
    recs = cl.log.read()
    shown = os.path.relpath(cl.log.path, ROOT) if os.path.abspath(cl.log.path).startswith(ROOT) else cl.log.path
    st.markdown(f"Every AI or template call is appended to `{shown}` with the system "
                "prompt, the fact pack sent, each model output, the number-check result, tokens and latency. "
                "The API key is never logged.")
    if cl.log.write_error:
        st.warning(f"Log folder is read-only ({cl.log.write_error}); entries are kept for this session only.")
    df = log_frame(recs)
    d1, d2, d3 = st.columns(3)
    d1.download_button("AI-usage appendix (.md)", build_markdown(recs), "AI_Usage_Appendix.md", "text/markdown",
                       icon="📄", width="stretch", disabled=not recs)
    buf = io.BytesIO()
    if recs:
        with pd.ExcelWriter(buf, engine="openpyxl") as w:
            df.to_excel(w, sheet_name="Calls", index=False)
    d2.download_button("Call log (.xlsx)", buf.getvalue(), "AI_Usage_Log.xlsx",
                       "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", icon="📊",
                       width="stretch", disabled=not recs)
    d3.download_button("Raw log (.jsonl)", "\n".join(json.dumps(r, ensure_ascii=False, default=str) for r in recs),
                       "ai_log.jsonl", "application/json", icon="🧾", width="stretch", disabled=not recs)
    method = os.path.join(ROOT, "AI_LAYER.md")
    if os.path.exists(method):
        with open(method, "rb") as f:
            st.download_button("How the AI layer works (AI_LAYER.md)", f.read(), "AI_LAYER.md", "text/markdown",
                               icon="📘")
    if df.empty:
        st.caption("No calls logged yet.")
        return
    m = st.columns(4)
    m[0].metric("Calls logged", len(df))
    m[1].metric("Sent to the model", int(df.sent_to_model.fillna(False).astype(bool).sum()))
    m[2].metric("First drafts failing the check", int(df.first_attempt_check.fillna("").str.startswith("FAIL").sum()))
    m[3].metric("Tokens (in / out)", f"{int(df.input_tokens.sum()):,} / {int(df.output_tokens.sum()):,}")
    show = df.iloc[::-1][["timestamp_utc", "feature", "subject", "mode", "attempts", "number_check", "model", "log_id"]]
    ev = st.dataframe(show, hide_index=True, width="stretch", height=min(360, 40 + 35 * len(show)), on_select="rerun",
                      selection_mode="single-row", key="ai_log_tbl",
                      column_config={"number_check": st.column_config.TextColumn(width="large")})
    if ev.selection.rows:
        lid = show.log_id.iloc[ev.selection.rows[0]]
        rec = next(r for r in recs if r.get("log_id") == lid)
        st.markdown(f"**{rec.get('feature')} – {rec.get('subject')}** · {rec.get('timestamp')} · mode {rec.get('mode')}")
        a, b = st.columns(2)
        with a.expander("Prompt sent", expanded=True):
            st.code(rec.get("user_prompt", ""), language=None, wrap_lines=True, height=360)
        with b.expander("Output shown", expanded=True):
            st.markdown(rec.get("final_output", ""))
        for att in rec.get("attempts") or []:
            with st.expander(f"Model attempt {att.get('attempt')} – {att.get('check') or att.get('problems')}"):
                st.code(att.get("output") or json.dumps(att.get("tool_input"), indent=2), language=None,
                        wrap_lines=True)
