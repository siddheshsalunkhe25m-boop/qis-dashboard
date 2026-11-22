# AI layer (`qis_ai/`)

The AI layer adds four features on top of the QIS engine. The engine still
computes every score, class, gate result and number. The model only puts those
numbers into words, or turns a request into a filter.

| Feature | Where | What the model gets | What the model returns |
|---|---|---|---|
| **Why did quality change?** | Drill-down › *AI explanation & memo*; AI analyst › *Explain & memo* | Fact pack for one company (about 140 computed numbers, each with an ID) | 180–260 words: verdict, what improved, what did not, caveats |
| **One-page memo** | same | same fact pack | 450–600-word memo in 7 sections (bottom line … data and limitations) |
| **Plain-English screen** | AI analyst › *Screen in plain English* | The request, the field list and the documented default thresholds. **No company numbers.** | A structured filter (`apply_screen` tool call), which Python validates and then runs |
| **Anomaly scan** | AI analyst › *Anomaly scan* | Anomalies that **Python rules** found (profit up and cash down, supplier-financed cash flow, receivables index, strong Level plus Beneish flag, other-income dependence, capex below depreciation, distress, robust z-score outliers) | A 250–380-word briefing grouped by theme |

## Setup

```
pip install -r requirements.txt          # adds the anthropic package
setx ANTHROPIC_API_KEY "your-key"        # Windows (then open a new window)
export ANTHROPIC_API_KEY="your-key"      # macOS / Linux
```

* The key is read from the environment variable `ANTHROPIC_API_KEY`. It is never
  written to a file or to the log.
* If the key is missing, or an API call fails, every feature falls back to
  template text built from the same fact pack. The tool works fully offline.
* Default model: `claude-opus-5-5`, which Anthropic's models page recommends as
  the starting default (checked November 2026). For a cheaper option, set
  `QIS_AI_MODEL=claude-sonnet-5-5`.
* Command line: `python -m qis_ai explain APLAPOLLO`, `python -m qis_ai memo APLAPOLLO --out memo.md`,
  `python -m qis_ai screen "emerging quality in capital goods"`, `python -m qis_ai anomalies`,
  `python -m qis_ai appendix`.

## The data rule and how it is enforced

1. **Fact packs** (`facts.py`). Every number the model may use is a fact with an
   ID, a label and a fixed display string, for example
   `[F23] 3-yr cumulative CFO / PAT – latest window (FY2024–FY2026): 1.65x`.
   Missing values are listed as "not available", so the model can say "not in
   the data" instead of guessing.
2. **System prompt rules.** Use only the facts. Cite the ID after every number.
   Do not compute new numbers. No spelled-out quantities. No forecasts or advice.
3. **Automatic number check** (`verify.py`) on every output, including the
   templates:
   * Every number token is extracted. This covers signs, ₹, Indian and Western
     digit grouping, %, pp, x, cr, days and ordinals such as 76th.
   * A **cited** number must match the fact it cites. The match is the fact's
     raw value rounded to the decimals the text shows, so `1.6x` or `1.65x`
     match 1.647, but `1.7x` does not. If the number equals a different fact, it
     is marked **miscited**.
   * An **uncited** number must equal some fact with a compatible unit.
   * **Structural** numbers are allowed: FY years and year ranges, window lengths
     ("3-yr", "last 5"), list numbering, "Nifty 200", and numbers the user typed
     in a screening request.
   * Anything else is **unverified**, and the output fails the check.
   * Words such as "doubled" or "three times" cannot be matched to the data. They
     are reported as warnings.
4. **Correction round, then fallback.** If the check fails, the model gets one
   retry with the list of failing numbers. If the retry also fails, the
   dashboard shows the template text. The rejected draft can be seen in an
   expander and stays in the log.
5. **Screening.** Every threshold in the model's filter must be a number the
   user typed or a documented default (Trajectory 50/40, Gap 50, Level 50,
   limit 15). Sectors, classes and fields must come from fixed lists. An invalid
   filter gets one retry, then the keyword parser takes over. Python runs the
   filter, so the model never sees or ranks company data.

Each output in the dashboard shows two badges: who wrote it (AI-written,
corrected once, or template), and the result of the number check (for example
"Numbers verified: 57 of 57"). It also has two expanders: *Number check
details*, which matches every number to its fact, and *Facts available to the
model*.

## Log and AI-usage appendix

* Every call, whether AI or template, is appended to `ai_logs/ai_log.jsonl`. You
  can change the path with `QIS_AI_LOG`. Each record holds the timestamp,
  feature, subject, model, mode, system prompt (with its hash), the user prompt
  including the full fact pack, every model attempt with its number-check
  result, tokens, latency and stop reason, the final output, and any error or
  fallback note.
* **AI analyst › AI log & appendix** lists the calls and lets you download:
  * `AI_Usage_Appendix.md`: method, summary statistics, the distinct system
    prompts, and every prompt and output.
  * `AI_Usage_Log.xlsx`: one row per call.
  * the raw `.jsonl` file.
* To produce the same files from the command line, run
  `python -m qis_ai appendix`. The files are written to `ai_logs/`.

## Tests

Run `python -m pytest tests/test_ai.py`. All 28 tests pass, and they need no
network or key.

* **Number checker:** rounding, signs, units, miscitation, unknown IDs,
  structural numbers and numbers typed in the query.
* **Template mode:** works without a key.
* **Compliant model:** a fake model that copies facts is accepted and marked
  AI-written.
* **Invented numbers:** an invented figure is corrected after one round. Two
  invented drafts fall back to the template, and the invented figure never
  reaches the screen.
* **API error:** the feature falls back to the template.
* **Key handling:** the key never appears in the log.
* **What the model sees:** it receives fact-pack numbers only.
* **Screening:** the keyword parser works, invented thresholds are rejected and
  corrected, and screening runs without a key.
* **Anomalies and appendix:** the anomaly briefing passes the check, and the
  appendix export works.

The real Anthropic SDK path was also exercised against a local mock of the
Messages API: text replies, `tool_use` replies and `tool_choice` were all
handled. No live call was made from the development environment, because it had
no API key.

## Limitations

* The checker proves that numbers come from the data. It does not prove that
  the words around them are right. A model could still describe a correct number
  with the wrong word, for example "rose" for a fall. Template text and the
  *Number check details* table help the reader catch this. Treat the output as
  a draft for the analyst.
* Small integers can match a fact by chance. Citations with fact IDs make this
  visible, because a cited number must match its own fact.
* Anomaly rules are screens, not findings. Statistical outliers often come from
  a small denominator, such as CFO/PAT when profit is tiny.
* The model writes only from annual Screener.in data. It does not see notes to
  the accounts, governance events or news, and it is told not to use outside
  knowledge.
