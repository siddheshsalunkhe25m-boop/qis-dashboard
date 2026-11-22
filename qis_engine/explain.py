"""Human-readable trace of how one company's QIS was built, back to line items."""
import math

from .engine import LEVEL_HIGHER_BETTER, LEVEL_KEYS, Result

LABEL = {"W_CFO_PAT": "3-yr ΣCFO/ΣPAT", "W_SLOAN": "3-yr avg Sloan accruals (lower better)",
         "W_CFO_EBITDA": "3-yr ΣCFO/ΣEBITDA", "W_CORE": "3-yr core profit share", "W_ROIIC": "3-yr incremental ROIC"}


def _f(v, fmt=".1f"):
    return "n/a" if v is None or (isinstance(v, float) and math.isnan(v)) else format(v, fmt)


def explain(res: Result, symbol: str) -> str:
    s = res.scores.loc[symbol]
    p, a, cfg = res.panel, res.annual, res.config
    t = None if s.latest_fy != s.latest_fy else int(s.latest_fy)
    out = [f"{symbol}  {s.company_name}  [{s.sector}]  latest FY{t}",
           f"CLASS: {s.CLASS}   QIS {_f(s.QIS)} = {'1' if s.GATE == 'PASS' else '0'} × "
           f"({cfg.w_level}×{_f(s.LEVEL)} + {cfg.w_traj}×{_f(s.TRAJECTORY)} + {cfg.w_gap}×{_f(s.GAP)})",
           f"GATE: {s.GATE_REASON}", ""]
    if t is None:
        return "\n".join(out + ["no usable fiscal year"])
    yrs = list(range(t - 5, t + 1))
    out.append("Inputs (₹ cr): " + "  ".join(f"FY{y}" for y in yrs))
    for k in ("SALES", "OP", "OI", "PBT", "PAT", "CFO", "TA", "DEP", "CAPEX"):
        out.append(f"  {k:<8}" + "".join(f"{_f(p.at[(symbol, y), k], ',.0f'):>10}" for y in yrs))
    out.append("")
    out.append("LEVEL components (window t−2..t)  value | universe pctl")
    for k in LEVEL_KEYS:
        out.append(f"  {LABEL[k]:<40} {_f(s[k], '.3f'):>8} | {_f(s['P_' + k])}")
    out.append(f"  Level = mean = {_f(s.LEVEL)}")
    out.append("")
    out.append("TRAJECTORY  now vs 3 yrs ago (Δ = improvement) | sector pctl | yrs improved of 5")
    for k in LEVEL_KEYS:
        out.append(f"  {LABEL[k]:<40} {_f(s[k], '.3f')} vs {_f(s[k + '_BASE'], '.3f')}  Δ {_f(s['D_' + k], '+.3f')}"
                   f" | {_f(s['PD_' + k])} | {int(s['CONS_' + k])}")
    out.append(f"  Trajectory = {cfg.w_delta}×{_f(s.TRAJ_DELTA)} + {cfg.w_consistency}×{_f(s.CONSISTENCY)} = {_f(s.TRAJECTORY)}")
    out.append("")
    out.append("RE-RATING GAP  now | own 5-yr median | vs own (0-100) | vs sector (0-100)")
    for k, lab in (("EY", "earnings yield (1/PE)"), ("CY", "cash yield (1/P-OCF)"), ("FCFY", "FCF yield")):
        out.append(f"  {lab:<24} {_f(s[k + '_NOW'], '.2%')} | {_f(s[k + '_HIST_MED'], '.2%')} | "
                   f"{_f(s[k + '_OWN'])} | {_f(s[k + '_SECTOR'])}  -> {_f(s[k + '_SCORE'])}")
    out.append(f"  P/E {_f(s.PE_NOW)}x  P/OCF {_f(s.POCF_NOW)}x  ->  Gap = {_f(s.GAP)}")
    out.append("")
    out.append(f"FORENSICS  Beneish M {_f(s.BENEISH_M, '.2f')} (threshold {cfg.beneish_threshold});  "
               f"Altman {s.ALT_MODEL} {_f(s.ALTMAN, '.2f')} (distress < {s.ALTMAN_CUTOFF})")
    bk = ["DSRI", "GMI", "AQI", "SGI", "DEPI", "SGAI", "LVGI", "TATA"]
    out.append("  " + "  ".join(f"{k} {_f(s.get('B_' + k), '.3f')}" for k in bk))
    out.append(f"  payable days {_f(s.DPAY_T1, '.0f')} -> {_f(s.DPAY_T, '.0f')};  capex<dep&growing "
               f"{_f(s.CAPEX_LOW_YEARS, '.0f')}/3 yrs;  other income/PBT {_f(s.OI_SHARE, '.1%')};  "
               f"abnormal DISX pctl {_f(s.DISX_PCT)}")
    return "\n".join(out)
