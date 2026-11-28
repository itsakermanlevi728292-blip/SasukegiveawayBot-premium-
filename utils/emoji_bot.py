"""
utils/emoji_bot.py

Single choke point that makes premium custom emoji work in message
TEXT (bodies and captions) — the text-side counterpart to
utils/keyboards.py, which is already the single choke point that makes
them work on BUTTONS via icon_id_for().

Without this, fixing the "premium emoji not working in the text area"
bug would mean editing ~40+ call sites across handlers/*.py and
services/*.py that each interpolate a plain emoji straight into a
string (see utils/premium_emoji.py's emojify_html() docstring for why).
Instead, this Bot subclass intercepts every outgoing send_message /
edit_message_text / send_photo / edit_message_caption / send_document
call and swaps in <tg-emoji> tags — but ONLY when that specific call is
using parse_mode="HTML" (the same condition utils/premium_emoji.tg_emoji()
already requires). Plain-text calls are left completely untouched,
since injecting an HTML tag there would show the literal tag to the
user instead of rendering as an emoji.

HOW THIS GETS WIRED IN
-----------------------
main.py swaps the class of the ExtBot instance ApplicationBuilder
already constructs (`app.bot.__class__ = PremiumEmojiBot`) right after
`.build()`. That's enough — PremiumEmojiBot adds no new attributes or
different __init__, it only overrides the methods below — so every
`update.message.reply_text(...)`, `query.edit_message_text(...)`,
`context.bot.send_message(...)`, etc. across the whole app automatically
routes through the same already-constructed bot instance and picks up
these overrides, with zero changes needed anywhere else.

ENTITY-ERROR FALLBACK (self-heals the class of bug that crashed the
giveaway wizard: a mapped emoji, e.g. a plain "→" arrow, that Telegram's
<tg-emoji> tag refuses as content, raising BadRequest: Entity_text_invalid)
---------------------------------------------------------------------------
utils/keyboards.py already has a global kill-switch for BUTTON icons
(icons_supported()/set_icons_supported() in utils/premium_emoji.py,
tripped by the startup probe and the global error handler in main.py) —
if Telegram rejects icon_custom_emoji_id, every button anywhere in the
app quietly stops attempting icons. TEXT tags had no equivalent: one bad
entry in PREMIUM_EMOJI_IDS meant every message containing it failed to
send at all, with no fallback. _call_emojified() below closes that gap:
if the emoji-upgraded text/caption is what Telegram rejects, it retries
once with the original, un-upgraded text — so a bad id degrades that one
message to plain emoji instead of failing the send outright.
"""
from __future__ import annotations
import logging
import html
from telegram.ext import ExtBot
from telegram.error import BadRequest

from utils.premium_emoji import BAD_EMOJI, emoji_in, emojify_html
from utils.small_caps import sc

logger = logging.getLogger("emoji_bot")


def _is_html(parse_mode) -> bool:
    return parse_mode == "HTML" or (
        parse_mode is not None and getattr(parse_mode, "value", None) == "HTML"
    )


def _is_entity_error(exc: BadRequest) -> bool:
    """True for a BadRequest caused by a malformed/invalid message entity —
    e.g. "Entity_text_invalid" (the bug that crashed the giveaway wizard:
    an emoji mapped in PREMIUM_EMOJI_IDS that Telegram's <tg-emoji> tag
    won't accept as content) or a bad/expired custom_emoji_id. Deliberately
    narrow (only matches entity/emoji-parsing wording) so it never masks
    an unrelated BadRequest, e.g. a bad chat_id or a blocked user."""
    msg = str(exc).lower()
    return "entity" in msg or "custom_emoji" in msg or "custom emoji" in msg


_STORAGE_PREFIX = "<b>STORAGE_RECORD</b>"


def _quote_outgoing(text, parse_mode=None):
    """Render every user-facing bot message/caption as a Telegram blockquote.

    Existing HTML is preserved only when the caller explicitly selected HTML;
    plain-text messages are escaped before being wrapped. Machine-readable
    storage records are intentionally excluded. Already-quoted content is not
    wrapped a second time.
    """
    if not isinstance(text, str) or text.startswith(_STORAGE_PREFIX):
        return text, parse_mode
    if text.lstrip().startswith("<blockquote>") and text.rstrip().endswith("</blockquote>"):
        return text, "HTML"
    if _is_html(parse_mode):
        body = text
    else:
        body = html.escape(text)
    return f"<blockquote>{body}</blockquote>", "HTML"


def _font(text):
    """Small-caps every outgoing text/caption, EXCEPT storage-channel
    records (machine-read JSON/headers that must stay byte-exact)."""
    if not isinstance(text, str) or text.startswith(_STORAGE_PREFIX):
        return text
    return sc(text)


class PremiumEmojiBot(ExtBot):
    """Drop-in ExtBot replacement — see module docstring."""

    # ExtBot (and its whole base chain: Bot, TelegramObject) declares
    # __slots__ for every attribute — it has no __dict__. A subclass that
    # doesn't also declare __slots__ = () implicitly gets a __dict__ added,
    # which changes the instance memory layout. `app.bot.__class__ = ...`
    # requires the old and new class to have identical layout, so without
    # this line the reassignment in main.py raises:
    #   TypeError: __class__ assignment: 'PremiumEmojiBot' object layout
    #   differs from 'ExtBot'
    # This class adds no new instance attributes, so an empty slots tuple
    # is correct and keeps the layout identical to ExtBot.
    __slots__ = ()

    @staticmethod
    async def _call_emojified(bound_super_method, kwargs: dict, args: tuple, key: str, original: str):
        """Await bound_super_method(*args, **kwargs), where kwargs[key] has already been
        upgraded to include <tg-emoji> tags.

        If Telegram rejects the upgraded text (entity error), do NOT throw away every premium
        emoji of the message at once: leave out one emoji after the other (a bad ID or a symbol
        Telegram does not accept as custom emoji) until the message goes through, so the good
        emoji keep their premium look. Only when nothing works does it send the plain text."""
        # DIAGNOSTIC: shows in the logs how many premium emoji tags go out with each message.
        # tags=0 -> the text had no emoji from the list / emojify did not run.
        # tags>0 but plain emoji on screen -> Telegram is not showing custom emoji for this bot.
        logger.info("emoji_bot: %s goes out with tags=%d", key, str(kwargs.get(key, "")).count("<tg-emoji"))
        try:
            return await bound_super_method(*args, **kwargs)
        except BadRequest as e:
            if kwargs.get(key) == original or not _is_entity_error(e):
                raise
            logger.warning("Emoji-upgraded %s rejected by Telegram (%s) - leaving out the bad emoji.", key, e)

        chars = emoji_in(original)

        async def _try(excluded: set[str]):
            kwargs[key] = emojify_html(original, exclude=frozenset(excluded))
            return await bound_super_method(*args, **kwargs)

        # 1) leave out ONE emoji at a time: finds the single bad emoji, the rest stay premium
        for char in chars:
            try:
                result = await _try({char})
            except BadRequest as e2:
                if not _is_entity_error(e2):
                    raise
                continue
            BAD_EMOJI.add(char)  # do not try this emoji again
            logger.warning("Emoji %r is rejected by Telegram, it stays plain from now on.", char)
            return result

        # 2) more than one bad emoji: leave them out one after the other
        excluded: set[str] = set()
        for char in chars:
            excluded.add(char)
            try:
                return await _try(excluded)
            except BadRequest as e3:
                if not _is_entity_error(e3):
                    raise

        kwargs[key] = original
        return await bound_super_method(*args, **kwargs)

    async def send_message(self, *args, **kwargs):
        if "text" in kwargs:
            original = kwargs["text"]
            if isinstance(original, str) and not original.startswith(_STORAGE_PREFIX):
                original = _font(original)
                quoted, mode = _quote_outgoing(original, kwargs.get("parse_mode"))
                kwargs["text"] = quoted
                kwargs["parse_mode"] = mode
                kwargs["text"] = emojify_html(quoted)
                return await self._call_emojified(super().send_message, kwargs, args, "text", quoted)
        return await super().send_message(*args, **kwargs)

    async def edit_message_text(self, *args, **kwargs):
        if "text" in kwargs:
            original = kwargs["text"]
            if isinstance(original, str) and not original.startswith(_STORAGE_PREFIX):
                original = _font(original)
                quoted, mode = _quote_outgoing(original, kwargs.get("parse_mode"))
                kwargs["text"] = emojify_html(quoted)
                kwargs["parse_mode"] = mode
                return await self._call_emojified(super().edit_message_text, kwargs, args, "text", quoted)
        return await super().edit_message_text(*args, **kwargs)

    async def send_photo(self, *args, **kwargs):
        key_mode = kwargs.get("parse_mode") or kwargs.get("caption_parse_mode")
        if "caption" in kwargs and isinstance(kwargs["caption"], str):
            original = _font(kwargs["caption"])
            if not original.startswith(_STORAGE_PREFIX):
                quoted, mode = _quote_outgoing(original, key_mode)
                kwargs["caption"] = emojify_html(quoted)
                kwargs["parse_mode"] = mode
                kwargs.pop("caption_parse_mode", None)
                return await self._call_emojified(super().send_photo, kwargs, args, "caption", quoted)
        return await super().send_photo(*args, **kwargs)

    async def edit_message_caption(self, *args, **kwargs):
        key_mode = kwargs.get("parse_mode") or kwargs.get("caption_parse_mode")
        if "caption" in kwargs and isinstance(kwargs["caption"], str):
            original = _font(kwargs["caption"])
            if not original.startswith(_STORAGE_PREFIX):
                quoted, mode = _quote_outgoing(original, key_mode)
                kwargs["caption"] = emojify_html(quoted)
                kwargs["parse_mode"] = mode
                kwargs.pop("caption_parse_mode", None)
                return await self._call_emojified(super().edit_message_caption, kwargs, args, "caption", quoted)
        return await super().edit_message_caption(*args, **kwargs)

    async def send_document(self, *args, **kwargs):
        key_mode = kwargs.get("parse_mode") or kwargs.get("caption_parse_mode")
        if "caption" in kwargs and isinstance(kwargs["caption"], str):
            original = _font(kwargs["caption"])
            if not original.startswith(_STORAGE_PREFIX):
                quoted, mode = _quote_outgoing(original, key_mode)
                kwargs["caption"] = emojify_html(quoted)
                kwargs["parse_mode"] = mode
                kwargs.pop("caption_parse_mode", None)
                return await self._call_emojified(super().send_document, kwargs, args, "caption", quoted)
        return await super().send_document(*args, **kwargs)

    async def answer_callback_query(self, *args, **kwargs):
        # Popup / toast text shown when a button is tapped.
        if "text" in kwargs:
            kwargs["text"] = _font(kwargs["text"])
        return await super().answer_callback_query(*args, **kwargs)

    async def send_video(self, *args, **kwargs):
        if isinstance(kwargs.get("caption"), str):
            original = _font(kwargs["caption"])
            quoted, mode = _quote_outgoing(original, kwargs.get("parse_mode") or kwargs.get("caption_parse_mode"))
            kwargs["caption"] = emojify_html(quoted)
            kwargs["parse_mode"] = mode
            kwargs.pop("caption_parse_mode", None)
            return await self._call_emojified(super().send_video, kwargs, args, "caption", quoted)
        return await super().send_video(*args, **kwargs)

    async def send_animation(self, *args, **kwargs):
        if isinstance(kwargs.get("caption"), str):
            original = _font(kwargs["caption"])
            quoted, mode = _quote_outgoing(original, kwargs.get("parse_mode") or kwargs.get("caption_parse_mode"))
            kwargs["caption"] = emojify_html(quoted)
            kwargs["parse_mode"] = mode
            kwargs.pop("caption_parse_mode", None)
            return await self._call_emojified(super().send_animation, kwargs, args, "caption", quoted)
        return await super().send_animation(*args, **kwargs)
