"""
handlers/start.py — /start, mandatory membership gate, and home menu.

REWRITTEN:
  - /start now actually enforces the mandatory required-channel
    subscription (spec: "MANDATORY CHANNEL SUBSCRIPTION BEFORE BOT
    ACCESS") before showing anything else. Previously there was no
    membership check here at all — every user, member or not, went
    straight to the home menu.
  - The unfinished Settings screen ("aren't configurable yet... a good
    next feature to add") is gone, along with its home-menu button.
  - Leaderboard is no longer offered as a home-menu button (it's
    event-level only, reached from inside a giveaway).
"""
from __future__ import annotations
import time
import asyncio
import logging
from utils.telegram_helpers import safe_edit
from telegram import Update
from telegram.error import TelegramError
from telegram.ext import ContextTypes
from config import CONFIG
from services.membership_service import MembershipService
from utils.formatting import home_menu_text, premium_status_text, heading, esc
from utils.small_caps import sc
from utils.keyboards import home_menu, back_home, membership_gate_keyboard


log = logging.getLogger(__name__)


async def _send_home(update, user, *, banner_file_id: str | None = None):
    """Home menu, with the welcome banner when one is usable.

    Raises TelegramError if the banner file_id is rejected — the caller
    handles that and falls back to text."""
    text = home_menu_text(user.first_name or user.username or "there")
    if banner_file_id:
        await update.message.reply_photo(
            photo=banner_file_id, caption=text, has_spoiler=True,
            parse_mode="HTML", reply_markup=home_menu(),
        )
    else:
        await update.message.reply_text(
            f"<blockquote>{text}</blockquote>", parse_mode="HTML", reply_markup=home_menu(),
        )


def _join_url() -> str:
    channel = CONFIG.required_channel
    return f"https://t.me/{channel.lstrip('@')}"


async def _track_bot_user(context: ContextTypes.DEFAULT_TYPE, user) -> None:
    """Records that this Telegram user has started the bot at least once
    (spec: /admin broadcast targets exactly this list — every DM the bot
    can legally message, and nothing else). Deliberately recorded here,
    at the very top of /start, BEFORE the mandatory-channel membership
    gate below — someone who hasn't joined the required channel yet has
    still started the bot and should still be broadcastable to; gating
    the tracking on membership would silently exclude them.

    Idempotent: a returning user just gets last_seen_at refreshed, never
    a duplicate record (save_if_unique is keyed on user_id)."""
    records = context.bot_data.get("records")
    if records is None:
        return
    now = time.time()
    rec, created = await records.save_if_unique(
        "BOT_USER",
        unique_fields={"user_id": user.id},
        data={
            "user_id": user.id,
            "username": user.username,
            "first_seen_at": now,
            "last_seen_at": now,
        },
    )
    if not created:
        await records.update(rec.id, data={"last_seen_at": now, "username": user.username})


def _gate_text(failed: bool = False) -> str:
    if failed:
        return (
            f"{heading('🔒', 'ACCESS REQUIRED')}\n\n"
            f"❌ You haven't joined the channel yet.\n\n"
            f"Please join the channel first, then tap Check Membership again."
        )
    return (
        f"{heading('🔒', 'ACCESS REQUIRED')}\n\n"
        f"Please join our official channel to use the bot."
    )


async def _required_chat_refs(context: ContextTypes.DEFAULT_TYPE):
    """Only owner-configured force-join chats; no hardcoded channel gate."""
    refs = []
    records = context.bot_data.get("records")
    if records:
        extra = await records.find("CONFIG", key="force_join_channel")
        for rec in extra:
            if rec.status == "active" and rec.data.get("active", True) and rec.data.get("chat_id") is not None:
                refs.append(rec.data["chat_id"])
    # Preserve order while deduplicating numeric IDs/usernames.
    return list(dict.fromkeys(refs))


async def _membership_keyboard_links(context: ContextTypes.DEFAULT_TYPE):
    links = []
    records = context.bot_data.get("records")
    if records:
        extra = await records.find("CONFIG", key="force_join_channel")
        for rec in extra:
            if rec.status != "active" or not rec.data.get("active", True):
                continue
            url = rec.data.get("join_url")
            if url:
                title = rec.data.get("title", "Required Group")
                links.append((f"🔒 Join {title[:35]}", url))
    return links


async def _is_member(context: ContextTypes.DEFAULT_TYPE, user_id: int) -> bool:
    membership_service: MembershipService = context.bot_data["membership_service"]
    refs = await _required_chat_refs(context)
    results = await asyncio.gather(*(membership_service.is_member(user_id, ref) for ref in refs))
    return all(results)


async def start_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user = update.effective_user
    await _track_bot_user(context, user)

    # Real, live Telegram verification — never assume a click means the
    # user actually joined.
    if not await _is_member(context, user.id):
        # Preserve a deep-link giveaway id (if any) so that once membership
        # is verified, the user lands in the giveaway they actually opened
        # the link for, instead of the generic home menu.
        if context.args:
            context.user_data["pending_deep_link"] = context.args[0]
        await update.message.reply_text(
            _gate_text(), parse_mode="HTML", reply_markup=membership_gate_keyboard(await _membership_keyboard_links(context))
        )
        return

    if context.args:
        from handlers.participant import join_cmd
        await join_cmd(update, context)
        return

    records = context.bot_data.get("records")
    banner = await records.find_one("CONFIG", key="welcome_banner") if records else None

    banner_file_id = banner.data.get("file_id") if banner else None

    try:
        await _send_home(update, user, banner_file_id=banner_file_id)
    except TelegramError as exc:
        # A stored banner file_id can stop working — most often because
        # the BOT TOKEN changed (file_ids are tied to the bot that first
        # received the file and never transfer between bots), or because
        # the original photo was deleted. Telegram then answers
        # "Wrong file identifier/HTTP URL specified" and, without this
        # guard, /start hard-fails for EVERY user until an admin notices.
        #
        # So: fall back to the text home menu, retire the dead file_id so
        # the next /start doesn't repeat the failure, and tell the owner
        # once with the fix. Never let a cosmetic banner block bot access.
        if not banner_file_id:
            raise   # not a banner problem — let the error handler report it
        log.warning("Welcome banner file_id rejected by Telegram: %s", exc)

        if records and banner:
            # Clearing file_id (not just flagging the status) is what
            # actually stops the retry: find_one() matches on data fields
            # only and ignores status, so a "broken" record would still be
            # picked up on the next /start. update() merges into existing
            # data, so the "key" field is preserved and Admin Console → Welcome Image will
            # still find and reuse this same record on re-upload.
            await records.update(banner.id, data={"file_id": ""}, status="broken")

        await _send_home(update, user)

        try:
            await context.bot.send_message(
                chat_id=CONFIG.owner_id,
                text=(
                    "⚠️ <b>Welcome image could not be sent</b>\n\n"
                    "Telegram rejected the stored welcome image, so /start is "
                    "showing the text menu instead.\n\n"
                    "This usually means the bot token changed — image IDs "
                    "don't carry over between bots.\n\n"
                    "Fix: send <code>Admin Console → Welcome Image</code> and upload the image again."
                ),
                parse_mode="HTML",
            )
        except TelegramError:
            pass    # owner DM is a courtesy; never let it break /start


async def menu_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Open the main interface directly, same as /start (without deep-link args)."""
    await start_cmd(update, context)


async def help_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Show concise user help and a direct route back to the main interface."""
    text = (
        "<blockquote>"
        "<b>🆘 𝐏ʀᴇᴍɪᴜᴍ 𝐕ᴏᴛᴇ — 𝐇ᴇʟᴘ</b>\n\n"
        "Use the buttons below to open the main features.\n\n"
        "<b>Available commands</b>\n"
        "/start — Open the bot and main menu\n"
        "/menu — Return to the main menu\n"
        "/help — Show this help message\n\n"
        "Create and manage giveaways from <b>My Events</b>. Manage your account, plans, and connected channels from the main menu."
        "</blockquote>"
    )
    await update.effective_message.reply_text(
        text, parse_mode="HTML", reply_markup=home_menu()
    )


async def check_membership_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    user = update.effective_user

    if not await _is_member(context, user.id):
        await query.answer("❌ Still not a member.", show_alert=True)
        await safe_edit(
            query, _gate_text(failed=True), parse_mode="HTML",
            reply_markup=membership_gate_keyboard(await _membership_keyboard_links(context)),
        )
        return

    await query.answer("✅ Membership verified.")
    pending = context.user_data.pop("pending_deep_link", None)
    if pending:
        from handlers.participant import join_cmd
        context.args = [pending]
        await join_cmd(update, context, message=query.message)
        return

    await safe_edit(
        query,
        "<blockquote>✅ Membership verified.\n\n" + home_menu_text(user.first_name or user.username or "there") + "</blockquote>",
        parse_mode="HTML",
        reply_markup=home_menu(),
    )


async def home_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()
    user = update.effective_user
    await safe_edit(query, 
        home_menu_text(user.first_name or user.username or "there"),
        parse_mode="HTML",
        reply_markup=home_menu(),
    )


async def giveaways_menu_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()
    from utils.keyboards import giveaways_submenu
    await safe_edit(query, 
        heading("🎁", "GIVEAWAYS") + "\n\nWhat would you like to do?",
        parse_mode="HTML",
        reply_markup=giveaways_submenu(),
    )


async def profile_menu_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()
    premium = context.bot_data["premium_service"]
    acc = await premium.get_account(update.effective_user.id)
    active = await premium.is_active(update.effective_user.id)
    user = update.effective_user

    full_name = f"{user.first_name or ''} {user.last_name or ''}".strip()
    lines = [heading("👤", "Profile"), "", f"{sc('Name')}: {esc(full_name) or '—'}"]
    if user.username:
        lines.append(f"{sc('Username')}: @{esc(user.username)}")
    lines.append(f"🆔 {sc('User ID')}: <code>{user.id}</code>")
    lines.append("")
    lines.append(premium_status_text(
        active, acc.data.get("plan_id") if acc else None,
        acc.data.get("started_at") if acc else None,
        acc.data.get("expires_at") if acc else None,
    ))
    await safe_edit(query, "\n".join(lines), parse_mode="HTML", reply_markup=back_home())
