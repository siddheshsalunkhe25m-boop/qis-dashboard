"""Automatic number check: every number in a model's output must match the data.

How it works
------------
1. Every number token in the text is found (signs, Indian/Western thousands
   separators, decimals, units such as %, pp, x, ₹ … cr, days, 75th).
2. Numbers the model cited with a fact ID, e.g. "1.65x [F12]", must match THAT
   fact (strict). A number that matches a different fact is "miscited".
3. Uncited numbers must match some fact with a compatible unit ("matched").
4. Structural numbers are allowed without a fact: calendar years (FY2026,
   2021–2026), window lengths ("3-yr", "5 years"), list numbering, "Nifty 200",
   and numbers the user typed in their own request.
5. Anything else is "unverified" and the output fails the check.

A number matches a fact when it equals the fact's raw value rounded to the
number of decimals the text shows (so "1.6x" and "1.65x" both match 1.647x;
"1.7x" does not – no double rounding of the displayed value). For unsigned numbers the absolute value is compared, so "fell by 2.5 pp"
matches a fact of −2.5 pp; an explicit sign must agree with the fact's sign.

Spelled-out quantities ("doubled", "three times") cannot be matched to data and
are reported as warnings.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field

from .facts import FactPack

TAG_RE = re.compile(r"\[\s*(F\d+(?:\s*[,;/]\s*F\d+)*)\s*\]")
NUM_RE = re.compile(
    r"(?<![\w.,/])"
    r"(?P<sign>[-−+])?"
    r"(?P<cur>₹\s?|Rs\.?\s?|INR\s?)?"
    r"(?P<num>\d{1,3}(?:,\d{2,3})+(?:\.\d+)?|\d+(?:\.\d+)?)"
    r"(?P<unit>\s?(?:%|pp\b|percentage points?\b|bps\b|x\b|×|times\b|crore\b|cr\b|days?\b|st\b|nd\b|rd\b|th\b))?"
    r"(?![\w.]\d)"
)
STRUCT_RES = [
    re.compile(r"\b(?:FY|CY|Q|H)\s?\d{2,4}\b"),
    re.compile(r"(?<![\d.,])(?:19|20)\d{2}\s?(?:[–—-]|to)\s?(?:FY)?\s?(?:19|20)?\d{2}(?![\d.%])"),
    re.compile(r"(?<![\d.,])\d+\s?(?:-|–| )\s?(?:year|yr|month|quarter|week|page|step|point scale)s?\b", re.I),
    re.compile(r"\b(?:last|past|next|top|bottom|first|over)\s+\d+\s+(?:fiscal\s+)?(?:years?|yrs?|companies|names|stocks)\b", re.I),
    re.compile(r"\btop[- ]\d+\b", re.I),
    re.compile(r"\b(?:last|past|previous|prior|preceding|next|first)\s+\d+\b", re.I),
    re.compile(r"(?m)^\s*(?:#+\s*)?\d+[.)]\s"),
    re.compile(r"\bNifty\s?\d+\b", re.I),
    re.compile(r"\b\d+\s+(?:classes|components|indices|variables|pillars|sections|criteria|checks|quintiles)\b", re.I),
    re.compile(r"/\s?100\b"),
    re.compile(r"\b0\s?[–-]\s?100\b"),
]
YEAR_RE = re.compile(r"^(19|20)\d{2}$")
WORD_QTY = re.compile(r"\b(doubled|tripled|quadrupled|halved|twice|thrice|"
                      r"(?:two|three|four|five|six|seven|eight|nine|ten)[- ](?:fold|times))\b", re.I)

UNIT_NORM = {"%": "%", "pp": "pp", "percentage point": "pp", "percentage points": "pp", "bps": "bps",
             "x": "x", "×": "x", "times": "x", "crore": "cr", "cr": "cr", "day": "days", "days": "days",
             "st": "ord", "nd": "ord", "rd": "ord", "th": "ord"}
# text unit -> fact units it may refer to
COMPAT = {
    "%": {"pct", "pp", "pctl"},
    "pp": {"pp", "pct"},
    "bps": {"pp", "pct"},
    "x": {"x", "dx"},
    "cr": {"cr"},
    "days": {"days", "ddays"},
    "ord": {"pctl", "count"},
    None: {"pct", "pp", "x", "dx", "score", "dscore", "pctl", "cr", "count", "num", "days", "ddays"},
}
SCALE100 = {"pct", "pp"}


@dataclass
class Token:
    text: str
    value: float          # signed if a sign was written
    signed: bool
    decimals: int
    unit: str | None
    start: int
    end: int
    tags: list = field(default_factory=list)
    status: str = ""
    fact_id: str = ""
    fact_label: str = ""
    fact_display: str = ""
    note: str = ""


@dataclass
class Verification:
    tokens: list
    warnings: list
    bad_refs: list

    @property
    def failures(self):
        return [t for t in self.tokens if t.status in ("unverified", "miscited")]

    @property
    def ok(self) -> bool:
        return not self.failures and not self.bad_refs

    def counts(self) -> dict:
        c = {}
        for t in self.tokens:
            c[t.status] = c.get(t.status, 0) + 1
        return c

    def summary(self) -> str:
        c = self.counts()
        checked = sum(c.get(k, 0) for k in ("verified", "matched"))
        n = checked + len(self.failures)
        head = "PASS" if self.ok else "FAIL"
        s = f"{head}: {checked}/{n} data numbers match the fact pack"
        if c.get("structural") or c.get("query"):
            s += f" ({c.get('structural', 0) + c.get('query', 0)} structural numbers such as years ignored)"
        if self.failures:
            s += "; not in the data: " + ", ".join(f"'{t.text}'" for t in self.failures[:8])
        if self.bad_refs:
            s += "; unknown fact IDs: " + ", ".join(self.bad_refs)
        return s

    def rows(self) -> list:
        return [{"number": t.text, "status": t.status, "cited": ",".join(t.tags), "fact": t.fact_id,
                 "fact label": t.fact_label, "fact value": t.fact_display, "note": t.note}
                for t in self.tokens]


def strip_tags(text: str) -> str:
    return re.sub(r"[ \t]?" + TAG_RE.pattern, "", text)


def _parse_tokens(text: str) -> list:
    masked = TAG_RE.sub(lambda m: " " * len(m.group(0)), text)
    toks = []
    for m in NUM_RE.finditer(masked):
        raw = m.group("num")
        sign = m.group("sign")
        # a hyphen directly after a letter/digit is a joiner ("3-year"), not a minus
        if sign == "-" and m.start() > 0 and (masked[m.start() - 1].isalnum()):
            sign = None
        val = float(raw.replace(",", ""))
        if sign in ("-", "−"):
            val = -val
        unit = m.group("unit")
        unit = UNIT_NORM.get(unit.strip().lower()) if unit else None
        if m.group("cur"):
            unit = unit or "cr"
        dec = len(raw.split(".")[1]) if "." in raw else 0
        toks.append(Token(m.group(0).strip(), val, sign is not None, dec, unit, m.start(), m.end()))
    # attach fact tags: a tag applies to every number since the previous tag on the same line
    tags = [(m.start(), [x.strip() for x in re.split(r"[,;/]", m.group(1))]) for m in TAG_RE.finditer(text)]
    for t in toks:
        for pos, ids in tags:
            if pos >= t.end:
                between = text[t.end:pos]
                if "\n" not in between and len(between) <= 120 and not TAG_RE.search(between):
                    t.tags = ids
                break
    return toks


def _structural_spans(text: str, extra: list | None = None) -> list:
    spans = []
    for rx in STRUCT_RES:
        spans += [(m.start(), m.end()) for m in rx.finditer(text)]
    for phrase in extra or []:
        for m in re.finditer(re.escape(phrase), text):
            spans.append((m.start(), m.end()))
    return spans


def _present(fact_value: float, unit: str) -> float:
    return fact_value * 100 if unit in SCALE100 else fact_value


def _matches(tok: Token, fact) -> bool:
    units = COMPAT.get(tok.unit, set())
    if fact.unit not in units:
        return False
    pv = _present(fact.value, fact.unit)
    if tok.unit == "bps":
        pv = fact.value * 10000
    candidates = [pv]   # raw value only: '1.7x' for 1.647 is rejected (no double rounding)
    tol = 0.5 * 10 ** (-tok.decimals) + 1e-9
    if tok.decimals == 0 and abs(tok.value) >= 1000:
        z = len(str(int(abs(tok.value)))) - len(str(int(abs(tok.value))).rstrip("0"))
        tol = max(tol, 0.5 * 10 ** z)
    for c in candidates:
        if tok.signed:
            if (tok.value < 0) != (c < 0) and abs(c) > tol:
                continue
            if abs(tok.value - c) <= tol:
                return True
        elif abs(abs(tok.value) - abs(c)) <= tol:
            return True
    return False


def verify(text: str, fp: FactPack, allowed_numbers: list | None = None,
           allowed_phrases: list | None = None) -> Verification:
    """Check every number in `text` against `fp`. `allowed_numbers` are values the
    user typed (e.g. thresholds in a screening request)."""
    facts = fp.by_id()
    toks = _parse_tokens(text)
    spans = _structural_spans(TAG_RE.sub(lambda m: " " * len(m.group(0)), text), allowed_phrases)
    bad_refs = sorted({i for m in TAG_RE.finditer(text) for i in re.split(r"\s*[,;/]\s*", m.group(1))
                       if i not in facts})
    allowed = [float(a) for a in (allowed_numbers or [])]
    for t in toks:
        is_struct = any(s <= t.start and t.end <= e for s, e in spans) or (
            t.unit is None and t.decimals == 0 and YEAR_RE.match(str(int(abs(t.value)))) is not None)
        if t.tags:
            cited = [facts[i] for i in t.tags if i in facts]
            hit = next((f for f in cited if _matches(t, f)), None)
            if hit:
                t.status, t.fact_id, t.fact_label, t.fact_display = "verified", hit.id, hit.label, hit.display
                continue
            if is_struct:
                t.status = "structural"
                continue
            other = next((f for f in fp.facts if _matches(t, f)), None)
            t.status = "miscited"
            shown = "; ".join(f.display for f in cited) or "unknown ID"
            if other is not None:
                t.fact_id, t.fact_label, t.fact_display = other.id, other.label, other.display
                t.note = f"cites {','.join(t.tags)} ({shown}) but the number equals {other.id}"
            else:
                t.note = f"cites {','.join(t.tags)} ({shown}) – value differs and matches no fact"
            continue
        if any(s <= t.start and t.end <= e for s, e in spans):
            t.status = "structural"
            continue
        if t.unit is None and t.decimals == 0 and YEAR_RE.match(str(int(abs(t.value)))):
            t.status = "structural"
            continue
        if any(abs(abs(t.value) - abs(a)) < 1e-9 for a in allowed):
            t.status = "query"
            continue
        hit = next((f for f in fp.facts if _matches(t, f)), None)
        if hit:
            t.status, t.fact_id, t.fact_label, t.fact_display = "matched", hit.id, hit.label, hit.display
        else:
            t.status = "unverified"
            t.note = "no fact with this value"
    warnings = [f"spelled-out quantity '{m.group(0)}' cannot be checked against the data"
                for m in WORD_QTY.finditer(text)]
    return Verification(toks, warnings, bad_refs)


def numbers_in(text: str) -> list:
    """Numbers a user typed (used to allow thresholds from the user's own request)."""
    return [abs(t.value) for t in _parse_tokens(text or "")]
