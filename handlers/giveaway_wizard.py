"""
handlers/giveaway_wizard.py

Creation asks no CONTENT questions (no title, description, prize, winner
count, minimum votes, or the old premium-only "Image Protection?" step —
those defaults are applied automatically, see _finish_creation). It DOES
always ask which CHANNEL, though: every Create tap shows a channel picker
(host_channel_picker_keyboard) and, for a Premium host with more than one
connected channel, an optional extra tap to set a separate join-gate
channel — see start_wizard's docstring below for the full flow. Pressing
Create never silently reuses whatever channel was active before; the host
always makes that choice for the giveaway they're creating right now.

No channel announcement is posted automatically on creation either — the
old "Join & Vote" channel post was a second, redundant way to enter a
giveaway. The single supported way in is the generated link itself, which
the host shares however they like (a Share button is provided).
"""
from __future__ import annotations
import logging
from telegram import Update
from telegram.ext import ContextTypes
from config import CONFIG
from services.giveaway_service import GiveawayService
from services.channel_service import ChannelError
from security.callbacks import decode
from utils.formatting import (
    heading, host_requires_channel_text, host_pick_channel_text,
    host_pick_join_channel_text, channel_error_text, esc,
)
from utils.helpers import clear_awaiting_states
from utils.keyboards import (
    share_giveaway_keyboard, add_channel_keyboard, channel_error_keyboard,
    host_channel_picker_keyboard, join_channel_picker_keyboard,
)

logger = logging.getLogger("giveaway_wizard")


def _resolve_channel_id(giveaway_service: GiveawayService):
    """Legacy single-channel fallback — only used when no channel_service
    is wired at all (context.bot_data has no 'channel_service' key). In
    the real running bot, channel_service is always present (see
    main.py), so this path only exists to keep this module usable in
    isolation (e.g. tests that construct a bare bot_data)."""
    target = CONFIG.voting_channel
    if target.lstrip("-").isdigit():
        return int(target)
    return target


async def _reply(update: Update, text: str, reply_markup) -> None:
    """Sends the given text as a reply, regardless of whether this call
    came from the /creategiveaway command or the Create button."""
    if update.callback_query:
        await update.callback_query.answer()
        await update.callback_query.message.reply_text(text, parse_mode="HTML", reply_markup=reply_markup)
    else:
        await update.message.reply_text(text, parse_mode="HTML", reply_markup=reply_markup)


async def _finish_creation(update: Update, context: ContextTypes.DEFAULT_TYPE, user, channel_id, required_channels) -> None:
    """Shared tail end of creation, reached only once a host channel (and,
    for Premium hosts with more than one channel, a join-gate channel)
    has been explicitly picked — never before."""
    giveaway_service: GiveawayService = context.bot_data["giveaway_service"]
    rec = await giveaway_service.create_giveaway(
        host_id=user.id,
        channel_id=channel_id,
        config={
            "title": f"Giveaway by {user.first_name or user.username or user.id}",
            "description": "",
            "prize": "",
            "min_votes": 0,
            "max_winners": 1,
            "required_channels": required_channels,
            # Manual-review notifications (entries the AI moderator is
            # unsure about) go straight to the host's own DM with the
            # bot by default — there's no separate "review team chat"
            # concept in this product, so the host IS the review chat.
            # Previously this was never set at all, so pending_review
            # entries silently notified no one.
            "review_chat_id": user.id,
        },
    )

    bot_username = context.bot.username
    join_url = f"https://t.me/{bot_username}?start={rec.id}"

    text = (
        f"{heading('🎉', 'GIVEAWAY CREATED')}\n\n"
        f"<b>You're live!</b> Share the link below and anyone who opens it can enter.\n\n"
        f"<blockquote>🆔 ID · <code>{esc(rec.id)}</code>\n"
        f"🔗 {join_url}</blockquote>\n\n"
        f"🗂 Manage entries anytime from <b>Giveaways → My Giveaways</b>.\n"
        f"<i>Save the ID — it's only shown here.</i>"
    )
    await _reply(update, text, share_giveaway_keyboard(join_url))


async def start_wizard(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Entry point for the Create button and /creategiveaway.

    Channel resolution (multi-channel CONNECT system, spec §5/§6):

    There is no default/fallback channel for real hosts, ever — every host,
    Premium or not, must connect a channel they themselves administer (and
    that the bot itself is an admin of) before a giveaway can be created
    there:
      - Host has zero connected channels -> ask them to connect one
        (the bot asks for the channel's details) before anything is
        created. Connecting requires BOTH: the requesting user is
        themselves an admin of that channel, AND the bot is an admin of
        it with posting/editing rights — checked live against Telegram,
        never assumed (see ChannelService). Either check failing means
        the channel is rejected and nothing is created.
      - Host has one or more connected channels -> ALWAYS shown a "pick a
        channel to host in" screen first (see host_channel_selected_
        callback below) — this is a deliberate tap every single time,
        even when there's only one channel or an active channel is
        already set, so a giveaway never lands somewhere the host didn't
        explicitly choose for THIS giveaway. Nothing is created yet at
        this point.

    Picking the host channel (host_channel_selected_callback) re-verifies
    ownership and live bot rights, then:
      - Non-Premium host -> creates immediately. required_channels is
        just that one hosting channel — free hosts can't set a separate
        join-gate channel.
      - Premium host with exactly one connected channel -> creates
        immediately too (there's nothing else to pick from).
      - Premium host with more than one connected channel -> asked one
        more tap: keep the join-gate the same as the hosting channel, or
        require a different connected channel to join THIS giveaway
        (join_channel_selected_callback / join_channel_same_callback).
        This is the Premium-only "custom join-gate channel" permission —
        it's scoped to the one giveaway being created, never a global
        setting, so a host's other giveaways are unaffected.

    If no channel_service is wired at all (bare bot_data, e.g. isolated
    unit tests), this falls back to the single legacy CONFIG.voting_channel
    — purely so this module stays testable standalone. This path is never
    reachable in the real running bot, where channel_service is always
    wired (see main.py).
    """
    giveaway_service: GiveawayService = context.bot_data["giveaway_service"]
    user = update.effective_user
    channel_service = context.bot_data.get("channel_service")

    if channel_service is None:
        # Bare-bot_data test environments only — see docstring above.
        # Never reachable in the real running bot.
        channel_id = _resolve_channel_id(giveaway_service)
        await _finish_creation(update, context, user, channel_id, [])
        return

    owned = await channel_service.list_for_owner(user.id)

    if not owned:
        clear_awaiting_states(context.user_data)
        context.user_data["awaiting_channel_input"] = True
        await _reply(update, host_requires_channel_text(), add_channel_keyboard())
        return

    active = await channel_service.get_active_channel(user.id)
    active_id = active.id if active else None
    await _reply(update, host_pick_channel_text(), host_channel_picker_keyboard(owned, active_id))


async def host_channel_selected_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Handles picking the hosting channel for THIS giveaway (gw_host_pick).
    Ownership and live bot rights are re-verified from the stored CHANNEL
    record itself, never trusted from the callback alone."""
    query = update.callback_query
    _, args = decode(query.data)
    if not args:
        await query.answer("Invalid selection.", show_alert=True)
        return
    channel_record_id = args[0]
    user = update.effective_user
    channel_service = context.bot_data["channel_service"]

    owned = await channel_service.get_owned(channel_record_id, user.id)
    if owned is None:
        await query.answer("❌ Access denied.", show_alert=True)
        return

    try:
        activated = await channel_service.set_active_channel(user.id, channel_record_id)
    except ChannelError as e:
        await _reply(update, channel_error_text(e.code, e.detail), channel_error_keyboard())
        return

    premium_service = context.bot_data.get("premium_service")
    is_premium = bool(premium_service) and await premium_service.is_active(user.id)

    all_owned = await channel_service.list_for_owner(user.id)
    others = [c for c in all_owned if c.id != channel_record_id]

    if is_premium and others:
        context.user_data["gw_pending_host_channel_id"] = channel_record_id
        await _reply(
            update,
            host_pick_join_channel_text(activated.data.get("title", "Untitled")),
            join_channel_picker_keyboard(others),
        )
        return

    await _finish_creation(update, context, user, activated.data["chat_id"], [activated.data["chat_id"]])


async def join_channel_same_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Premium join-gate step: keep the join-gate the same as the
    hosting channel just picked (gw_join_same)."""
    query = update.callback_query
    user = update.effective_user
    channel_record_id = context.user_data.pop("gw_pending_host_channel_id", None)
    channel_service = context.bot_data["channel_service"]

    owned = None if channel_record_id is None else await channel_service.get_owned(channel_record_id, user.id)
    if owned is None:
        await query.answer("Session expired — please tap Create again.", show_alert=True)
        return

    chat_id = owned.data["chat_id"]
    await _finish_creation(update, context, user, chat_id, [chat_id])


async def join_channel_selected_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Premium join-gate step: require a DIFFERENT connected channel to
    join THIS giveaway than the one it's hosted in (gw_join_pick). Both
    the hosting channel and the chosen join-gate channel are re-verified
    as owned by this host from their stored CHANNEL records — never
    trusted from user_data/callback_data alone."""
    query = update.callback_query
    _, args = decode(query.data)
    if not args:
        await query.answer("Invalid selection.", show_alert=True)
        return
    join_channel_record_id = args[0]
    user = update.effective_user
    channel_service = context.bot_data["channel_service"]

    host_channel_record_id = context.user_data.pop("gw_pending_host_channel_id", None)
    host_owned = None if host_channel_record_id is None else await channel_service.get_owned(host_channel_record_id, user.id)
    if host_owned is None:
        await query.answer("Session expired — please tap Create again.", show_alert=True)
        return

    join_owned = await channel_service.get_owned(join_channel_record_id, user.id)
    if join_owned is None:
        await query.answer("❌ Access denied.", show_alert=True)
        return

    await _finish_creation(update, context, user, host_owned.data["chat_id"], [join_owned.data["chat_id"]])
