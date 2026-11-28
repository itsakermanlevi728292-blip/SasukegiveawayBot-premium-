"""
services/image_moderation.py
Optional Premium image/content protection (spec 63-64). Downloads a
Telegram photo via the Bot API (a fully supported operation) and asks
a vision-capable model to classify it. Conservative: only a clear REJECT
triggers moderation action, and only if the bot actually has permission
to delete/restrict in that chat — never attempts to bypass Telegram
permissions.

Uses Groq (see services/ai_moderation.py's module docstring for why —
short version: Google stopped issuing the key format this used to rely
on). qwen/qwen3.6-27b is Groq's current free-tier vision-capable model.

NOTE: this used to be "meta-llama/llama-4-scout-17b-16e-instruct", but
Groq deprecated that model on the free/developer tier (shutdown
07/17/2026) — requests to it now fail outright. qwen/qwen3.6-27b is
Groq's recommended vision-capable replacement; see
https://console.groq.com/docs/deprecations and
https://console.groq.com/docs/vision
"""
from __future__ import annotations
import logging
from telegram import Bot, File as TgFile
from services.groq_client import GroqClient
from services.api_pool import ApiKeyPool
from services.ai_moderation import Classification, _is_retryable

logger = logging.getLogger("image_moderation")

IMAGE_MODEL = "qwen/qwen3.6-27b"

IMAGE_PROMPT = """Classify this image for a public giveaway/voting bot's participant \
content. Respond ONLY with strict JSON: {"classification": "SAFE|SUSPICIOUS|REJECT", "reason": "short reason"}
REJECT = clearly prohibited (explicit sexual content, graphic violence, hate symbols).
SUSPICIOUS = borderline, needs human review.
SAFE = ordinary content."""


class ImageModerationService:
    def __init__(self, bot: Bot, pool: ApiKeyPool, client_factory=GroqClient):
        self.bot = bot
        self.pool = pool
        self._client_factory = client_factory

    async def classify_photo(self, file_id: str) -> tuple[Classification, str]:
        if not self.pool.has_keys():
            return Classification.UNCERTAIN, "AI moderation not configured"
        key_status = self.pool.get_available_key()
        if key_status is None:
            return Classification.UNCERTAIN, "All API keys temporarily unavailable"

        try:
            tg_file: TgFile = await self.bot.get_file(file_id)
            image_bytes = bytes(await tg_file.download_as_bytearray())
        except Exception as e:
            logger.error("Image moderation download failed: %s", e)
            return Classification.UNCERTAIN, "Could not download image"

        import json
        tried: list = []
        while True:
            try:
                client = self._client_factory(api_key=key_status.key)
                response = await client.aio.models.generate_content(
                    model=IMAGE_MODEL,
                    contents=[
                        IMAGE_PROMPT,
                        {"mime_type": "image/jpeg", "data": image_bytes},
                    ],
                    # qwen3.6-27b is a reasoning model whose default
                    # reasoning_format ("raw") embeds <think>...</think>
                    # chatter INSIDE the text we parse as JSON below —
                    # that would break json.loads() on every single call.
                    # "none" turns reasoning off entirely (fastest, and
                    # guarantees clean JSON-only content).
                    reasoning_effort="none",
                )
                raw = (response.text or "").strip()
                raw = raw.removeprefix("```json").removeprefix("```").removesuffix("```").strip()
                parsed = json.loads(raw)
                classification = Classification(parsed.get("classification", "SUSPICIOUS"))
                self.pool.report_success(key_status)
                return classification, parsed.get("reason", "")
            except Exception as e:
                self.pool.report_failure(key_status, str(e))
                logger.error("Image moderation failed: %s", e)
                tried.append(key_status)
                if not tried[1:] and _is_retryable(str(e)):
                    next_key = self.pool.get_available_key(exclude=key_status)
                    if next_key is not None:
                        key_status = next_key
                        continue
                return Classification.UNCERTAIN, "AI request failed"
