"""AI layer for the QIS tool (Anthropic API, number-checked, fully logged).

The model sees only fact packs built from QIS engine output; every number in
its answer is checked against those facts (verify.py) and every call is logged
to ai_logs/ai_log.jsonl for the AI-usage appendix (appendix.py).
"""
from .client import AIClient, AILog, DEFAULT_MODEL
from .facts import FactPack, company_facts
from .features import (AIResult, Context, anomaly_briefing, deep_dive_memo, detect_anomalies,
                       explain_improvement, nl_screen)
from .verify import strip_tags, verify

__all__ = ["AIClient", "AILog", "DEFAULT_MODEL", "FactPack", "company_facts", "AIResult", "Context",
           "anomaly_briefing", "deep_dive_memo", "detect_anomalies", "explain_improvement", "nl_screen",
           "strip_tags", "verify"]
