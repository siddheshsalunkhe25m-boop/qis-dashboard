"""Anthropic API wrapper + prompt/output log.

* The key is read from the environment variable ANTHROPIC_API_KEY and is never
  written to disk or to the log. Without it every feature returns template text.
* Model: env QIS_AI_MODEL, default claude-opus-5-5 (Anthropic's recommended
  default on the models overview page, checked Nov 2026). Cheaper option:
  QIS_AI_MODEL=claude-sonnet-5-5.
* Every call – AI or template – is appended to ai_logs/ai_log.jsonl
  (env QIS_AI_LOG) for the AI-usage appendix.
"""
from __future__ import annotations

import hashlib
import json
import os
import time
import uuid
from datetime import datetime, timezone

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
DEFAULT_MODEL = "claude-opus-5-5"
DEFAULT_LOG = os.path.join(ROOT, "ai_logs", "ai_log.jsonl")


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class AILog:
    """Append-only JSONL log. Falls back to memory if the folder is read-only."""

    def __init__(self, path: str | None = None):
        self.path = path or os.environ.get("QIS_AI_LOG", DEFAULT_LOG)
        self.memory: list = []
        self.write_error = ""

    def write(self, rec: dict) -> dict:
        rec = {"log_id": uuid.uuid4().hex[:12], "timestamp": now_iso(), **rec}
        try:
            os.makedirs(os.path.dirname(self.path), exist_ok=True)
            with open(self.path, "a", encoding="utf-8") as fh:
                fh.write(json.dumps(rec, ensure_ascii=False, default=str) + "\n")
        except OSError as e:   # read-only install: keep for this session
            self.write_error = str(e)
            self.memory.append(rec)
        return rec

    def read(self) -> list:
        out = []
        if os.path.exists(self.path):
            with open(self.path, encoding="utf-8") as fh:
                for line in fh:
                    line = line.strip()
                    if line:
                        try:
                            out.append(json.loads(line))
                        except json.JSONDecodeError:
                            continue
        return out + self.memory


def sha(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:10]


class AIClient:
    """Thin wrapper around anthropic.Anthropic().messages.create.

    `transport` (tests only) is a callable(kwargs) -> dict(text, tool_input,
    usage, stop_reason) that replaces the network call.
    """

    def __init__(self, model: str | None = None, api_key: str | None = None,
                 log: AILog | None = None, transport=None, timeout: float = 90.0):
        self.model = model or os.environ.get("QIS_AI_MODEL", DEFAULT_MODEL)
        self._key = api_key if api_key is not None else os.environ.get("ANTHROPIC_API_KEY", "")
        self.log = log or AILog()
        self.transport = transport
        self.timeout = timeout
        self._sdk_error = ""
        self._client = None

    # -------------------------------------------------------------- status
    @property
    def available(self) -> bool:
        if self.transport is not None:
            return True
        if not self._key:
            return False
        try:
            import anthropic  # noqa: F401
        except ImportError as e:
            self._sdk_error = f"anthropic package not installed ({e})"
            return False
        return True

    def status(self) -> str:
        if self.transport is not None:
            return f"test transport ({self.model})"
        if not self._key:
            return "ANTHROPIC_API_KEY not set – template text"
        if not self.available:
            return self._sdk_error or "Anthropic SDK unavailable – template text"
        return f"Anthropic API – {self.model}"

    # -------------------------------------------------------------- call
    def complete(self, system: str, messages: list, max_tokens: int = 1500,
                 tools: list | None = None, tool_choice: dict | None = None) -> dict:
        kwargs = {"model": self.model, "max_tokens": max_tokens, "system": system, "messages": messages}
        if tools:
            kwargs["tools"] = tools
        if tool_choice:
            kwargs["tool_choice"] = tool_choice
        t0 = time.time()
        if self.transport is not None:
            out = dict(self.transport(kwargs))
        else:
            if self._client is None:
                import anthropic
                self._client = anthropic.Anthropic(api_key=self._key, timeout=self.timeout, max_retries=2)
            resp = self._client.messages.create(**kwargs)
            text = "".join(getattr(b, "text", "") for b in resp.content if getattr(b, "type", "") == "text")
            tool_input = next((b.input for b in resp.content if getattr(b, "type", "") == "tool_use"), None)
            out = {"text": text, "tool_input": tool_input, "stop_reason": resp.stop_reason,
                   "usage": {"input_tokens": resp.usage.input_tokens, "output_tokens": resp.usage.output_tokens},
                   "model": getattr(resp, "model", self.model)}
        out.setdefault("text", "")
        out.setdefault("tool_input", None)
        out.setdefault("usage", {})
        out.setdefault("stop_reason", "")
        out.setdefault("model", self.model)
        out["latency_s"] = round(time.time() - t0, 2)
        return out
