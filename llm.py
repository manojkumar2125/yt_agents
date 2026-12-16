"""Thin wrapper around the Anthropic API shared by all agents."""
import base64
import json
import os
import re

import anthropic

_client = None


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
    r = _get_client().messages.create(
        model=model,
        max_tokens=max_tokens,
        system=system,
        messages=[{"role": "user", "content": content}],
    )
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