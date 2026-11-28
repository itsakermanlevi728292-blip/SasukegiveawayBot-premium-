"""
services/groq_client.py
Minimal Groq chat-completions client, shaped like google.genai.Client
(client.aio.models.generate_content(model=..., contents=...) -> object
with a .text attribute) so it drops into AiModerationService and
ImageModerationService without changing their call sites or the
existing tests written against that shape.

Why Groq: it's a free, no-credit-card API for open models (Llama, etc.)
authenticated with a plain "Authorization: Bearer <key>" header — a
completely different credential system from Google's, so it is
unaffected by the AIza/AQ. Gemini key-format issue (see api_pool.py).

`contents` supports exactly what our two callers pass:
  - a plain string prompt (ai_moderation.py)
  - a list mixing a string prompt with one image dict of the form
    {"mime_type": "image/jpeg", "data": <raw bytes>} (image_moderation.py)
"""
from __future__ import annotations
import base64

import httpx

GROQ_CHAT_COMPLETIONS_URL = "https://api.groq.com/openai/v1/chat/completions"
DEFAULT_TIMEOUT = 30.0


class _GroqResponse:
    def __init__(self, text: str):
        self.text = text


def _to_groq_messages(contents) -> list[dict]:
    if isinstance(contents, str):
        return [{"role": "user", "content": contents}]

    parts: list[dict] = []
    for item in contents:
        if isinstance(item, str):
            parts.append({"type": "text", "text": item})
        elif isinstance(item, dict) and "data" in item:
            mime_type = item.get("mime_type", "image/jpeg")
            b64 = base64.b64encode(item["data"]).decode("ascii")
            parts.append({
                "type": "image_url",
                "image_url": {"url": f"data:{mime_type};base64,{b64}"},
            })
    if len(parts) == 1 and parts[0]["type"] == "text":
        return [{"role": "user", "content": parts[0]["text"]}]
    return [{"role": "user", "content": parts}]


class _GroqModels:
    def __init__(self, api_key: str):
        self._api_key = api_key

    async def generate_content(self, model: str, contents, **extra):
        """`extra` is forwarded straight into the request body — used by
        callers to pass model-specific reasoning controls (see
        ai_moderation.py / image_moderation.py) so that a reasoning
        model's <think>...</think> chatter never lands in `.text` and
        breaks the caller's strict json.loads()."""
        messages = _to_groq_messages(contents)
        async with httpx.AsyncClient(timeout=DEFAULT_TIMEOUT) as client:
            resp = await client.post(
                GROQ_CHAT_COMPLETIONS_URL,
                headers={"Authorization": f"Bearer {self._api_key}"},
                json={"model": model, "messages": messages, **extra},
            )
            if resp.status_code >= 400:
                # BUG FIX: resp.raise_for_status()'s default message is just
                # the status line ("400 Bad Request" / "401 Unauthorized")
                # — it throws away the JSON body, which is exactly where
                # Groq puts the actual reason (invalid/revoked key, no
                # access to this model on your account, a rejected
                # parameter, rate limit, etc.). That generic message is
                # ALL that ever reached ApiKeyPool.report_failure() and
                # therefore all that /admin ai's "Recent errors" list could
                # ever show — so a report of "the key IS set and it still
                # doesn't work" was undiagnosable even by checking that
                # screen: every failure looked identical regardless of
                # cause. Pulling the real detail out of the body here means
                # /admin ai now shows the actual reason.
                try:
                    body = resp.json()
                    detail = body.get("error", {}).get("message") or body
                except Exception:
                    detail = resp.text[:300]
                raise httpx.HTTPStatusError(
                    f"{resp.status_code} {resp.reason_phrase}: {detail}",
                    request=resp.request, response=resp,
                )
            data = resp.json()
        text = data["choices"][0]["message"]["content"]
        return _GroqResponse(text)


class _GroqAio:
    def __init__(self, api_key: str):
        self.models = _GroqModels(api_key)


class GroqClient:
    """Drop-in replacement for google.genai.Client's shape/usage."""

    def __init__(self, api_key: str):
        self.aio = _GroqAio(api_key)
