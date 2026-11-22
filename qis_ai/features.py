"""The four AI features. Each returns an AIResult and writes one log record.

  explain_improvement(sym)  plain-language "why did quality improve?"
  deep_dive_memo(sym)       one-page memo
  nl_screen(query)          natural-language screening -> structured filter
  anomaly_briefing()        universe anomalies (detected in Python) + narrative

Data rule: the model receives ONLY the fact pack (numbers computed by the QIS
engine). Every output is number-checked (verify.py). If the check fails the
model gets one correction round; if it still fails, the template text is shown
and the rejected draft is kept in the log.
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass, field

import numpy as np
import pandas as pd

from .client import AIClient, sha
from .facts import ACTION_RULE, CLASS_RULES, METRICS, SHORT, FactPack, company_facts, config_facts, _isnum, _true
from .verify import Verification, numbers_in, strip_tags, verify

GLOSSARY = """GLOSSARY (definitions only):
- QIS (Quality Inflection Score) = Integrity Gate (1 pass / 0 fail) x (weighted Level + Trajectory + Re-rating Gap), 0-100.
- Level: how good earnings quality is now (3-yr windows of CFO/PAT, Sloan accruals, CFO/EBITDA, core profit share excluding other income, incremental ROIC), ranked against the universe.
- Trajectory: how much those metrics improved versus three years earlier, ranked within the sector, plus how consistently they improved year by year.
- Re-rating Gap: how cheap the stock is on cash-flow multiples (cash yield, FCF yield, earnings yield) versus its own history and its sector. High = quality not yet priced in.
- Integrity Gate: forensic checks (Beneish M-score, Altman distress, payable-days jump, capex below depreciation while sales grow, other-income dependence, abnormal cuts to discretionary expenses).
- Sloan accruals: (profit - operating cash flow - investing cash flow) / average total assets; lower = more of profit backed by cash.
- Classes: Emerging Quality, Established Quality, Value Trap, Deteriorating Glamour, Fake Improver, Insufficient data."""

RULES = """You are the AI analyst inside the QIS tool, writing for a portfolio manager who screens Nifty 200 companies for improving earnings quality that the market has not yet priced.

STRICT DATA RULES – an automatic checker enforces them:
1. The FACT PACK is your only source of numbers. Never use outside knowledge of this company's financials, share price, news, guidance, management or events.
2. Every number you write must come from a numeric fact, copied as displayed (you may round to fewer decimals), followed immediately by its fact ID in square brackets, e.g. "3-yr CFO/PAT rose to 1.65x [F23]".
3. Do not calculate anything new: no differences, ratios, sums, averages, growth rates, multiples of other numbers or rankings unless that exact number is a fact. Compare in words instead ("above the sector median").
4. Do not write numbers in words ("doubled", "three times") – use the facts or plain qualitative words.
5. If something is not in the facts, write "not in the data". Do not guess.
6. No price targets, return forecasts or buy/sell advice. You may quote the tool's own action rule.
7. Years such as FY2026 and window lengths such as "3-yr" are fine without IDs.
8. Plain English, short sentences, Markdown. Explain jargon in a few words the first time."""


@dataclass
class AIResult:
    feature: str
    subject: str
    mode: str                     # ai | ai-corrected | template | template-fallback
    text: str                     # with [F#] tags
    verification: Verification
    fact_pack: FactPack
    model: str = ""
    status: str = ""
    note: str = ""
    rejected_draft: str = ""
    log_id: str = ""
    data: object = None           # feature-specific payload (screen results, anomaly table …)
    spec: dict = field(default_factory=dict)

    @property
    def clean(self) -> str:
        return strip_tags(self.text)

    @property
    def is_ai(self) -> bool:
        return self.mode.startswith("ai")

    def badge(self) -> str:
        src = {"ai": "AI-written", "ai-corrected": "AI-written (corrected once)",
               "template": "Template text (no API key)", "template-fallback": "Template text (AI output rejected or failed)"}
        return src.get(self.mode, self.mode)


@dataclass
class Context:
    sc: pd.DataFrame        # scores indexed by symbol (after dashboard settings)
    annual: pd.DataFrame
    panel: pd.DataFrame
    cfg: object
    data_as_of: str = ""


# ====================================================================== core loop
def _feedback(ver: Verification) -> str:
    lines = [f"- '{t.text}': {t.note or 'not in the fact pack'}" for t in ver.failures]
    lines += [f"- unknown fact ID {b}" for b in ver.bad_refs]
    return ("The automatic number check FAILED for these numbers:\n" + "\n".join(lines) +
            "\nRewrite the complete answer. Use only numbers that appear in the fact pack, copied as displayed, "
            "each followed by its [F#] ID. Replace any other number with words. Do not compute new numbers.")


def _run_text(client: AIClient, feature: str, subject: str, fp: FactPack, task: str, template: str,
              max_tokens: int = 1400, allowed_numbers=None) -> AIResult:
    system = RULES + "\n\n" + GLOSSARY
    user = fp.to_prompt() + "\n\nTASK:\n" + task
    t_ver = verify(template, fp, allowed_numbers)
    rec = {"feature": feature, "subject": subject, "model": client.model, "client_status": client.status(),
           "system_prompt_sha": sha(system), "system_prompt": system, "user_prompt": user,
           "fact_pack": fp.records(), "template_output": template, "template_check": t_ver.summary(),
           "attempts": []}
    res = AIResult(feature, subject, "template", template, t_ver, fp, client.model, client.status())
    if not client.available:
        res.note = "AI not configured: " + client.status()
        rec.update(mode="template", sent_to_model=False, final_output=template, final_check=t_ver.summary())
        res.log_id = client.log.write(rec)["log_id"]
        return res
    messages = [{"role": "user", "content": user}]
    try:
        for attempt in (1, 2):
            out = client.complete(system, messages, max_tokens=max_tokens)
            ver = verify(out["text"], fp, allowed_numbers)
            rec["attempts"].append({"attempt": attempt, "messages_sent": len(messages), "output": out["text"],
                                    "check": ver.summary(), "check_rows": ver.rows(), "warnings": ver.warnings,
                                    "usage": out["usage"], "latency_s": out["latency_s"],
                                    "stop_reason": out["stop_reason"], "model": out["model"]})
            if ver.ok:
                res = AIResult(feature, subject, "ai" if attempt == 1 else "ai-corrected", out["text"], ver, fp,
                               out["model"], client.status())
                if out["stop_reason"] == "max_tokens":
                    res.note = "Output reached the length limit and may be cut short."
                break
            if attempt == 1:
                messages += [{"role": "assistant", "content": out["text"]},
                             {"role": "user", "content": _feedback(ver)}]
            else:
                res.mode = "template-fallback"
                res.rejected_draft = out["text"]
                res.note = "AI draft rejected by the number check twice – showing template text. " + ver.summary()
    except Exception as e:  # noqa: BLE001 – network/API errors must never break the dashboard
        res.mode = "template-fallback"
        res.note = f"AI call failed ({type(e).__name__}: {str(e)[:200]}) – showing template text."
        rec["error"] = f"{type(e).__name__}: {str(e)[:500]}"
    rec.update(mode=res.mode, sent_to_model=True, final_output=res.text, final_check=res.verification.summary(),
               note=res.note)
    res.log_id = client.log.write(rec)["log_id"]
    return res


# ====================================================================== 1. explain improvement
def _improved(key: str, r) -> bool | None:
    d = r.get("D_" + key)
    if not _isnum(d):
        return None
    return d > 0   # engine convention: D_ is the improvement (Sloan sign already flipped)


def _template_explain(sym: str, r, fp: FactPack, cfg) -> str:
    name = r.company_name
    c = fp.cite
    traj = r.TRAJECTORY
    if not _isnum(traj):
        verdict = f"**{name}** does not have enough history to measure a change in earnings quality."
    elif traj >= cfg.t_improving:
        verdict = (f"**{name}'s earnings quality has improved**: its Trajectory score is {c('TRAJECTORY')} "
                   f"against an 'improving' threshold of {c('CFG_t_improving')}.")
    elif traj < cfg.t_deteriorating:
        verdict = (f"**{name}'s earnings quality has not improved – it has weakened**: Trajectory is {c('TRAJECTORY')}, "
                   f"below the 'deteriorating' threshold of {c('CFG_t_deteriorating')}.")
    else:
        verdict = (f"**{name}'s earnings quality is broadly flat**: Trajectory is {c('TRAJECTORY')}, between the "
                   f"'deteriorating' ({c('CFG_t_deteriorating')}) and 'improving' ({c('CFG_t_improving')}) thresholds.")
    order = sorted(METRICS, key=lambda m: -(r.get("PD_" + m[0]) if _isnum(r.get("PD_" + m[0])) else -1))
    up, down = [], []
    for key, lab, *_ in order:
        imp = _improved(key, r)
        if imp is None:
            continue
        verb = "fell" if key == "W_SLOAN" else "rose"
        if not imp:
            verb = "rose" if key == "W_SLOAN" else "fell"
        line = (f"**{SHORT[key]}** {verb} from {c(key + '_BASE')} to {c(key)} (3-yr windows); it improved in "
                f"{c('CONS_' + key)} of the last 5 years, and the change ranks at the {c('PD_' + key)} of its sector.")
        if key == "W_SLOAN":
            line += " Lower accruals mean more of reported profit is backed by cash."
        (up if imp else down).append("- " + line)
    parts = [verdict, ""]
    if up:
        parts += ["**What improved** (strongest sector-relative change first)", *up, ""]
    if down:
        parts += ["**What did not improve**", *down, ""]
    if fp.has("G_CFO") and fp.has("G_PAT"):
        rel = "faster than" if r_get(fp, "G_CFO") > r_get(fp, "G_PAT") else "slower than"
        parts += [f"Cash from operations over the latest 3 years grew {c('G_CFO')} versus {c('G_PAT')} for profit – "
                  f"cash grew {rel} earnings.", ""]
    flags = _flag_list(r)
    parts += ["**Caveats**",
              f"- Integrity Gate: **{r.GATE}**" + (f" – flags: {', '.join(flags)}." if flags else " – no flags raised."),
              f"- Class: **{r.CLASS}**. Tool action rule: {ACTION_RULE.get(r.CLASS, 'n/a')}.",
              "- Scores are rule-based screens on reported (Screener.in) data; they flag where to look, not conclusions."]
    return "\n".join(parts)


def r_get(fp: FactPack, key: str) -> float:
    return fp.keys[key].value


def _flag_list(r) -> list:
    out = []
    for k, lab in (("F_BENEISH", "Beneish M-score above threshold"), ("F_ALTMAN", "Altman distress zone"),
                   ("F_PAYABLES", "jump in payable days"), ("F_CAPEX", "capex below depreciation while sales grow"),
                   ("F_OTHER_INCOME", "high other-income share"), ("F_DISX", "abnormally low discretionary expenses")):
        if _true(r.get(k)):
            out.append(lab)
    return out


def explain_improvement(sym: str, ctx: Context, client: AIClient) -> AIResult:
    r = ctx.sc.loc[sym]
    fp = company_facts(sym, ctx.sc, ctx.annual, ctx.panel, ctx.cfg)
    task = (f"Explain in plain language WHY {r.company_name}'s earnings quality improved. If the facts show it did "
            "not improve, say so plainly and explain what changed instead. 180-260 words. Structure:\n"
            "1) One-sentence verdict.\n2) **What improved** – 2-4 bullets, the drivers with the strongest sector-relative "
            "change first; say in words what each metric means for a reader.\n3) **What did not improve** – bullets, "
            "if any.\n4) **Caveats** – Integrity Gate flags, class and the tool's action rule, data gaps.\n"
            "Cite every number with its [F#] ID.")
    return _run_text(client, "explain", sym, fp, task, _template_explain(sym, r, fp, ctx.cfg), 1200)


# ====================================================================== 2. deep-dive memo
VERIFY_QUESTIONS = {
    "F_BENEISH": "Which Beneish components drive the high M-score (receivables, margins, asset quality, accruals) and are they explained in the notes?",
    "F_ALTMAN": "Is the balance sheet under stress – debt maturities, covenants, refinancing plans?",
    "F_PAYABLES": "Did cash flow benefit from stretching suppliers? Check payable days, supplier finance and reverse factoring disclosures.",
    "F_CAPEX": "Is capex below depreciation a temporary pause or under-investment that flatters free cash flow?",
    "F_OTHER_INCOME": "What is in other income – treasury income, one-off gains, subsidiary dividends?",
    "F_DISX": "Were discretionary expenses (advertising, R&D, staff) cut to protect margins?",
}


def _template_memo(sym: str, r, fp: FactPack, ctx: Context) -> str:
    c = fp.cite
    t = int(r.latest_fy) if _isnum(r.latest_fy) else None
    flags = _flag_list(r)
    lines = [f"# {r.company_name} ({sym}) — QIS deep-dive memo",
             f"*{r.sector} · latest fiscal year FY{t} · data: Screener.in, scored by the QIS engine*", "",
             "## 1. Bottom line",
             f"- Class **{r.CLASS}**, Integrity Gate **{r.GATE}**, QIS {c('QIS')} (rank {c('RANK')} of {c('N_SCORED')}).",
             f"- Level {c('LEVEL')}, Trajectory {c('TRAJECTORY')}, Re-rating Gap {c('GAP')} "
             f"(universe medians {c('UMED_LEVEL')}, {c('UMED_TRAJECTORY')}, {c('UMED_GAP')}).",
             f"- Tool action rule: **{ACTION_RULE.get(r.CLASS, 'n/a')}**.", "",
             "## 2. Quality level today",
             f"- Cash conversion: 3-yr CFO/PAT {c('W_CFO_PAT')} and CFO/EBITDA {c('W_CFO_EBITDA')} "
             f"({c('P_W_CFO_PAT')} and {c('P_W_CFO_EBITDA')} of the universe).",
             f"- Accruals: 3-yr Sloan ratio {c('W_SLOAN')}; core profit share {c('W_CORE')}; "
             f"incremental ROIC {c('W_ROIIC')}.", "",
             "## 3. Trajectory – what is changing"]
    for key, lab, *_ in METRICS:
        imp = _improved(key, r)
        if imp is None:
            continue
        lines.append(f"- {SHORT[key]}: {c(key + '_BASE')} → {c(key)} "
                     f"({'better' if imp else 'worse'}; improved in {c('CONS_' + key)} of the last 5 years).")
    if fp.has("G_CFO") and fp.has("G_PAT") and fp.has("G_SALES"):
        lines.append(f"- Latest 3 years vs previous 3: sales {c('G_SALES')}, profit {c('G_PAT')}, operating cash flow {c('G_CFO')}.")
    lines += ["", "## 4. Re-rating gap – is it priced in?",
              f"- Market cap {c('MCAP_NOW')}; P/E {c('PE_NOW')}; price/operating cash flow {c('POCF_NOW')}.",
              f"- Cash yield {c('CY_NOW')} vs own 5-yr median {c('CY_HIST_MED')} ({c('CY_OWN')} of own history); "
              f"FCF yield {c('FCFY_NOW')} vs {c('FCFY_HIST_MED')}.",
              f"- Against the sector: cash yield at the {c('CY_SECTOR')}, FCF yield at the {c('FCFY_SECTOR')} "
              "(higher = cheaper).", "",
              "## 5. Integrity Gate and red flags",
              f"- Result **{r.GATE}** – hard flags {c('HARD_FLAGS')}, soft flags {c('SOFT_FLAGS')} "
              f"(fails at {c('SOFT_FAIL_N')} soft flags or any hard flag).",
              f"- Beneish M-score {c('BENEISH_M')} vs threshold {c('BENEISH_T')}; Altman score {c('ALTMAN')} vs "
              f"distress cut-off {c('ALTMAN_CUTOFF')}.",
              f"- Payable days {c('DPAY_T1')} → {c('DPAY_T')}; other income {c('OI_SHARE')} of PBT "
              f"(limit {c('OI_MAX')}); discretionary expenses at the {c('DISX_PCT')} of the sector (flag below the {c('DISX_T')}).",
              f"- Flags raised: {', '.join(flags) if flags else 'none'}.", "",
              "## 6. What to verify before acting"]
    qs = [VERIFY_QUESTIONS[k] for k in VERIFY_QUESTIONS if _true(r.get(k))]
    qs += ["Read the cash-flow statement notes: is operating cash flow helped by working-capital release that can reverse?",
           "Check related-party transactions, contingent liabilities and auditor remarks in the latest annual report.",
           "Compare segment reporting with the consolidated numbers – does the improvement come from the core business?",
           "Confirm the latest quarter has not reversed the trend shown in annual data."]
    lines += [f"- {q}" for q in qs[:6]]
    lines += ["", "## 7. Data and limitations",
              "- Annual consolidated data from Screener.in public pages; latest fiscal year as shown above. "
              "Valuation uses the latest cached market cap.",
              "- QIS is a rule-based screen. It does not see notes to accounts, governance events or news; a pass is "
              "not a clean bill of health."]
    return "\n".join(lines)


def deep_dive_memo(sym: str, ctx: Context, client: AIClient) -> AIResult:
    r = ctx.sc.loc[sym]
    fp = company_facts(sym, ctx.sc, ctx.annual, ctx.panel, ctx.cfg)
    task = (f"Write a one-page deep-dive memo (450-600 words, Markdown) on {r.company_name} for the portfolio manager. "
            f"Start with the title line '# {r.company_name} ({sym}) — QIS deep-dive memo'. Sections:\n"
            "## 1. Bottom line (class, gate, QIS and the tool's action rule – 2-3 bullets)\n"
            "## 2. Quality level today\n## 3. Trajectory – what is changing and why it matters\n"
            "## 4. Re-rating gap – is it priced in?\n## 5. Integrity Gate and red flags (each triggered flag in plain words)\n"
            "## 6. What to verify before acting (4-6 specific diligence questions for the annual report or management; "
            "no numbers unless they are facts)\n## 7. Data and limitations\n"
            "Cite every number with its [F#] ID. Be balanced: give the bear case as clearly as the bull case.")
    return _run_text(client, "memo", sym, fp, task, _template_memo(sym, r, fp, ctx), 2200)


# ====================================================================== 3. natural-language screening
SCREEN_FIELDS = {
    # field: (description, unit, function(sc) -> series in display units)
    "QIS": ("QIS score 0-100", "score", lambda s: s.QIS),
    "LEVEL": ("Quality Level score 0-100", "score", lambda s: s.LEVEL),
    "TRAJECTORY": ("Quality Trajectory score 0-100", "score", lambda s: s.TRAJECTORY),
    "GAP": ("Re-rating Gap score 0-100 (higher = cheaper vs history and sector)", "score", lambda s: s.GAP),
    "CONSISTENCY_PCT": ("% of metric-years improved in the last 5 years", "%", lambda s: s.CONSISTENCY),
    "CFO_PAT_3Y_X": ("3-yr cumulative CFO/PAT, x", "x", lambda s: s.W_CFO_PAT),
    "CFO_EBITDA_3Y_PCT": ("3-yr cumulative CFO/EBITDA, %", "%", lambda s: s.W_CFO_EBITDA * 100),
    "SLOAN_3Y_PCT": ("3-yr average Sloan accruals, % (lower = better)", "%", lambda s: s.W_SLOAN * 100),
    "CORE_SHARE_3Y_PCT": ("3-yr core profit share, %", "%", lambda s: s.W_CORE * 100),
    "ROIIC_3Y_PCT": ("3-yr incremental ROIC, %", "%", lambda s: s.W_ROIIC * 100),
    "PE_X": ("P/E, x (loss-makers excluded)", "x", lambda s: s.PE_NOW.where(s.PE_NOW > 0)),
    "P_OCF_X": ("Price / operating cash flow, x", "x", lambda s: s.POCF_NOW.where(s.POCF_NOW > 0)),
    "FCF_YIELD_PCT": ("Free-cash-flow yield, %", "%", lambda s: s.FCFY_NOW * 100),
    "CASH_YIELD_PCT": ("CFO yield, %", "%", lambda s: s.CY_NOW * 100),
    "MCAP_CR": ("Market cap, ₹ crore", "cr", lambda s: s.MCAP_NOW),
    "BENEISH_M": ("Beneish M-score (higher = more manipulation risk)", "num", lambda s: s.BENEISH_M),
    "ALTMAN_Z": ("Altman Z / Z'' score (lower = more distress)", "num", lambda s: s.ALTMAN),
    "OTHER_INCOME_PCT": ("Other income as % of PBT", "%", lambda s: s.OI_SHARE * 100),
    "SOFT_FLAGS": ("Number of soft integrity flags", "count", lambda s: s.SOFT_FLAGS),
}
CLASSES = ["Emerging Quality", "Established Quality", "Value Trap", "Deteriorating Glamour", "Fake Improver",
           "Insufficient data"]
SECTOR_ALIASES = {
    r"capital goods|cap goods|industrials?|engineering|defen[cs]e": "Capital Goods",
    r"\bIT\b|information technology|software|tech\b|technology": "Information Technology",
    r"pharma|healthcare|health care|hospitals?": "Healthcare",
    r"\bautos?\b|automobiles?|auto components|auto ancillar": "Automobile and Auto Components",
    r"fmcg|consumer staples|fast moving": "Fast Moving Consumer Goods",
    r"metals?|mining|steel": "Metals & Mining",
    r"\bpower\b|utilit": "Power",
    r"\boil\b|\bgas\b|energy|refin": "Oil Gas & Consumable Fuels",
    r"cement|construction materials|building materials": "Construction Materials",
    r"realty|real estate": "Realty",
    r"chemicals?": "Chemicals",
    r"telecom": "Telecommunication",
    r"durables": "Consumer Durables",
    r"consumer services|retail|e-?commerce|hotels?": "Consumer Services",
    r"textiles?": "Textiles",
    r"\bconstruction\b(?! materials)|infrastructure|\binfra\b": "Construction",
    r"\bservices\b(?<!consumer services)": "Services",
}
CLASS_ALIASES = {r"emerging": "Emerging Quality", r"established": "Established Quality",
                 r"value trap": "Value Trap", r"glamour|deteriorat": "Deteriorating Glamour",
                 r"fake improver|fake": "Fake Improver"}
FIELD_ALIASES = {r"qis": "QIS", r"level|quality level": "LEVEL", r"trajectory": "TRAJECTORY",
                 r"re-?rating gap|\bgap\b": "GAP", r"p/?e\b|pe ratio": "PE_X", r"p/?ocf|price to cash": "P_OCF_X",
                 r"fcf yield|free cash flow yield": "FCF_YIELD_PCT", r"cash yield": "CASH_YIELD_PCT",
                 r"market cap|mcap": "MCAP_CR", r"beneish|m-?score": "BENEISH_M", r"altman|z-?score": "ALTMAN_Z",
                 r"cfo/?pat|cash conversion": "CFO_PAT_3Y_X", r"cfo/?ebitda": "CFO_EBITDA_3Y_PCT",
                 r"sloan|accruals": "SLOAN_3Y_PCT", r"roiic|incremental roic": "ROIIC_3Y_PCT",
                 r"other income": "OTHER_INCOME_PCT", r"consistency": "CONSISTENCY_PCT"}
OPS = {r">=|at least|minimum|min\.?|not less than": ">=", r">|above|over|greater than|more than|higher than|exceeding": ">=",
       r"<=|at most|maximum|max\.?|not more than": "<=", r"<|below|under|less than|lower than": "<="}


def screen_frame(sc: pd.DataFrame) -> pd.DataFrame:
    df = pd.DataFrame(index=sc.index)
    df["company"] = sc.company_name.str.replace(r"\s+Ltd\.?$", "", regex=True)
    df["sector"] = sc.sector
    df["class"] = sc.CLASS
    df["gate"] = sc.GATE
    for k, (_d, _u, fn) in SCREEN_FIELDS.items():
        df[k] = pd.to_numeric(fn(sc), errors="coerce")
    return df


def screen_tool(sectors: list) -> dict:
    return {
        "name": "apply_screen",
        "description": "Apply a screen to the QIS universe. Only fields listed are available. The tool runs the "
                       "screen on the data; you never see company figures.",
        "input_schema": {
            "type": "object",
            "properties": {
                "interpretation": {"type": "string", "description": "One sentence restating the request as a screen, "
                                   "with no numbers except thresholds the user typed or the default thresholds given."},
                "sectors": {"type": "array", "items": {"type": "string", "enum": sectors},
                            "description": "Empty = all sectors."},
                "classes": {"type": "array", "items": {"type": "string", "enum": CLASSES},
                            "description": "Empty = all classes."},
                "gate": {"type": "string", "enum": ["PASS", "FAIL", "ANY"]},
                "filters": {"type": "array", "items": {"type": "object", "properties": {
                    "field": {"type": "string", "enum": list(SCREEN_FIELDS)},
                    "op": {"type": "string", "enum": [">=", "<="]},
                    "value": {"type": "number"}}, "required": ["field", "op", "value"]}},
                "sort_by": {"type": "string", "enum": list(SCREEN_FIELDS)},
                "descending": {"type": "boolean"},
                "limit": {"type": "integer", "minimum": 1, "maximum": 50},
                "unsupported": {"type": "string", "description": "Parts of the request the available fields cannot "
                                "express (e.g. promoter holding, news). Empty if none."},
            },
            "required": ["interpretation", "sectors", "classes", "gate", "filters", "sort_by", "descending", "limit"],
        },
    }


def _default_numbers(cfg) -> dict:
    return {"improving Trajectory": cfg.t_improving, "deteriorating Trajectory": cfg.t_deteriorating,
            "cheap Re-rating Gap": cfg.g_cheap, "high Level": cfg.l_high, "default result limit": 15}


def screen_system(sectors: list, cfg) -> str:
    fields = "\n".join(f"- {k}: {d}" for k, (d, _u, _f) in SCREEN_FIELDS.items())
    d = _default_numbers(cfg)
    return (
        "You translate a portfolio manager's screening request into a call to the apply_screen tool for the QIS "
        "tool (Nifty 200 non-financial companies). You receive NO company data and must not mention any company "
        "figures.\n\nRules:\n"
        "1. Use only thresholds the user typed, or these defaults for vague words: 'improving'/'inflection' -> "
        f"TRAJECTORY >= {d['improving Trajectory']:g}; 'deteriorating' -> TRAJECTORY <= {d['deteriorating Trajectory']:g}; "
        f"'cheap'/'not priced in'/'undervalued' -> GAP >= {d['cheap Re-rating Gap']:g}; 'high quality' -> LEVEL >= "
        f"{d['high Level']:g}. Never invent any other threshold. If the user gives no number for something "
        "(e.g. 'large caps'), do not filter on it and mention it in 'unsupported'.\n"
        "2. 'Emerging quality', 'value trap' etc. are classes – use the classes field.\n"
        "3. 'Clean', 'no red flags', 'passes the gate' -> gate PASS. 'Red flags', 'manipulation risk' -> gate FAIL.\n"
        f"4. Default sort QIS descending; default limit {d['default result limit']} unless the user asks for a number.\n"
        "5. Banks and NBFCs are not in this universe – if asked, say so in 'unsupported'.\n\n"
        f"SECTORS: {', '.join(sectors)}\nCLASSES: {', '.join(CLASSES)}\nFIELDS:\n{fields}\n\n{CLASS_RULES}")


def parse_query_rules(query: str, sectors: list, cfg) -> dict:
    """Keyword parser used when no API key is set (or the AI spec is invalid)."""
    q = query or ""
    ql = q.lower()
    spec = {"sectors": [], "classes": [], "gate": "ANY", "filters": [], "sort_by": "QIS", "descending": True,
            "limit": 15, "unsupported": "", "interpretation": ""}
    for rx, sec in SECTOR_ALIASES.items():
        flags = 0 if r"\bIT\b" in rx and re.search(r"\bIT\b", q) else re.I
        if re.search(rx, q, flags) and sec in sectors and sec not in spec["sectors"]:
            if sec == "Services" and "Consumer Services" in spec["sectors"]:
                continue
            spec["sectors"].append(sec)
    for rx, cl in CLASS_ALIASES.items():
        if re.search(rx, ql) and cl not in spec["classes"]:
            spec["classes"].append(cl)
    if re.search(r"\bclean\b|no red flags?|pass(es|ing)? the gate|gate pass", ql):
        spec["gate"] = "PASS"
    elif re.search(r"red flags?|manipulat|gate fail|fail(s|ing)? the gate", ql):
        spec["gate"] = "FAIL"
    used = set()
    for frx, field in FIELD_ALIASES.items():
        for orx, op in OPS.items():
            m = re.search(rf"(?:{frx})\s*(?:score|ratio|of)?\s*(?:is\s*)?(?:{orx})\s*(-?\d+(?:\.\d+)?)", ql)
            if m and field not in used:
                spec["filters"].append({"field": field, "op": op, "value": float(m.group(1))})
                used.add(field)
    if not spec["classes"]:
        if re.search(r"improv|inflect", ql) and "TRAJECTORY" not in used:
            spec["filters"].append({"field": "TRAJECTORY", "op": ">=", "value": cfg.t_improving})
        if re.search(r"cheap|undervalued|not priced|re-?rating", ql) and "GAP" not in used:
            spec["filters"].append({"field": "GAP", "op": ">=", "value": cfg.g_cheap})
        if re.search(r"high[- ]quality|quality leaders?", ql) and "LEVEL" not in used:
            spec["filters"].append({"field": "LEVEL", "op": ">=", "value": cfg.l_high})
    m = re.search(r"\btop\s*(\d+)\b|\b(\d+)\s+(?:companies|names|stocks)\b", ql)
    if m:
        spec["limit"] = max(1, min(50, int(m.group(1) or m.group(2))))
    if re.search(r"cheapest", ql):
        spec["sort_by"] = "GAP"
    unsup = []
    if re.search(r"\bbanks?\b|nbfc|lenders?|financials?\b", ql):
        unsup.append("banks/NBFCs are scored separately (QIS-L page), not in this screen")
    if re.search(r"large[- ]?caps?|mid[- ]?caps?|small[- ]?caps?", ql) and "MCAP_CR" not in used:
        unsup.append("size bucket without a market-cap number")
    spec["unsupported"] = "; ".join(unsup)
    return spec


def validate_spec(spec: dict, sectors: list, allowed: list) -> list:
    """Return a list of problems (empty = valid). Thresholds must come from the
    user's text or the documented defaults."""
    errs = []
    if not isinstance(spec, dict):
        return ["spec is not an object"]
    for s in spec.get("sectors") or []:
        if s not in sectors:
            errs.append(f"unknown sector '{s}'")
    for c in spec.get("classes") or []:
        if c not in CLASSES:
            errs.append(f"unknown class '{c}'")
    if spec.get("gate", "ANY") not in ("PASS", "FAIL", "ANY"):
        errs.append("gate must be PASS/FAIL/ANY")
    for f in spec.get("filters") or []:
        if f.get("field") not in SCREEN_FIELDS:
            errs.append(f"unknown field '{f.get('field')}'")
        if f.get("op") not in (">=", "<="):
            errs.append(f"bad operator '{f.get('op')}'")
        try:
            v = float(f.get("value"))
        except (TypeError, ValueError):
            errs.append(f"non-numeric threshold for {f.get('field')}")
            continue
        if not any(abs(abs(v) - abs(a)) < 1e-9 for a in allowed):
            errs.append(f"threshold {v:g} for {f.get('field')} is neither in the request nor a documented default")
    if spec.get("sort_by", "QIS") not in SCREEN_FIELDS:
        errs.append("bad sort field")
    try:
        lim = int(spec.get("limit", 15))
        if lim < 1 or lim > 50:
            errs.append("limit out of range")
    except (TypeError, ValueError):
        errs.append("bad limit")
    return errs


def apply_spec(spec: dict, frame: pd.DataFrame) -> pd.DataFrame:
    d = frame.copy()
    if spec.get("sectors"):
        d = d[d.sector.isin(spec["sectors"])]
    if spec.get("classes"):
        d = d[d["class"].isin(spec["classes"])]
    if spec.get("gate") in ("PASS", "FAIL"):
        d = d[d.gate == spec["gate"]]
    for f in spec.get("filters") or []:
        col, v = f["field"], float(f["value"])
        d = d[d[col] >= v] if f["op"] == ">=" else d[d[col] <= v]
    d = d.sort_values(spec.get("sort_by", "QIS"), ascending=not spec.get("descending", True), na_position="last")
    return d.head(int(spec.get("limit", 15)))


def describe_spec(spec: dict) -> str:
    parts = []
    parts.append("sectors: " + (", ".join(spec["sectors"]) if spec.get("sectors") else "all"))
    parts.append("classes: " + (", ".join(spec["classes"]) if spec.get("classes") else "all"))
    if spec.get("gate") in ("PASS", "FAIL"):
        parts.append(f"gate {spec['gate']}")
    for f in spec.get("filters") or []:
        parts.append(f"{f['field']} {f['op']} {float(f['value']):g}")
    parts.append(f"sorted by {spec.get('sort_by', 'QIS')} {'high→low' if spec.get('descending', True) else 'low→high'}, "
                 f"top {int(spec.get('limit', 15))}")
    return "; ".join(parts)


def _screen_summary(spec: dict, res: pd.DataFrame, frame: pd.DataFrame, fp: FactPack) -> str:
    n = fp.add("Companies matching the screen", len(res), "count", key="N_MATCH")
    lines = [f"**{n.display} [{n.id}] companies match** ({describe_spec(spec)})."]
    if spec.get("unsupported"):
        lines.append(f"Not applied: {spec['unsupported']}.")
    for i, (sym, row) in enumerate(res.head(5).iterrows(), 1):
        q = fp.add(f"{sym} QIS", row.QIS, "score")
        lv = fp.add(f"{sym} Level", row.LEVEL, "score")
        tr = fp.add(f"{sym} Trajectory", row.TRAJECTORY, "score")
        gp = fp.add(f"{sym} Re-rating Gap", row.GAP, "score")
        cite = lambda f: f"{f.display} [{f.id}]" if f else "n/a"   # noqa: E731
        lines.append(f"- **{row.company}** ({row['class']}, gate {row.gate}): QIS {cite(q)}, Level {cite(lv)}, "
                     f"Trajectory {cite(tr)}, Gap {cite(gp)}")
    if len(res) == 0:
        lines.append("No company meets every condition – try removing a filter or widening the sector.")
    return "\n".join(lines)


def nl_screen(query: str, ctx: Context, client: AIClient) -> AIResult:
    frame = screen_frame(ctx.sc)
    sectors = sorted(ctx.sc.sector.dropna().unique().tolist())
    d = _default_numbers(ctx.cfg)
    allowed = numbers_in(query) + list(d.values())
    system = screen_system(sectors, ctx.cfg)
    tool = screen_tool(sectors)
    rec = {"feature": "screen", "subject": query, "model": client.model, "client_status": client.status(),
           "system_prompt_sha": sha(system), "system_prompt": system, "user_prompt": query,
           "tool_schema": tool, "attempts": [], "fact_pack": []}
    rule_spec = parse_query_rules(query, sectors, ctx.cfg)
    spec, mode, note = rule_spec, "template", ""
    if client.available:
        messages = [{"role": "user", "content": f"Screening request: {query}"}]
        try:
            for attempt in (1, 2):
                out = client.complete(system, messages, max_tokens=800, tools=[tool],
                                      tool_choice={"type": "tool", "name": "apply_screen"})
                cand = out["tool_input"] or {}
                errs = validate_spec(cand, sectors, allowed)
                # interpretation text must not contain numbers beyond the request/defaults
                ifp = FactPack("screen defaults")
                for lab, v in d.items():
                    ifp.add(lab, v, "num" if lab != "default result limit" else "count")
                iver = verify(str(cand.get("interpretation", "")) + " " + str(cand.get("unsupported", "")), ifp,
                              allowed_numbers=allowed)
                if not iver.ok:
                    errs += [f"number '{t.text}' in the interpretation is not from the request" for t in iver.failures]
                rec["attempts"].append({"attempt": attempt, "tool_input": cand, "problems": errs,
                                        "usage": out["usage"], "latency_s": out["latency_s"], "model": out["model"]})
                if not errs:
                    spec, mode = cand, ("ai" if attempt == 1 else "ai-corrected")
                    break
                messages += [{"role": "assistant", "content": [{"type": "tool_use", "id": f"toolu_{attempt}",
                                                                 "name": "apply_screen", "input": cand}]},
                             {"role": "user", "content": [{"type": "tool_result", "tool_use_id": f"toolu_{attempt}",
                                                           "is_error": True,
                                                           "content": "Invalid screen: " + "; ".join(errs) +
                                                                      ". Call apply_screen again following the rules."}]}]
            else:
                mode, note = "template-fallback", "AI screen spec failed validation twice – used the keyword parser."
        except Exception as e:  # noqa: BLE001
            mode, note = "template-fallback", f"AI call failed ({type(e).__name__}) – used the keyword parser."
            rec["error"] = f"{type(e).__name__}: {str(e)[:500]}"
    else:
        note = "AI not configured: " + client.status() + " – keyword parser used."
    spec = {**rule_spec, **{k: v for k, v in spec.items() if v is not None}}
    if not spec.get("interpretation"):
        spec["interpretation"] = "Screen: " + describe_spec(spec)
    res = apply_spec(spec, frame)
    fp = FactPack(f"Screen results for: {query}")
    text = _screen_summary(spec, res, frame, fp)
    ver = verify(text, fp, allowed_numbers=allowed)
    out = AIResult("screen", query, mode, text, ver, fp, client.model, client.status(), note, data=res, spec=spec)
    rec.update(mode=mode, sent_to_model=client.available, final_spec=spec, rule_spec=rule_spec,
               n_results=len(res), result_symbols=res.index.tolist(), final_output=text,
               final_check=ver.summary(), note=note, fact_pack=fp.records())
    out.log_id = client.log.write(rec)["log_id"]
    return out


# ====================================================================== 4. anomaly detection
def robust_z(s: pd.Series) -> pd.Series:
    s = pd.to_numeric(s, errors="coerce")
    med = s.median()
    mad = (s - med).abs().median() * 1.4826
    if not mad or np.isnan(mad):
        return s * np.nan
    return (s - med) / mad


ANOMALY_THEMES = {
    "profit_not_cash": "Profit growing, cash not following",
    "supplier_financed": "Cash flow helped by stretching suppliers",
    "receivables": "Receivables growing faster than sales",
    "quality_vs_forensic": "Strong quality score but forensic red flag",
    "other_income": "Profit relies on other income",
    "underinvest": "Capex below depreciation while growing",
    "distress": "Distress signal despite decent quality level",
    "outlier": "Statistical outlier versus the universe",
}


def detect_anomalies(ctx: Context, z_cut: float = 3.5) -> pd.DataFrame:
    """Rule- and statistics-based anomalies across the universe (no AI involved)."""
    sc, panel, cfg = ctx.sc, ctx.panel, ctx.cfg
    rows = []

    def add(sym, theme, severity, facts, why):
        rows.append({"symbol": sym, "company": sc.at[sym, "company_name"], "sector": sc.at[sym, "sector"],
                     "class": sc.at[sym, "CLASS"], "gate": sc.at[sym, "GATE"], "theme": theme,
                     "theme_label": ANOMALY_THEMES[theme], "severity": float(severity), "facts": facts, "why": why})

    # profit up, cash down: cumulative PAT up >20% while cumulative CFO fell (latest 3 yrs vs previous 3)
    for sym, r in sc.iterrows():
        t = r.latest_fy
        if not _isnum(t) or sym not in panel.index.get_level_values(0):
            continue
        t = int(t)
        p = panel.loc[sym]
        now = [y for y in range(t - 2, t + 1) if y in p.index]
        base = [y for y in range(t - 5, t - 2) if y in p.index]
        if len(now) == 3 and len(base) == 3:
            pat_n, pat_b = p.loc[now, "PAT"].sum(), p.loc[base, "PAT"].sum()
            cfo_n, cfo_b = p.loc[now, "CFO"].sum(), p.loc[base, "CFO"].sum()
            if pat_b > 0 and cfo_b > 0:
                gp, gc = pat_n / pat_b - 1, cfo_n / cfo_b - 1
                if gp > 0.20 and gc < 0:
                    add(sym, "profit_not_cash", 3 + min(gp - gc, 3),
                        [("PAT change, latest 3 yrs vs prior 3 (cumulative)", gp, "pct"),
                         ("CFO change, same basis", gc, "pct")],
                        "reported profit rose but operating cash flow fell over the same period")
        # supplier-financed cash improvement
        if _true(r.get("F_PAYABLES")) and _isnum(r.get("D_W_CFO_PAT")) and r.D_W_CFO_PAT > 0:
            add(sym, "supplier_financed", 2.5 + min((r.DPAY_T - r.DPAY_T1) / 30, 2),
                [("Payable days, prior year", r.DPAY_T1, "days"), ("Payable days, latest year", r.DPAY_T, "days"),
                 ("Change in 3-yr CFO/PAT", r.D_W_CFO_PAT, "dx")],
                "cash conversion improved in the same period that supplier payment periods lengthened")
        # receivables outrunning sales (Beneish DSRI above manipulator mean)
        if _isnum(r.get("B_DSRI")) and r.B_DSRI >= 1.465:
            add(sym, "receivables", 2 + min(r.B_DSRI - 1.465, 2),
                [("Beneish DSRI (receivables-to-sales index)", r.B_DSRI, "num"),
                 ("DSRI mean for manipulators in Beneish (1999)", 1.465, "num")],
                "receivables grew much faster than sales – possible aggressive revenue recognition")
        # strong quality but forensic flag
        if _isnum(r.get("LEVEL")) and r.LEVEL >= 60 and _true(r.get("F_BENEISH")):
            add(sym, "quality_vs_forensic", 2.5 + (r.LEVEL - 60) / 20,
                [("Quality Level score", r.LEVEL, "score"), ("Beneish M-score", r.BENEISH_M, "num"),
                 ("Beneish threshold used", cfg.beneish_threshold, "num")],
                "the quality metrics look strong while the manipulation model flags the accounts")
        if _true(r.get("F_OTHER_INCOME")):
            add(sym, "other_income", 1.5 + min(r.OI_SHARE, 1) * 2,
                [("Other income share of PBT", r.OI_SHARE, "pct"), ("Threshold", cfg.other_income_share_max, "pct")],
                "a large part of pre-tax profit comes from other income rather than operations")
        if _true(r.get("F_CAPEX")):
            add(sym, "underinvest", 1.5,
                [("Years with capex below depreciation while sales grew (last 3)", r.CAPEX_LOW_YEARS, "count")],
                "free cash flow may be flattered by under-investment")
        if _true(r.get("F_ALTMAN")) and _isnum(r.get("LEVEL")) and r.LEVEL >= cfg.l_high:
            add(sym, "distress", 2,
                [("Altman score", r.ALTMAN, "num"), ("Distress cut-off", r.ALTMAN_CUTOFF, "num"),
                 ("Quality Level score", r.LEVEL, "score")],
                "balance-sheet distress signal sits alongside an above-threshold quality level")

    # statistical outliers (robust z vs universe)
    zcols = {"W_CFO_PAT": ("3-yr CFO/PAT", "x"), "W_SLOAN": ("3-yr Sloan accruals", "pct"),
             "W_CFO_EBITDA": ("3-yr CFO/EBITDA", "pct"), "D_W_CFO_PAT": ("Change in 3-yr CFO/PAT", "dx"),
             "B_TATA": ("Beneish TATA (total accruals / assets)", "num"), "BENEISH_M": ("Beneish M-score", "num")}
    for col, (lab, unit) in zcols.items():
        if col not in sc:
            continue
        z = robust_z(sc[col])
        med = pd.to_numeric(sc[col], errors="coerce").median()
        for sym, zv in z.items():
            if _isnum(zv) and abs(zv) >= z_cut:
                add(sym, "outlier", min(abs(zv), 10) / 2,
                    [(lab, sc.at[sym, col], unit), (f"Universe median {lab}", med, unit), ("Robust z-score", zv, "num")],
                    f"{lab} is far from the rest of the universe ({'high' if zv > 0 else 'low'} side) – check for "
                    "one-offs, data errors or genuine outliers")
    df = pd.DataFrame(rows)
    if df.empty:
        return df
    df = df.sort_values("severity", ascending=False)
    # one statistical-outlier row per company (the most extreme metric)
    out = df[df.theme == "outlier"].drop_duplicates("symbol")
    return pd.concat([df[df.theme != "outlier"], out]).sort_values("severity", ascending=False).reset_index(drop=True)


def select_top(an: pd.DataFrame, top: int, per_theme: int = 4) -> pd.DataFrame:
    """Most severe anomalies, at most `per_theme` from any one theme so the briefing covers several patterns."""
    picked = an.groupby("theme", sort=False).head(per_theme)
    return picked.sort_values("severity", ascending=False).head(top).reset_index(drop=True)


def anomaly_facts(an: pd.DataFrame, top: int) -> tuple[FactPack, pd.DataFrame]:
    sub = select_top(an, top).copy()
    fp = FactPack(f"Top {len(sub)} anomalies across the QIS universe (detected by Python rules)")
    fp.add("Anomalies detected in total", len(an), "count", key="N_ANOM")
    fp.add("Companies with at least one anomaly", an.symbol.nunique(), "count", key="N_ANOM_CO")
    ids = []
    for i, row in sub.iterrows():
        fp.text(f"Anomaly – {row.symbol}", f"{row.company} ({row.sector}; class {row['class']}, gate "
                f"{row.gate}) – {row.theme_label}: {row.why}")
        fids = []
        for lab, v, u in row.facts:
            f = fp.add(f"{row.symbol} ({row.theme_label.lower()}): {lab}", v, u)
            if f:
                fids.append(f.id)
        ids.append(fids)
    sub["fact_ids"] = ids
    return fp, sub


def _template_anomalies(sub: pd.DataFrame, fp: FactPack) -> str:
    if sub.empty:
        return "No anomalies were detected with the current rules."
    by = fp.by_id()
    n, nco = fp.keys["N_ANOM"], fp.keys["N_ANOM_CO"]
    lines = [f"**{n.display} [{n.id}] anomalies across {nco.display} [{nco.id}] companies.** The most severe, grouped by theme:", ""]
    for theme, g in sub.groupby("theme", sort=False):
        lines.append(f"**{ANOMALY_THEMES[theme]}**")
        for _, row in g.iterrows():
            facts = "; ".join(f"{by[i].label.split('): ', 1)[1]} {by[i].display} [{i}]" for i in row.fact_ids)
            lines.append(f"- **{row.company}** ({row['class']}, gate {row.gate}) – {row.why}. {facts}.")
        lines.append("")
    lines.append("*Anomalies are screening prompts, not findings: confirm each in the annual report before acting.*")
    return "\n".join(lines)


def anomaly_briefing(ctx: Context, client: AIClient, top: int = 15) -> AIResult:
    an = detect_anomalies(ctx)
    fp, sub = anomaly_facts(an, top) if not an.empty else (FactPack("No anomalies"), an)
    if an.empty:
        fp.add("Anomalies detected in total", 0, "count", key="N_ANOM")
    task = ("Write an anomaly briefing for the portfolio manager (250-380 words, Markdown). Group the anomalies "
            "by theme, name each company, say in plain words why the pattern matters for earnings quality and "
            "what to check in the annual report. Lead with the most severe. Cite every number with its [F#] ID. "
            "These are screening prompts, not proof of wrongdoing – say so once.")
    res = _run_text(client, "anomalies", f"universe top {top}", fp, task, _template_anomalies(sub, fp), 1800)
    res.data = an
    return res


def config_pack(cfg) -> FactPack:
    fp = FactPack("QIS configuration")
    config_facts(fp, cfg)
    return fp


def to_json(obj) -> str:
    return json.dumps(obj, ensure_ascii=False, default=str, indent=2)
