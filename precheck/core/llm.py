"""Thin Claude wrapper: JSON-only completions, prompt caching of the shared prefix, cost ledger.

All agents call `complete_json` so token use is counted in one place (budget guard, step 9).
Tiers (config via env): MODEL_FAST for classification, MODEL_STRONG for policy compile/scans.
"""
import json
import os
import time
from dataclasses import dataclass, field

MODEL_FAST = os.getenv("PRECHECK_MODEL_FAST", "claude-haiku-5-5")
MODEL_STRONG = os.getenv("PRECHECK_MODEL_STRONG", "claude-sonnet-5-5")


class BudgetExceeded(RuntimeError):
    pass


@dataclass
class Ledger:
    max_calls: int | None = None
    calls: int = 0
    input_tokens: int = 0
    output_tokens: int = 0
    cached_input_tokens: int = 0
    by_agent: dict = field(default_factory=dict)

    def check(self):
        if self.max_calls is not None and self.calls >= self.max_calls:
            raise BudgetExceeded(f"call budget {self.max_calls} reached")

    def add(self, agent: str, usage):
        self.calls += 1
        i, o = getattr(usage, "input_tokens", 0) or 0, getattr(usage, "output_tokens", 0) or 0
        c = getattr(usage, "cache_read_input_tokens", 0) or 0
        self.input_tokens += i; self.output_tokens += o; self.cached_input_tokens += c
        a = self.by_agent.setdefault(agent, {"calls": 0, "in": 0, "out": 0})
        a["calls"] += 1; a["in"] += i; a["out"] += o


def make_client():
    """Auth precedence: ANTHROPIC_API_KEY, then a Claude OAuth token.

    The OAuth token comes from CLAUDE_CODE_OAUTH_TOKEN or, if unset, is read (read-only, at call
    time) from ~/.claude/.credentials.json. It is never copied into the repo, logged or refreshed
    here; when it expires, re-login with Claude Code.
    """
    import anthropic
    if os.getenv("ANTHROPIC_API_KEY"):
        return anthropic.Anthropic()
    token = os.getenv("CLAUDE_CODE_OAUTH_TOKEN")
    if not token:
        try:
            cred = json.load(open(os.path.expanduser("~/.claude/.credentials.json")))["claudeAiOauth"]
            if cred["expiresAt"] / 1000 < time.time():
                raise RuntimeError("Claude OAuth token expired: run Claude Code to re-login")
            token = cred["accessToken"]
        except (OSError, KeyError, ValueError):
            raise RuntimeError("No credentials: set ANTHROPIC_API_KEY or log in to Claude Code")
    return anthropic.Anthropic(auth_token=token, default_headers={"anthropic-beta": "oauth-2025-04-20"})


def _parse_json(text: str) -> dict:
    text = text.strip()
    if text.startswith("```"):
        text = text.split("\n", 1)[1].rsplit("```", 1)[0]
    return json.loads(text)


def complete_json(*, agent: str, model: str, system: str, user: str, ledger: Ledger,
                  client=None, max_tokens: int = 8000) -> dict:
    """One call; `system` is marked cacheable so repeated calls reuse the prefix."""
    ledger.check()
    if client is None:
        client = make_client()
    msg = client.messages.create(
        model=model, max_tokens=max_tokens, temperature=0,
        system=[{"type": "text", "text": system, "cache_control": {"type": "ephemeral"}}],
        messages=[{"role": "user", "content": user}],
    )
    ledger.add(agent, msg.usage)
    return _parse_json("".join(b.text for b in msg.content if b.type == "text"))
