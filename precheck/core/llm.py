"""Thin Claude wrapper: JSON-only completions, prompt caching of the shared prefix, cost ledger.

All agents call `complete_json` so token use is counted in one place (budget guard, step 9).
Tiers (config via env): MODEL_FAST for classification, MODEL_STRONG for policy compile/scans.
"""
import json
import os
import threading
from contextlib import contextmanager
from dataclasses import dataclass, field

from precheck.core import tracing

MODEL_FAST = os.getenv("PRECHECK_MODEL_FAST", "claude-haiku-5-5")
MODEL_STRONG = os.getenv("PRECHECK_MODEL_STRONG", "claude-sonnet-5-5")


class BudgetExceeded(RuntimeError):
    pass


_local = threading.local()  # per-thread collector of the events one piece of work produced
_lock = threading.Lock()    # the ledger is shared by the threads of the parallel stages


@dataclass
class Ledger:
    max_calls: int | None = None
    calls: int = 0
    input_tokens: int = 0
    output_tokens: int = 0
    cached_input_tokens: int = 0
    by_agent: dict = field(default_factory=dict)
    events: list = field(default_factory=list)
    reused: dict = field(default_factory=dict)   # stage -> readings served from the cache (a model call avoided)
    saved: dict = field(default_factory=dict)    # tokens those readings originally cost (when known)
    saved_unknown: int = 0                       # reused readings whose original cost was not recorded

    @contextmanager
    def collect(self):
        """Events recorded by THIS thread inside the block (what one reading cost), safe under parallel work."""
        bucket, prev = [], getattr(_local, "bucket", None)
        _local.bucket = bucket
        try:
            yield bucket
        finally:
            _local.bucket = prev

    def check(self):
        if self.max_calls is not None and self.calls >= self.max_calls:
            raise BudgetExceeded(f"call budget {self.max_calls} reached")

    def reuse(self, agent: str, saved: dict | None = None):
        """A cached reading was used instead of a model call. `saved` = what that reading originally cost."""
        with _lock:
            self.reused[agent] = self.reused.get(agent, 0) + 1
            if not saved:
                self.saved_unknown += 1
                return
            for k, v in saved.items():
                self.saved[k] = self.saved.get(k, 0) + (v or 0)

    def add(self, agent: str, usage, model: str | None = None, ok: bool = True):
        """Record one call. Failed calls (ok=False) are recorded too: they can still spend tokens."""
        g = lambda k: getattr(usage, k, 0) or 0
        i, o, c, cc = g("input_tokens"), g("output_tokens"), g("cache_read_input_tokens"), g("cache_creation_input_tokens")
        ev = {"agent": agent, "model": model or "unknown", "in": i, "out": o, "cache_read": c, "cache_creation": cc, "ok": ok}
        with _lock:
            self.calls += 1
            self.input_tokens += i; self.output_tokens += o; self.cached_input_tokens += c
            a = self.by_agent.setdefault(agent, {"calls": 0, "in": 0, "out": 0})
            a["calls"] += 1; a["in"] += i; a["out"] += o
            self.events.append(ev)
        bucket = getattr(_local, "bucket", None)
        if bucket is not None:
            bucket.append(ev)
        tracing.record_usage(agent, model, i, o)


def _usage(res) -> type:
    u = (getattr(res, "usage", None) or {}) if res else {}
    return type("U", (), {k: u.get(k, 0) for k in ("input_tokens", "output_tokens",
                                                    "cache_read_input_tokens", "cache_creation_input_tokens")})


def _parse_json(text: str) -> dict:
    text = text.strip()
    if text.startswith("```"):
        text = text.split("\n", 1)[1].rsplit("```", 1)[0]
    return json.loads(text)


BACKEND = os.getenv("PRECHECK_LLM_BACKEND", "agent_sdk")  # "agent_sdk" | "api"


def _sdk_call(model: str, system: str, user: str, ledger: "Ledger", agent: str) -> str:
    """Claude Agent SDK backend: runs the bundled, unmodified Claude Code binary, which signs in
    with the user's own Claude login. This app never reads, stores or forwards any token.
    No tools, one turn, no user/project settings: a plain completion."""
    import asyncio
    from claude_agent_sdk import AssistantMessage, ClaudeAgentOptions, ResultMessage, TextBlock, query

    opts = ClaudeAgentOptions(model=model, system_prompt=system, tools=[], max_turns=1,
                              setting_sources=[], permission_mode="default")

    async def go():
        text, usage = [], None
        async for m in query(prompt=user, options=opts):
            if isinstance(m, AssistantMessage):
                text += [b.text for b in m.content if isinstance(b, TextBlock)]
            elif isinstance(m, ResultMessage):
                usage = m
                if m.is_error:
                    ledger.add(agent, _usage(m), model, ok=False)
                    raise RuntimeError(f"Claude call failed: {m.result}")
        return "".join(text), usage

    out, res = asyncio.run(go())
    ledger.add(agent, _usage(res), model)
    return out


@tracing.traceable(run_type="llm", name="complete_json", process_inputs=tracing.mask_llm_inputs,
                   process_outputs=tracing.mask_llm_outputs)
def complete_json(*, agent: str, model: str, system: str, user: str, ledger: Ledger,
                  client=None, max_tokens: int = 8000) -> dict:
    """One JSON completion through the configured backend.

    `client` (an Anthropic-style object) is for tests and for BACKEND="api"
    (needs ANTHROPIC_API_KEY); the default backend is the Agent SDK.
    """
    ledger.check()
    if client is None and BACKEND == "agent_sdk":
        return _parse_json(_sdk_call(model, system + "\nReturn JSON only.", user, ledger, agent))
    if client is None:
        import anthropic
        client = anthropic.Anthropic()
    msg = client.messages.create(
        model=model, max_tokens=max_tokens, temperature=0,
        system=[{"type": "text", "text": system, "cache_control": {"type": "ephemeral"}}],
        messages=[{"role": "user", "content": user}],
    )
    ledger.add(agent, msg.usage, model)
    return _parse_json("".join(b.text for b in msg.content if b.type == "text"))


@tracing.traceable(run_type="llm", name="complete_json_vision", process_inputs=tracing.mask_llm_inputs,
                   process_outputs=tracing.mask_llm_outputs)
def complete_json_vision(*, agent: str, model: str, system: str, user: str, image_paths: list[str],
                         ledger: Ledger) -> dict:
    """Vision call via the Agent SDK: the model may only Read the given image files."""
    import asyncio
    from pathlib import Path
    from claude_agent_sdk import AssistantMessage, ClaudeAgentOptions, ResultMessage, TextBlock, query

    ledger.check()
    dirs = sorted({str(Path(p).resolve().parent) for p in image_paths})
    opts = ClaudeAgentOptions(model=model, system_prompt=system + "\nReturn JSON only.", tools=["Read"],
                              allowed_tools=["Read"], max_turns=4, setting_sources=[],
                              cwd=dirs[0], add_dirs=dirs)
    prompt = user + "\nImage file(s) to read with the Read tool:\n" + "\n".join(str(Path(p).resolve()) for p in image_paths)

    async def go():
        text, res = [], None
        async for m in query(prompt=prompt, options=opts):
            if isinstance(m, AssistantMessage):
                text = [b.text for b in m.content if isinstance(b, TextBlock)] or text  # keep last text turn
            elif isinstance(m, ResultMessage):
                res = m
                if m.is_error:
                    ledger.add(agent, _usage(m), model, ok=False)
                    raise RuntimeError(f"Claude call failed: {m.result}")
        return "".join(text), res

    out, res = asyncio.run(go())
    ledger.add(agent, _usage(res), model)
    return _parse_json(out)
