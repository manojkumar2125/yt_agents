"""Thin wrapper around the Anthropic API shared by all agents."""
import base64
import json
import os
import re
import sys

import anthropic

_client = None

# --- cost tracking: every call is counted per agent (module that called ask) and per model ---
# USD per million tokens (input, output). Haiku defaults to the Sonnet rate on purpose: the report
# then never under-counts. Override with PRICE_<MODEL>=in,out e.g. PRICE_HAIKU=1,5. Billing page is the truth.
PRICES = {"sonnet": (2.0, 10.0), "haiku": (2.0, 10.0)}
USAGE = {}   # (agent, model) -> {"calls", "input", "output"}


def _price(model):
    kind = "haiku" if "haiku" in model else "sonnet"
    env = os.getenv(f"PRICE_{kind.upper()}")
    return tuple(float(x) for x in env.split(",")) if env else PRICES[kind]


def _agent():
    f = sys._getframe(1)
    while f and f.f_globals.get("__name__") == __name__:
        f = f.f_back
    return (f.f_globals.get("__name__", "?") if f else "?")


def spent():
    total = 0.0
    for (_, model), u in USAGE.items():
        pin, pout = _price(model)
        total += (u["input"] * pin + u["output"] * pout) / 1e6
    return total


def report():
    """Plain-text cost summary for this run, by agent and model."""
    rows, total = [], spent()
    for (agent, model), u in sorted(USAGE.items()):
        pin, pout = _price(model)
        usd = (u["input"] * pin + u["output"] * pout) / 1e6
        rows.append(f"  {agent:<14} {model:<18} {u['calls']:>3} calls  {u['input']:>8} in  {u['output']:>7} out  ${usd:.3f}")
    return "API cost this run (estimate):\n" + ("\n".join(rows) or "  no calls") + f"\n  TOTAL ${total:.3f}"


def _get_client():
    global _client
    if _client is None:
        # A stray ANTHROPIC_AUTH_TOKEN in the shell causes "Invalid bearer token" 401s; use the API key only.
        os.environ.pop("ANTHROPIC_AUTH_TOKEN", None)
        key = (os.getenv("ANTHROPIC_API_KEY") or "").strip().strip('"').strip("'")
        if not key.startswith("sk-ant-"):
            raise RuntimeError("ANTHROPIC_API_KEY is missing or doesn't start with 'sk-ant-'. Check your .env file.")
        # Ask for uncompressed replies: some conda setups have a brotli/zstd version that breaks decoding.
        _client = anthropic.Anthropic(api_key=key, default_headers={"Accept-Encoding": "identity"})
    return _client


def ask(system: str, prompt: str, max_tokens: int = 4000, images=None, light: bool = False) -> str:
    """Send one prompt (optionally with image file paths) and return the text reply.
    light=True uses the cheaper model (CLAUDE_MODEL_LIGHT, default Haiku 5.5) for simple jobs."""
    model = os.getenv("CLAUDE_MODEL_LIGHT", "claude-haiku-5-5") if light else os.getenv("CLAUDE_MODEL", "claude-sonnet-5-5")
    content = []
    for path in images or []:
        with open(path, "rb") as f:
            data = base64.b64encode(f.read()).decode()
        content.append({"type": "image", "source": {"type": "base64", "media_type": "image/jpeg", "data": data}})
    content.append({"type": "text", "text": prompt})
    cap = float(os.getenv("MAX_RUN_USD", "0") or 0)   # safety: stop spending once this run passes the cap
    if cap and spent() >= cap:
        raise RuntimeError(f"budget cap reached: estimated ${spent():.2f} >= MAX_RUN_USD ${cap:.2f}")
    r = _get_client().messages.create(
        model=model,
        max_tokens=max_tokens,
        system=system,
        messages=[{"role": "user", "content": content}],
    )
    u = USAGE.setdefault((_agent(), model), {"calls": 0, "input": 0, "output": 0})
    u["calls"] += 1
    u["input"] += (r.usage.input_tokens or 0) + (getattr(r.usage, "cache_creation_input_tokens", 0) or 0)
    u["output"] += r.usage.output_tokens or 0
    # The reply can start with a "thinking" block; keep only the text blocks.
    return "".join(b.text for b in r.content if getattr(b, "type", "") == "text")


def ask_json(system: str, prompt: str, max_tokens: int = 4000, images=None, light: bool = False):
    text = ask(system + "\nRespond with valid JSON only. No markdown fences, no commentary.", prompt, max_tokens, images, light)
    for attempt in range(3):
        match = re.search(r"\{.*\}|\[.*\]", text, re.S)
        if not match:
            raise ValueError(f"Model did not return JSON: {text[:200]}")
        try:
            return json.loads(match.group(0))
        except json.JSONDecodeError as e:
            if attempt == 2:
                raise
            print(f"  (model returned malformed JSON: {e}; asking it to repair, try {attempt + 1}/2)")
            text = ask(
                "You repair broken JSON. Output only the corrected JSON, with the same content.",
                f"This JSON is invalid ({e}). Typical causes: unescaped double quotes inside strings, "
                f"missing commas, trailing text. Fix it:\n\n{match.group(0)}",
                max_tokens,
                None,
                light,
            )