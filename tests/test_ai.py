"""Tests for the AI layer: number checker, fallbacks, correction round, logging.
No network or API key needed – a fake transport stands in for the Anthropic API.

    python -m pytest tests/test_ai.py -q
"""
import json
import os
import re
import sys

import pandas as pd
import pytest

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, ROOT)

from qis_ai.client import AIClient, AILog  # noqa: E402
from qis_ai.facts import FactPack, display, ordinal  # noqa: E402
from qis_ai.features import (Context, anomaly_briefing, apply_spec, deep_dive_memo, detect_anomalies,  # noqa: E402
                             explain_improvement, nl_screen, parse_query_rules, screen_frame, validate_spec)
from qis_ai.verify import numbers_in, strip_tags, verify  # noqa: E402


# ------------------------------------------------------------------ fixtures
@pytest.fixture
def fp():
    p = FactPack("test")
    p.add("3-yr CFO/PAT", 1.647103, "x", key="CP")            # F1 1.65x
    p.add("Sloan accruals", -0.076784, "pct", key="SL")       # F2 -7.7%
    p.add("Change in CFO/EBITDA", 0.17925, "pp")              # F3 +17.9 pp
    p.add("Market cap", 58908, "cr")                          # F4 ₹58,908 cr
    p.add("QIS", 73.556504, "score")                          # F5 73.6
    p.add("Sector percentile", 76.47, "pctl")                 # F6 76th percentile
    p.add("Years improved", 4, "count")                       # F7 4
    p.add("Beneish M", -2.59111, "num")                       # F8 -2.59
    p.add("Payable days", 44, "days")                         # F9 44 days
    return p


@pytest.fixture(scope="module")
def ctx():
    from dashboard import service as S
    from qis_engine.config import Config
    try:
        b = S.load_bundle()
    except RuntimeError:
        pytest.skip("no snapshot / database available")
    return Context(S.apply_settings(b.scores, S.Settings()), b.annual, b.panel, Config(), b.data_as_of)


@pytest.fixture
def log(tmp_path):
    return AILog(str(tmp_path / "log.jsonl"))


def facts_from_prompt(prompt):
    return re.findall(r"^\[(F\d+)\] (.+?): (.+)$", prompt, re.M)


def good_writer(kwargs):
    """Fake model that only copies facts (what a compliant model does)."""
    user = kwargs["messages"][0]["content"]
    fs = facts_from_prompt(user)[:4]
    text = "Verdict for FY2026 over the last 5 years. " + " ".join(f"{lab} is {disp} [{fid}]." for fid, lab, disp in fs)
    return {"text": text, "usage": {"input_tokens": 1000, "output_tokens": 100}, "stop_reason": "end_turn"}


def make_inventor(times):
    """Fake model that invents a number `times` times, then complies."""
    state = {"n": 0}

    def f(kwargs):
        state["n"] += 1
        if state["n"] <= times:
            return {"text": "Revenue will grow 23.7% next year and margins hit 41.2% [F1].",
                    "usage": {"input_tokens": 1000, "output_tokens": 50}, "stop_reason": "end_turn"}
        return good_writer(kwargs)
    f.state = state
    return f


# ------------------------------------------------------------------ display / facts
def test_display_formats():
    assert display(0.0768, "pct") == "7.7%"
    assert display(-0.025, "pp") == "-2.5 pp"
    assert display(1.647, "x") == "1.65x"
    assert display(58908, "cr") == "₹58,908 cr"
    assert display(76.4, "pctl") == "76th percentile"
    assert [ordinal(n) for n in (1, 2, 3, 11, 12, 13, 21, 22, 101)] == \
        ["1st", "2nd", "3rd", "11th", "12th", "13th", "21st", "22nd", "101st"]


def test_missing_values_are_not_facts():
    p = FactPack("t")
    assert p.add("x", float("nan"), "x") is None
    assert p.add("y", None, "pct") is None
    assert p.missing == ["x", "y"] and not p.facts
    assert "NOT AVAILABLE" in p.to_prompt()


# ------------------------------------------------------------------ verifier
def test_exact_and_cited(fp):
    v = verify("CFO/PAT is 1.65x [F1] and Sloan is -7.7% [F2].", fp)
    assert v.ok and v.counts() == {"verified": 2}


def test_coarser_rounding_accepted_wrong_rounding_rejected(fp):
    assert verify("CFO/PAT about 1.6x [F1]", fp).ok
    assert verify("QIS of 74 [F5]", fp).ok
    bad = verify("CFO/PAT about 1.7x [F1]", fp)
    assert not bad.ok and bad.failures[0].status == "miscited"


def test_uncited_numbers_matched_or_rejected(fp):
    v = verify("Market cap is ₹58,908 cr and payable days are 44 days.", fp)
    assert v.ok and v.counts()["matched"] == 2
    v = verify("Market cap is ₹61,000 cr.", fp)
    assert not v.ok and v.failures[0].status == "unverified"


def test_indian_grouping_and_thousands_rounding(fp):
    assert verify("Market cap ₹58,908 crore", fp).ok
    assert verify("Market cap of about ₹59,000 cr", fp).ok


def test_sign_rules(fp):
    assert verify("CFO/EBITDA rose by 17.9 pp [F3]", fp).ok               # unsigned magnitude ok
    assert verify("Sloan accruals fell to 7.7% [F2]", fp).ok             # magnitude ok
    assert not verify("Beneish M-score of +2.59 [F8]", fp).ok            # explicit wrong sign
    assert verify("Beneish M-score of −2.59 [F8]", fp).ok                # unicode minus


def test_miscited_fact(fp):
    v = verify("QIS is 4 [F5]", fp)
    assert not v.ok and v.failures[0].status == "miscited" and v.failures[0].fact_id == "F7"


def test_unit_mismatch_rejected(fp):
    assert not verify("CFO/PAT was 1.65% [F1]", fp).ok


def test_structural_numbers(fp):
    txt = ("## 1. Bottom line\nIn FY2026, over the 3-yr window and the last 5 years (2021–2026), "
           "it ranks in the Nifty 200 top-10; improved in 4 of the last 5 years.")
    v = verify(txt, fp)
    assert v.ok, v.summary()
    assert v.counts().get("structural", 0) >= 5


def test_ordinals_and_percentiles(fp):
    assert verify("the change ranks at the 76th percentile [F6] of its sector", fp).ok
    assert not verify("the change ranks at the 90th percentile of its sector", fp).ok


def test_unknown_fact_id(fp):
    v = verify("QIS is 73.6 [F99]", fp)
    assert not v.ok and v.bad_refs == ["F99"]


def test_query_numbers_allowed(fp):
    assert not verify("QIS above 55", fp).ok
    assert verify("QIS above 55", fp, allowed_numbers=numbers_in("show QIS > 55")).ok


def test_word_quantities_warned(fp):
    v = verify("Cash flow doubled.", fp)
    assert v.ok and v.warnings


def test_strip_tags(fp):
    assert strip_tags("CFO/PAT 1.65x [F1] and [F2, F3] done") == "CFO/PAT 1.65x and done"


# ------------------------------------------------------------------ client / fallback / log
def test_no_key_template_and_logged(ctx, log):
    cl = AIClient(api_key="", log=log)
    assert not cl.available and "not set" in cl.status()
    r = explain_improvement("APLAPOLLO", ctx, cl)
    assert r.mode == "template" and r.verification.ok
    rec = log.read()[-1]
    assert rec["feature"] == "explain" and rec["sent_to_model"] is False and rec["fact_pack"]


def test_ai_path_compliant_model(ctx, log):
    cl = AIClient(api_key="sk-test-SECRET123", log=log, transport=good_writer)
    r = explain_improvement("APLAPOLLO", ctx, cl)
    assert r.mode == "ai" and r.verification.ok and r.is_ai
    rec = log.read()[-1]
    assert rec["attempts"][0]["usage"]["input_tokens"] == 1000
    assert "SECRET123" not in json.dumps(rec)                 # key never logged
    assert "FACT PACK" in rec["user_prompt"] and "STRICT DATA RULES" in rec["system_prompt"]


def test_invented_number_corrected_once(ctx, log):
    inv = make_inventor(1)
    cl = AIClient(log=log, transport=inv)
    r = deep_dive_memo("APLAPOLLO", ctx, cl)
    assert r.mode == "ai-corrected" and r.verification.ok
    rec = log.read()[-1]
    assert rec["attempts"][0]["check"].startswith("FAIL") and "23.7%" in rec["attempts"][0]["check"]
    assert len(rec["attempts"]) == 2


def test_invented_twice_falls_back_to_template(ctx, log):
    cl = AIClient(log=log, transport=make_inventor(5))
    r = explain_improvement("APLAPOLLO", ctx, cl)
    assert r.mode == "template-fallback" and r.verification.ok
    assert "23.7%" in r.rejected_draft and "23.7%" not in r.text
    assert log.read()[-1]["mode"] == "template-fallback"


def test_api_error_falls_back(ctx, log):
    def boom(kwargs):
        raise ConnectionError("network down")
    r = explain_improvement("WIPRO", ctx, AIClient(log=log, transport=boom))
    assert r.mode == "template-fallback" and "ConnectionError" in r.note
    assert log.read()[-1]["error"].startswith("ConnectionError")


def test_model_receives_only_fact_pack_numbers(ctx, log):
    seen = {}

    def spy(kwargs):
        seen.update(kwargs)
        return good_writer(kwargs)
    explain_improvement("APLAPOLLO", ctx, AIClient(log=log, transport=spy))
    prompt = seen["messages"][0]["content"]
    fact_part, task = prompt.split("\n\nTASK:\n")
    # every number in the prompt's fact lines is one of the fact displays
    lines = [ln for ln in fact_part.splitlines() if ln.startswith("[F")]
    assert lines and all(re.match(r"^\[F\d+\] .+: .+$", ln) for ln in lines)
    assert not re.search(r"\d+\.\d", task)                     # task text carries no data numbers


# ------------------------------------------------------------------ screening
def test_rule_parser_capital_goods(ctx):
    sectors = sorted(ctx.sc.sector.dropna().unique())
    spec = parse_query_rules("emerging quality in capital goods", sectors, ctx.cfg)
    assert spec["sectors"] == ["Capital Goods"] and spec["classes"] == ["Emerging Quality"]
    res = apply_spec(spec, screen_frame(ctx.sc))
    assert len(res) > 0 and set(res.sector) == {"Capital Goods"} and set(res["class"]) == {"Emerging Quality"}


def test_rule_parser_thresholds(ctx):
    sectors = sorted(ctx.sc.sector.dropna().unique())
    spec = parse_query_rules("clean IT names with QIS above 55 and P/E below 40, top 5", sectors, ctx.cfg)
    assert spec["sectors"] == ["Information Technology"] and spec["gate"] == "PASS" and spec["limit"] == 5
    f = {x["field"]: (x["op"], x["value"]) for x in spec["filters"]}
    assert f["QIS"] == (">=", 55) and f["PE_X"] == ("<=", 40)
    res = apply_spec(spec, screen_frame(ctx.sc))
    assert len(res) <= 5 and (res.QIS >= 55).all() and (res.PE_X <= 40).all()


def test_validate_spec_rejects_invented_threshold(ctx):
    sectors = sorted(ctx.sc.sector.dropna().unique())
    spec = {"sectors": ["Capital Goods"], "classes": [], "gate": "ANY", "sort_by": "QIS", "limit": 10,
            "filters": [{"field": "MCAP_CR", "op": ">=", "value": 20000}]}
    assert validate_spec(spec, sectors, allowed=[50, 40, 15])
    assert not validate_spec(spec, sectors, allowed=[20000])


def test_ai_screen_with_correction(ctx, log):
    calls = {"n": 0}

    def screener(kwargs):
        calls["n"] += 1
        assert kwargs["tool_choice"]["name"] == "apply_screen"
        assert "FACT PACK" not in json.dumps(kwargs["messages"])        # no company data sent
        bad = {"interpretation": "Large capital goods names", "sectors": ["Capital Goods"], "classes": [],
               "gate": "ANY", "filters": [{"field": "MCAP_CR", "op": ">=", "value": 20000}],
               "sort_by": "QIS", "descending": True, "limit": 10}
        good = {"interpretation": "Emerging Quality companies in Capital Goods", "sectors": ["Capital Goods"],
                "classes": ["Emerging Quality"], "gate": "ANY", "filters": [], "sort_by": "QIS",
                "descending": True, "limit": 15, "unsupported": ""}
        return {"tool_input": bad if calls["n"] == 1 else good, "usage": {"input_tokens": 500, "output_tokens": 80}}
    r = nl_screen("emerging quality in capital goods", ctx, AIClient(log=log, transport=screener))
    assert r.mode == "ai-corrected" and calls["n"] == 2
    assert set(r.data["class"]) == {"Emerging Quality"} and r.verification.ok
    rec = log.read()[-1]
    assert rec["attempts"][0]["problems"] and not rec["attempts"][1]["problems"]


def test_screen_without_key(ctx, log):
    r = nl_screen("cheap improving healthcare", ctx, AIClient(api_key="", log=log))
    assert r.mode == "template" and r.spec["sectors"] == ["Healthcare"]
    assert {f["field"] for f in r.spec["filters"]} == {"TRAJECTORY", "GAP"}
    assert r.verification.ok


# ------------------------------------------------------------------ anomalies
def test_anomalies_detected_and_briefing_verified(ctx, log):
    an = detect_anomalies(ctx)
    assert not an.empty and {"symbol", "theme", "severity", "facts"} <= set(an.columns)
    assert an.severity.is_monotonic_decreasing
    r = anomaly_briefing(ctx, AIClient(api_key="", log=log), top=12)
    assert r.verification.ok and r.mode == "template"
    r2 = anomaly_briefing(ctx, AIClient(log=log, transport=good_writer), top=12)
    assert r2.mode == "ai" and r2.verification.ok


def test_appendix_export(ctx, tmp_path):
    from qis_ai.appendix import build_markdown, export
    lg = AILog(str(tmp_path / "l.jsonl"))
    explain_improvement("APLAPOLLO", ctx, AIClient(log=lg, transport=make_inventor(1)))
    nl_screen("emerging quality in capital goods", ctx, AIClient(api_key="", log=lg))
    out = export(lg, str(tmp_path))
    md = open(out["markdown"], encoding="utf-8").read()
    assert out["n"] == 2 and "Automatic number check" in md and "attempt 1" in md and "System prompt" in md
    assert pd.read_excel(out["xlsx"], sheet_name="Calls").shape[0] == 2
    assert "No AI calls" in build_markdown([])
