"""Turn ai_logs/ai_log.jsonl into an AI-usage appendix (Markdown + Excel).

    python -m qis_ai appendix              -> ai_logs/AI_Usage_Appendix.md and .xlsx
"""
from __future__ import annotations

import os
from collections import Counter

import pandas as pd

from .client import AILog, DEFAULT_MODEL
from .features import GLOSSARY, RULES

FEATURE_NAME = {"explain": "Why quality improved", "memo": "Deep-dive memo", "screen": "Natural-language screen",
                "anomalies": "Anomaly briefing"}


def log_frame(records: list) -> pd.DataFrame:
    rows = []
    for r in records:
        att = r.get("attempts") or []
        tin = sum((a.get("usage") or {}).get("input_tokens", 0) or 0 for a in att)
        tout = sum((a.get("usage") or {}).get("output_tokens", 0) or 0 for a in att)
        rows.append({
            "log_id": r.get("log_id"), "timestamp_utc": r.get("timestamp"),
            "feature": FEATURE_NAME.get(r.get("feature"), r.get("feature")), "subject": r.get("subject"),
            "mode": r.get("mode"), "sent_to_model": r.get("sent_to_model"), "model": r.get("model"),
            "attempts": len(att), "input_tokens": tin, "output_tokens": tout,
            "latency_s": sum(a.get("latency_s", 0) or 0 for a in att),
            "number_check": r.get("final_check", ""), "first_attempt_check": att[0].get("check", "") if att else "",
            "facts_in_prompt": len(r.get("fact_pack") or []), "error": r.get("error", ""), "note": r.get("note", ""),
        })
    return pd.DataFrame(rows)


def _block(text: str, lang: str = "") -> str:
    text = (text or "").replace("```", "ʼʼʼ")
    return f"```{lang}\n{text}\n```"


def build_markdown(records: list, max_entries: int | None = None) -> str:
    df = log_frame(records)
    out = ["# Appendix – Use of generative AI in the QIS tool", ""]
    out += ["## A. What the AI does and does not do", "",
            "The QIS scores, classes, gate results and every number in the tool are computed by deterministic "
            "Python code (`qis_engine`) from Screener.in data. The Anthropic API is used only to (1) explain in "
            "plain language why a company's quality changed, (2) translate a natural-language screening request "
            "into a structured filter that Python then runs, (3) draft a one-page deep-dive memo and (4) narrate "
            "anomalies that Python rules detected across the universe.", "",
            "**Data rule.** The model receives only a *fact pack* – numbers already computed by the engine, each "
            "with an ID (F1, F2 …). For screening it receives no company numbers at all, only the field list and "
            "the documented default thresholds.", "",
            "**Automatic number check.** Every number in the model's output is extracted and matched to the fact "
            "pack (exact value at the shown precision; cited numbers must match the cited fact). Years, window "
            "lengths and list numbering are treated as structural. If any number fails, the model gets one "
            "correction round listing the failures; if it fails again, the tool shows deterministic template text "
            "instead and the rejected draft stays in this log. Screening thresholds must come from the user's "
            "request or the documented defaults; the screen itself is executed by Python.", "",
            "**Fallback.** Without `ANTHROPIC_API_KEY` (or on any API error) every feature returns template text "
            "built from the same fact pack, so the tool works offline.", "",
            f"Default model: `{DEFAULT_MODEL}` (override with `QIS_AI_MODEL`).", ""]
    if df.empty:
        out += ["*No AI calls have been logged yet.*"]
        return "\n".join(out)
    out += ["## B. Summary of logged calls", "",
            f"- Calls logged: **{len(df)}** ({df.timestamp_utc.min()} to {df.timestamp_utc.max()} UTC)",
            f"- Sent to the model: **{int(df.sent_to_model.fillna(False).astype(bool).sum())}**; template only: "
            f"**{int((~df.sent_to_model.fillna(False).astype(bool)).sum())}**"]
    modes = Counter(df["mode"])
    out.append("- Outcome: " + ", ".join(f"{k} {v}" for k, v in modes.items()))
    first_fail = df.first_attempt_check.str.startswith("FAIL").sum()
    out.append(f"- First AI drafts that failed the number check: **{int(first_fail)}**")
    out.append(f"- Tokens: {int(df.input_tokens.sum()):,} input, {int(df.output_tokens.sum()):,} output")
    out += ["", "| # | Time (UTC) | Feature | Subject | Mode | Attempts | Number check |",
            "|---|---|---|---|---|---|---|"]
    for i, r in df.iterrows():
        chk = (r.number_check or "").split(";")[0]
        out.append(f"| {i + 1} | {r.timestamp_utc} | {r.feature} | {str(r.subject)[:40]} | {r['mode']} | "
                   f"{r.attempts} | {chk} |")
    out += ["", "## C. System prompts used", ""]
    seen = {}
    for r in records:
        h = r.get("system_prompt_sha")
        if h and h not in seen:
            seen[h] = r.get("system_prompt", "")
    for h, txt in seen.items():
        out += [f"### System prompt `{h}`", _block(txt), ""]
    out += ["## D. Prompt and output log", ""]
    recs = records if max_entries is None else records[-max_entries:]
    for i, r in enumerate(recs, 1):
        out += [f"### D{i}. {FEATURE_NAME.get(r.get('feature'), r.get('feature'))} – {r.get('subject')} "
                f"({r.get('timestamp')})",
                f"- Log ID `{r.get('log_id')}` · model `{r.get('model')}` · mode **{r.get('mode')}** · "
                f"system prompt `{r.get('system_prompt_sha')}`",
                f"- Final number check: {r.get('final_check', '')}"]
        if r.get("note"):
            out.append(f"- Note: {r['note']}")
        if r.get("error"):
            out.append(f"- Error: {r['error']}")
        out += ["", "**Prompt sent (user message):**", _block(r.get("user_prompt", ""))]
        for a in r.get("attempts") or []:
            out.append(f"**Model output – attempt {a.get('attempt')}** (check: {a.get('check', a.get('problems', ''))}):")
            out.append(_block(a.get("output") or str(a.get("tool_input", ""))))
        if not r.get("attempts"):
            out += ["**Output shown (template):**", _block(r.get("final_output", ""))]
        out.append("")
    return "\n".join(out)


def export(log: AILog | None = None, out_dir: str | None = None) -> dict:
    log = log or AILog()
    recs = log.read()
    out_dir = out_dir or os.path.dirname(log.path)
    os.makedirs(out_dir, exist_ok=True)
    md = os.path.join(out_dir, "AI_Usage_Appendix.md")
    with open(md, "w", encoding="utf-8") as fh:
        fh.write(build_markdown(recs))
    xl = os.path.join(out_dir, "AI_Usage_Log.xlsx")
    df = log_frame(recs)
    detail = pd.DataFrame([{"log_id": r.get("log_id"), "feature": r.get("feature"), "subject": r.get("subject"),
                            "system_prompt_sha": r.get("system_prompt_sha"),
                            "user_prompt": (r.get("user_prompt") or "")[:32000],
                            "final_output": (r.get("final_output") or "")[:32000],
                            "rejected_or_first_draft": ((r.get("attempts") or [{}])[0].get("output") or "")[:32000],
                            "number_check": r.get("final_check", "")} for r in recs])
    with pd.ExcelWriter(xl, engine="openpyxl") as w:
        (df if not df.empty else pd.DataFrame({"info": ["no calls logged"]})).to_excel(w, sheet_name="Calls", index=False)
        (detail if not detail.empty else pd.DataFrame({"info": ["no calls logged"]})).to_excel(w, sheet_name="Prompts_Outputs",
                                                                                                 index=False)
    return {"markdown": md, "xlsx": xl, "n": len(recs)}
