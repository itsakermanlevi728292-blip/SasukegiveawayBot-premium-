"""
handlers/owner.py
/admin — owner-only global control panel (spec 8-9, 69-71, 83-86).
Verified strictly against CONFIG.owner_id (numeric Telegram user id),
never username/display-name/claims.
"""
from __future__ import annotations
import asyncio
import re
from telegram import Update, InlineKeyboardMarkup
from telegram.ext import ContextTypes
from telegram.error import Forbidden, BadRequest, RetryAfter, TelegramError
from config import CONFIG
from services.premium_service import PremiumService
from services.analytics import AnalyticsService
from services.audit_service import AuditService
from services.voter_lookup_service import VoterLookupService
from security.permissions import Permissions
from security.validation import validate_telegram_id
from security.callbacks import decode
from utils.telegram_helpers import safe_edit
from utils.formatting import (
    fmt_time, esc, user_voting_details_text, user_not_found_text,
    invalid_user_id_text, USER_LOOKUP_PAGE_SIZE,
)
from utils.keyboards import user_voting_details_keyboard, user_lookup_start_keyboard, admin_panel_keyboard
from utils.helpers import clear_awaiting_states

HELP = (
    "👑 <b>ADMIN CONSOLE</b>\n\n"
    "Use the buttons below to manage the bot. Legacy text subcommands have been disabled."
)


async def admin_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Open the button-based admin panel. Legacy /admin subcommands are disabled."""
    permissions: Permissions = context.bot_data["permissions"]
    if not permissions.is_bot_admin(update.effective_user.id):
        await update.message.reply_text("❌ Unknown command.")
        return

    # Ignore legacy subcommand arguments; always open exactly one panel.

    await update.message.reply_text(
        "<blockquote>👑 <b>ADMIN CONSOLE</b>\n\nChoose a section below. Tap a button and follow each step.</blockquote>",
        parse_mode="HTML",
        reply_markup=admin_panel_keyboard(),
    )


async def _overview(update, context):
    analytics: AnalyticsService = context.bot_data["analytics"]
    stats = await analytics.owner_overview()
    from utils.formatting import owner_overview_text
    await update.message.reply_text(owner_overview_text(stats), parse_mode="HTML")


async def _storage(update, context):
    storage = context.bot_data["storage"]
    h = storage.health()
    await update.message.reply_text(
        "🗄 <b>STORAGE</b>\n\n"
        f"Status: {h['status']}\n"
        f"Records: {h['records']}\n"
        f"Last successful write: {fmt_time(h['last_write_ok'])}\n"
        f"Consecutive failures: {h['consecutive_failures']}\n"
        f"Last error: {h['last_write_error'] or '—'}\n\n"
        f"<i>Note: Telegram message history cannot be auto-replayed by a bot "
        f"(no Bot API method for it). Recovery uses a local snapshot file — "
        f"see storage/telegram_storage.py for details.</i>",
        parse_mode="HTML",
    )


async def _ai(update, context):
    pool = context.bot_data["api_pool"]
    h = pool.health_report()
    lines = [
        "🤖 <b>AI SYSTEM</b>\n",
        f"Configured Keys: {h['configured_keys']}",
        f"Healthy: {h['healthy']}",
        f"Cooldown: {h['cooldown']}",
        f"Unhealthy: {h['unhealthy']}",
    ]
    # Flag keys in the wrong format (anything not shaped like a Groq
    # 'gsk_...' key) up front. These are guaranteed to 401 on every
    # chat-completions call regardless of health/cooldown state — this
    # line is what tells you *why* before you'd otherwise have to wait
    # for errors to accumulate.
    if h["wrong_format"]:
        lines.append(
            f"\n⚠️ <b>{h['wrong_format']}/{h['configured_keys']} key(s) are in the "
            f"wrong format</b> (expected Groq API keys starting with 'gsk_'). "
            f"These will never work — get a valid key at "
            f"https://console.groq.com/keys and replace it in Railway Variables."
        )
    # Show the actual error per key so a systemic problem (e.g. every
    # key rejected with the same auth error) is diagnosable from Telegram
    # itself, instead of just a healthy/unhealthy count that looks the same
    # whether one key is bad or all 40 are.
    failing = [k for k in h["keys"] if k["last_error"]]
    if failing:
        lines.append("\n<b>Recent errors:</b>")
        for k in failing[:10]:
            lines.append(f"• {k['label']}: {k['last_error'][:200]}")
        if len(failing) > 10:
            lines.append(f"…and {len(failing) - 10} more with errors.")
    await update.message.reply_text("\n".join(lines), parse_mode="HTML")


async def _filter(update, context, rest):
    name_filter = context.bot_data["name_filter"]
    if not rest or rest[0] == "view":
        await update.message.reply_text(f"📝 Blocked terms: {name_filter.stats()['blocked_terms']}")
    elif rest[0] == "add" and len(rest) > 1:
        term = " ".join(rest[1:])
        name_filter.add(term)
        await update.message.reply_text(f"✅ Added '{term}' to blocked names.")
    elif rest[0] == "remove" and len(rest) > 1:
        term = " ".join(rest[1:])
        ok = name_filter.remove(term)
        await update.message.reply_text("✅ Removed." if ok else "Not found.")
    elif rest[0] == "reload":
        n = name_filter.reload()
        await update.message.reply_text(f"🔄 Reloaded. {n} terms active.")
    else:
        await update.message.reply_text(HELP, parse_mode="HTML")


async def _moderation(update, context, rest):
    """/admin moderation — owner on/off toggle for channel post-scanning
    (text + photo) in a specific managed channel. Separate from, and
    never affects, the always-on free AI name-moderation applied to
    every giveaway entry name."""
    moderation = context.bot_data.get("channel_moderation")
    records = context.bot_data["records"]
    if moderation is None:
        await update.message.reply_text("❌ Channel moderation isn't configured on this bot.")
        return

    if not rest:
        lines = ["🛡 <b>CHANNEL MODERATION (post scanning)</b>\n"]
        if CONFIG.voting_channel:
            target = CONFIG.voting_channel
            chat_id_arg = int(target) if target.lstrip("-").isdigit() else target
            try:
                chat = await context.bot.get_chat(chat_id_arg)
                enabled = await moderation.is_moderation_enabled(chat.id)
                state = "✅ on" if enabled else "🚫 off"
                lines.append(f"• <code>bootstrap</code> ({esc(CONFIG.voting_channel)}) — {state}")
            except TelegramError:
                lines.append(f"• <code>bootstrap</code> ({esc(CONFIG.voting_channel)}) — could not resolve right now")
        channels = await records.list("CHANNEL", status="active")
        if not channels:
            lines.append("No connected channels yet.")
        for c in channels:
            enabled = await moderation.is_moderation_enabled(c.data["chat_id"])
            state = "✅ on" if enabled else "🚫 off"
            handle = c.data.get("username")
            ref = f"@{handle}" if handle else str(c.data["chat_id"])
            lines.append(f"• <code>{esc(ref)}</code> — {state}")
        lines.append(
            "\nToggle: <code>/admin moderation bootstrap on|off</code> or "
            "<code>/admin moderation &lt;chat_id|@handle&gt; on|off</code>"
        )
        await update.message.reply_text("\n".join(lines), parse_mode="HTML")
        return

    if len(rest) < 2 or rest[1].lower() not in ("on", "off"):
        await update.message.reply_text(HELP, parse_mode="HTML")
        return

    ref, choice = rest[0], rest[1].lower()
    enabled = choice == "on"

    if ref.lower() == "bootstrap":
        if not CONFIG.voting_channel:
            await update.message.reply_text("❌ No bootstrap channel is configured (CONFIG.voting_channel is empty).")
            return
        target = CONFIG.voting_channel
        chat_id_arg = int(target) if target.lstrip("-").isdigit() else target
        try:
            chat = await context.bot.get_chat(chat_id_arg)
        except TelegramError:
            await update.message.reply_text("❌ Could not resolve the bootstrap channel right now.")
            return
        ok = await moderation.set_moderation_enabled(chat.id, enabled, is_bootstrap=True)
    else:
        chat_id_arg: int | str = int(ref) if ref.lstrip("-").isdigit() else ref
        try:
            chat = await context.bot.get_chat(chat_id_arg)
        except TelegramError:
            await update.message.reply_text(f"❌ Could not resolve '{esc(ref)}'.", parse_mode="HTML")
            return
        # is_bootstrap=False here is deliberate — see the BUG FIX note on
        # set_moderation_enabled. Only the literal "bootstrap" keyword
        # above may touch the global bootstrap setting; any other ref
        # must be a real connected CHANNEL or this reports failure below
        # instead of silently changing bootstrap's setting.
        ok = await moderation.set_moderation_enabled(chat.id, enabled, is_bootstrap=False)

    if not ok:
        await update.message.reply_text(
            f"❌ '{esc(ref)}' isn't a connected/managed channel.", parse_mode="HTML"
        )
        return

    state = "enabled ✅" if enabled else "disabled 🚫"
    await update.message.reply_text(
        f"Channel post scanning {state} for {esc(ref)}.\n\n"
        f"ℹ️ This never affects the separate AI name check applied to every "
        f"giveaway entry — that stays on for everyone and can't be switched off.",
        parse_mode="HTML",
    )


async def _plan(update, context, rest):
    premium: PremiumService = context.bot_data["premium_service"]
    if not rest:
        await update.message.reply_text(HELP, parse_mode="HTML")
        return

    action = rest[0]

    if action == "create":
        raw = " ".join(rest[1:])
        parts = [p.strip() for p in raw.split("|")]
        if len(parts) < 4:
            await update.message.reply_text("Usage: /admin plan create <plan_id> | <name> | <days> | <price_inr>")
            return
        plan_id, name, days_raw, price_raw = parts[:4]
        if await premium.get_plan(plan_id) is not None:
            await update.message.reply_text(
                f"❌ A plan with id '{esc(plan_id)}' already exists. Remove it first "
                f"(<code>/admin plan remove {esc(plan_id)}</code>) or pick a different id.",
                parse_mode="HTML",
            )
            return
        try:
            days, price = int(days_raw), int(price_raw)
        except ValueError:
            await update.message.reply_text("❌ days and price_inr must be numbers.")
            return
        await premium.create_plan(update.effective_user.id, plan_id, name, days, price)
        await update.message.reply_text(f"✅ Plan '{name}' created: ₹{price} / {days} days.")

    elif action == "list":
        plans = await premium.list_all_plans()
        if not plans:
            await update.message.reply_text("No Premium plans configured yet. Add one with /admin plan create.")
            return
        lines = ["💎 <b>PREMIUM PLANS</b>\n"]
        for p in plans:
            status = "✅ active" if p.data.get("active") else "🚫 removed"
            lines.append(
                f"• <code>{esc(p.data.get('plan_id'))}</code> — {esc(p.data.get('name'))} "
                f"— ₹{p.data.get('price_inr')} / {p.data.get('duration_days')} days — {status}"
            )
        lines.append("\nRemove one: <code>/admin plan remove &lt;plan_id&gt;</code>")
        await update.message.reply_text("\n".join(lines), parse_mode="HTML")

    elif action == "remove":
        if len(rest) < 2:
            await update.message.reply_text("Usage: /admin plan remove <plan_id>")
            return
        plan_id = rest[1]
        plan = await premium.get_plan(plan_id)
        if plan is None:
            await update.message.reply_text(f"❌ No plan found with id '{esc(plan_id)}'.", parse_mode="HTML")
            return
        if not plan.data.get("active"):
            await update.message.reply_text(f"ℹ️ Plan '{esc(plan_id)}' is already removed.", parse_mode="HTML")
            return
        await premium.remove_plan(update.effective_user.id, plan_id)
        await update.message.reply_text(
            f"✅ Plan '{esc(plan_id)}' removed — it will no longer appear in /plans. "
            f"Anyone already on it keeps their remaining time.",
            parse_mode="HTML",
        )

    else:
        await update.message.reply_text(HELP, parse_mode="HTML")


async def _premium(update, context, rest):
    premium: PremiumService = context.bot_data["premium_service"]
    if len(rest) < 2:
        await update.message.reply_text(HELP, parse_mode="HTML")
        return
    action = rest[0]
    try:
        user_id = int(rest[1])
    except ValueError:
        await update.message.reply_text("❌ user_id must be numeric.")
        return

    if action == "grant":
        if len(rest) < 3:
            await update.message.reply_text("Usage: /admin premium grant <user_id> <days>")
            return
        try:
            days = int(rest[2])
        except ValueError:
            await update.message.reply_text("❌ days must be numeric.")
            return
        _, prev, new = await premium.activate_or_extend(user_id, update.effective_user.id, days, source="owner_grant")
        await update.message.reply_text(f"✅ Granted {days} days. New expiry: {fmt_time(new)}")
    elif action == "revoke":
        await premium.revoke(user_id, update.effective_user.id, reason="owner_revoke")
        await update.message.reply_text("✅ Premium revoked.")
    else:
        await update.message.reply_text(HELP, parse_mode="HTML")


async def _payadmin(update, context, rest):
    permissions: Permissions = context.bot_data["permissions"]
    if len(rest) < 2:
        await update.message.reply_text(HELP, parse_mode="HTML")
        return
    action, user_id_raw = rest[0], rest[1]
    try:
        user_id = int(user_id_raw)
    except ValueError:
        await update.message.reply_text("❌ user_id must be numeric.")
        return
    if action == "add":
        permissions.grant_payment_admin(user_id)
        await permissions.persist_payment_admin_grant(user_id)
        await update.message.reply_text(f"✅ {user_id} is now a Payment Admin.")
    elif action == "remove":
        permissions.revoke_payment_admin(user_id)
        await permissions.persist_payment_admin_revoke(user_id)
        await update.message.reply_text(f"✅ {user_id} removed as Payment Admin.")
    else:
        await update.message.reply_text(HELP, parse_mode="HTML")


async def _admins(update, context, rest):
    """/admin admins add|remove|list <user_id> — grants/revokes access to
    the /admin panel itself. This is a distinct, more powerful role than
    Payment Admin (_payadmin above): a granted Bot Admin can use every
    /admin sub-command (overview, storage, ai, filter, moderation, plan,
    premium, payadmin, banner, paymentqr, transactions, audit) exactly
    like the main admin — EXCEPT this one. Managing the admin list itself
    (add/remove) is restricted to the main admin ONLY, so a granted admin
    can never create more admins, remove other admins, or remove the main
    admin. `list` is viewable by any admin for transparency.

    The main admin (CONFIG.owner_id, from the code/env) can never be
    removed — and not merely by a check here that could be missed
    elsewhere: they are never actually stored in permissions.bot_admin_ids
    at all (Permissions.is_owner/is_bot_admin checks CONFIG.owner_id
    directly), so "removing" them isn't structurally possible. The
    refusal below exists purely to give a clear answer instead of a
    silent no-op if someone tries.
    """
    permissions: Permissions = context.bot_data["permissions"]
    actor_id = update.effective_user.id

    if not rest:
        await update.message.reply_text(HELP, parse_mode="HTML")
        return
    action = rest[0].lower()

    if action == "list":
        lines = [
            "👑 <b>ADMIN LIST</b>\n",
            f"👑 <code>{CONFIG.owner_id}</code> — Main Admin (permanent, from code/env)",
        ]
        for uid in sorted(permissions.bot_admin_ids):
            lines.append(f"🟣 <code>{uid}</code> — Senior Admin (full access)")
        for uid in sorted(permissions.junior_admin_ids):
            lines.append(f"🟢 <code>{uid}</code> — Junior Admin (limited access)")
        if not permissions.bot_admin_ids and not permissions.junior_admin_ids:
            lines.append("\n(No additional admins granted yet.)")
        await update.message.reply_text("\n".join(lines), parse_mode="HTML")
        return

    # All role changes are owner-only. Junior and Senior Admins cannot change roles.
    if not permissions.is_owner(actor_id):
        await update.message.reply_text("❌ Only the main admin can manage the admin list.")
        return

    if len(rest) < 2:
        await update.message.reply_text(HELP, parse_mode="HTML")
        return
    try:
        user_id = int(rest[1])
    except ValueError:
        await update.message.reply_text("❌ user_id must be numeric.")
        return

    audit: AuditService = context.bot_data["audit_service"]

    if action in {"add", "senior_add"}:
        if permissions.is_owner(user_id):
            await update.message.reply_text("ℹ️ That's already the main owner.")
            return
        permissions.grant_bot_admin(user_id)
        await permissions.persist_bot_admin_grant(user_id)
        await permissions.persist_junior_admin_revoke(user_id)
        await audit.log("senior_admin_granted", actor_id, details={"user_id": user_id})
        await update.message.reply_text(f"🟣 {user_id} is now a Senior Admin with full owner-level access.")
    elif action in {"remove", "senior_remove"}:
        if permissions.is_owner(user_id):
            await update.message.reply_text("❌ The main owner cannot be removed.")
            return
        permissions.revoke_bot_admin(user_id)
        await permissions.persist_bot_admin_revoke(user_id)
        await audit.log("senior_admin_revoked", actor_id, details={"user_id": user_id})
        await update.message.reply_text(f"✅ {user_id} removed from Senior Admins.")
    elif action == "junior_add":
        if permissions.is_owner(user_id):
            await update.message.reply_text("ℹ️ That's already the main owner.")
            return
        permissions.grant_junior_admin(user_id)
        await permissions.persist_junior_admin_grant(user_id)
        await permissions.persist_bot_admin_revoke(user_id)
        await audit.log("junior_admin_granted", actor_id, details={"user_id": user_id})
        await update.message.reply_text(f"🟢 {user_id} is now a Junior Admin with limited access.")
    elif action == "junior_remove":
        permissions.revoke_junior_admin(user_id)
        await permissions.persist_junior_admin_revoke(user_id)
        await audit.log("junior_admin_revoked", actor_id, details={"user_id": user_id})
        await update.message.reply_text(f"✅ {user_id} removed from Junior Admins.")
    else:
        await update.message.reply_text(
            "Use /admin admins list, /admin admins junior_add <user_id>, "
            "/admin admins junior_remove <user_id>, /admin admins senior_add <user_id>, "
            "or /admin admins senior_remove <user_id>."
        )


async def _audit(update, context):
    audit: AuditService = context.bot_data["audit_service"]
    logs = await audit.global_log(limit=15)
    if not logs:
        await update.message.reply_text("No audit events yet.")
        return
    lines = ["📜 <b>RECENT AUDIT EVENTS</b>\n"]
    for a in reversed(logs):
        lines.append(f"• {fmt_time(a.created_at)} — {a.data.get('action')} (actor {a.data.get('actor_id')})")
    await update.message.reply_text("\n".join(lines), parse_mode="HTML")


async def _transactions(update, context, rest):
    """Spec section 55: owner transaction dashboard — pending/approved/
    rejected counts, total verified INR, search by user/reference."""
    payment_service = context.bot_data["payment_service"]
    records = context.bot_data["records"]

    if rest and rest[0] == "user" and len(rest) > 1:
        try:
            user_id = int(rest[1])
        except ValueError:
            await update.message.reply_text("❌ user_id must be numeric.")
            return
        history = await payment_service.user_history(user_id)
        if not history:
            await update.message.reply_text(f"No transactions for user {user_id}.")
            return
        lines = [f"💰 <b>TRANSACTIONS — user {user_id}</b>\n"]
        for p in sorted(history, key=lambda r: r.created_at):
            lines.append(
                f"• {fmt_time(p.created_at)} — {p.data.get('plan_id')} — ₹{p.data.get('amount_inr')} — {p.status.upper()}"
            )
        await update.message.reply_text("\n".join(lines), parse_mode="HTML")
        return

    if rest and rest[0] == "ref" and len(rest) > 1:
        reference = " ".join(rest[1:])
        matches = await records.find("PREMIUM_PAYMENT", reference=reference)
        if not matches:
            await update.message.reply_text(f"No payment found with reference '{reference}'.")
            return
        lines = [f"🔎 <b>PAYMENTS matching '{reference}'</b>\n"]
        for p in matches:
            lines.append(
                f"• user {p.data.get('user_id')} — ₹{p.data.get('amount_inr')} — {p.status.upper()} — {fmt_time(p.created_at)}"
            )
        await update.message.reply_text("\n".join(lines), parse_mode="HTML")
        return

    all_payments = await records.list("PREMIUM_PAYMENT")
    pending = [p for p in all_payments if p.status == "pending"]
    approved = [p for p in all_payments if p.status == "approved"]
    rejected = [p for p in all_payments if p.status == "rejected"]
    total_verified_inr = sum(p.data.get("amount_inr", 0) for p in approved)

    plan_counts: dict[str, int] = {}
    for p in approved:
        plan_id = p.data.get("plan_id", "unknown")
        plan_counts[plan_id] = plan_counts.get(plan_id, 0) + 1
    popular = sorted(plan_counts.items(), key=lambda kv: kv[1], reverse=True)[:5]

    renewals = await records.list("PREMIUM_TRANSACTION")
    renewal_count = sum(1 for t in renewals if t.data.get("previous_expiry"))

    lines = [
        "💰 <b>TRANSACTIONS</b>\n",
        f"Pending: {len(pending)}",
        f"Approved: {len(approved)}",
        f"Rejected: {len(rejected)}",
        f"Total verified: ₹{total_verified_inr}",
        f"Renewals: {renewal_count}",
        "",
        "Popular plans:",
    ]
    for plan_id, count in popular:
        lines.append(f"  • {plan_id}: {count}")
    lines.append("")
    lines.append("Search: <code>/admin transactions user &lt;id&gt;</code> or <code>/admin transactions ref &lt;reference&gt;</code>")
    await update.message.reply_text("\n".join(lines), parse_mode="HTML")


async def _get_or_build_lookup_service(context) -> VoterLookupService:
    """The lookup service isn't wired into bot_data at startup by every
    caller of this module's tests, so build it on demand from the
    already-shared RecordManager rather than requiring every test/caller
    to know about it — no duplicate storage, just a thin stateless
    wrapper over the same records."""
    service = context.bot_data.get("voter_lookup_service")
    if service is not None:
        return service
    return VoterLookupService(context.bot_data["records"])


async def _render_voter_lookup(user_id: int, page: int, context) -> tuple[str, InlineKeyboardMarkup | None]:
    """Shared by the command, the awaiting-text flow, and the Prev/Next
    callback — one place decides not-found vs. paginated profile text."""
    lookup = await _get_or_build_lookup_service(context)
    profile = await lookup.lookup(user_id)
    if profile is None:
        return user_not_found_text(user_id), None

    total_pages = max(1, (len(profile["history"]) + USER_LOOKUP_PAGE_SIZE - 1) // USER_LOOKUP_PAGE_SIZE)
    page = max(1, min(page, total_pages))
    return user_voting_details_text(profile, page, total_pages), user_voting_details_keyboard(user_id, page, total_pages)


async def _voters(update, context, rest):
    """/admin voters <user_id> — owner-only, global (every giveaway)
    "search by Telegram User ID" lookup: groups every vote this person
    has ever cast into one profile + paginated history, instead of the
    old flat per-giveaway voter list.

    With no user_id given, arms the same awaiting-input flow the 🔎 New
    Search button uses, so an admin can just type the ID next."""
    if not rest:
        clear_awaiting_states(context.user_data)
        context.user_data["awaiting_user_vote_lookup"] = True
        await update.message.reply_text(
            "✏️ Send the <b>Telegram User ID</b> to look up their voting history "
            "across every giveaway, or use <code>/admin voters &lt;user_id&gt;</code>.",
            parse_mode="HTML",
        )
        return

    ok, user_id, _err = validate_telegram_id(rest[0])
    if not ok:
        await update.message.reply_text(invalid_user_id_text(), parse_mode="HTML")
        return

    text, keyboard = await _render_voter_lookup(user_id, page=1, context=context)
    await update.message.reply_text(text, parse_mode="HTML", reply_markup=keyboard)


async def handle_user_vote_lookup_text(update: Update, context: ContextTypes.DEFAULT_TYPE) -> bool:
    """Returns True if this text message was consumed as a Telegram user
    ID for the owner-only 🔎 𝐅ɪɴᴅ 𝐕ᴏᴛᴇʀ by User ID flow."""
    if not context.user_data.get("awaiting_user_vote_lookup"):
        return False

    permissions: Permissions = context.bot_data["permissions"]
    if not permissions.is_bot_admin(update.effective_user.id):
        context.user_data.pop("awaiting_user_vote_lookup", None)
        return False

    ok, user_id, _err = validate_telegram_id(update.message.text)
    if not ok:
        await update.message.reply_text(f"{invalid_user_id_text()} Try again.", parse_mode="HTML")
        return True

    context.user_data.pop("awaiting_user_vote_lookup", None)
    text, keyboard = await _render_voter_lookup(user_id, page=1, context=context)
    await update.message.reply_text(text, parse_mode="HTML", reply_markup=keyboard)
    return True


async def voter_lookup_start_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """🔍 𝐒ᴇᴀʀᴄʜ 𝐀ɢᴀɪɴ button on the paginated lookup screen — re-arms the
    awaiting-input flow in place rather than making the admin retype the
    command."""
    query = update.callback_query
    permissions: Permissions = context.bot_data["permissions"]
    if not permissions.is_bot_admin(update.effective_user.id):
        await query.answer("❌ Not authorized.", show_alert=True)
        return
    clear_awaiting_states(context.user_data)
    context.user_data["awaiting_user_vote_lookup"] = True
    await safe_edit(
        query,
        "✏️ Send the <b>Telegram User ID</b> to look up their voting history across every giveaway.",
        parse_mode="HTML",
        reply_markup=user_lookup_start_keyboard(),
    )
    await query.answer()


async def voter_lookup_page_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """◀️ Prev / Next ▶️ on the paginated lookup screen — edits the
    existing message in place, same pattern as the host dashboard's
    voting-details pager."""
    query = update.callback_query
    permissions: Permissions = context.bot_data["permissions"]
    if not permissions.is_bot_admin(update.effective_user.id):
        await query.answer("❌ Not authorized.", show_alert=True)
        return

    _, args = decode(query.data)
    try:
        user_id = int(args[0])
        page = int(args[1]) if len(args) > 1 else 1
    except (IndexError, ValueError):
        await query.answer("Unknown request.", show_alert=True)
        return

    text, keyboard = await _render_voter_lookup(user_id, page=page, context=context)
    await safe_edit(query, text, parse_mode="HTML", reply_markup=keyboard)
    await query.answer()


async def _banner_start(update, context):
    clear_awaiting_states(context.user_data)
    context.user_data["awaiting_banner_photo"] = True
    await update.message.reply_text(
        "📸 Send the banner photo now — it becomes the image shown on /start for everyone."
    )


async def handle_banner_photo(update: Update, context: ContextTypes.DEFAULT_TYPE) -> bool:
    """Returns True if this photo was consumed as a new welcome image."""
    if not context.user_data.get("awaiting_banner_photo"):
        return False
    permissions: Permissions = context.bot_data["permissions"]
    if not permissions.is_bot_admin(update.effective_user.id):
        # Defense in depth: only an admin could have set this flag via
        # /admin banner in the first place, but never trust state alone.
        context.user_data.pop("awaiting_banner_photo", None)
        return False

    file_id = update.message.photo[-1].file_id
    records = context.bot_data["records"]
    existing = await records.find_one("CONFIG", key="welcome_banner")
    if existing:
        await records.update(existing.id, data={"file_id": file_id})
    else:
        await records.save("CONFIG", {"key": "welcome_banner", "file_id": file_id})

    context.user_data.pop("awaiting_banner_photo", None)
    await update.message.reply_text("✅ Welcome banner updated. Try /start to see it.")
    return True


async def _paymentqr_start(update, context):
    clear_awaiting_states(context.user_data)
    context.user_data["awaiting_payment_qr_photo"] = True
    await update.message.reply_text(
        "📸 Send the payment QR code photo now — it will be shown to everyone "
        "buying Premium, alongside your payment instructions."
    )


async def handle_payment_qr_photo(update: Update, context: ContextTypes.DEFAULT_TYPE) -> bool:
    """Returns True if this photo was consumed as a new payment QR code."""
    if not context.user_data.get("awaiting_payment_qr_photo"):
        return False
    permissions: Permissions = context.bot_data["permissions"]
    if not permissions.is_bot_admin(update.effective_user.id):
        # Defense in depth: only an admin could have set this flag via
        # /admin paymentqr in the first place, but never trust state alone.
        context.user_data.pop("awaiting_payment_qr_photo", None)
        return False

    file_id = update.message.photo[-1].file_id
    records = context.bot_data["records"]
    existing = await records.find_one("CONFIG", key="payment_qr")
    if existing:
        await records.update(existing.id, data={"file_id": file_id})
    else:
        await records.save("CONFIG", {"key": "payment_qr", "file_id": file_id})

    context.user_data.pop("awaiting_payment_qr_photo", None)
    await update.message.reply_text("✅ Payment QR updated. It will now show at checkout.")
    return True


# ----------------------------------------------------------------------
# Broadcast — reply to any message with /broadcast (or /boadcast) to
# DM-copy it to every user who has ever /start'd the bot (see
# handlers/start.py:_track_bot_user for how that list is built).
# ----------------------------------------------------------------------
_BROADCAST_SEND_DELAY = 0.05  # ~20 msg/s — comfortably under Telegram's
                               # bot-wide ~30 msg/s cap, leaving headroom
                               # for whatever else the bot is doing.


async def broadcast_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if update.effective_user.id != CONFIG.owner_id:
        # Do not reveal that /broadcast exists differently for non-owners.
        await update.message.reply_text("❌ Unknown command.")
        return

    target = update.message.reply_to_message
    if target is None:
        await update.message.reply_text(
            "📢 Send (or forward) whatever you want to broadcast as a normal "
            "message first, then reply to THAT message with /broadcast.\n\n"
            "It gets copied — text, photo, video, whatever it is — into a "
            "private DM to everyone who has ever started this bot. Never "
            "posted to any group or channel."
        )
        return

    records = context.bot_data["records"]
    audit: AuditService = context.bot_data["audit_service"]

    users = await records.list("BOT_USER")
    user_ids = sorted({u.data["user_id"] for u in users if u.data.get("user_id")})
    if not user_ids:
        await update.message.reply_text("No recorded users to broadcast to yet — nobody has started the bot.")
        return

    status = await update.message.reply_text(f"📢 Broadcasting to {len(user_ids)} user(s)... 0 sent so far.")

    sent = 0
    blocked = 0
    other_failed = 0
    for i, uid in enumerate(user_ids, start=1):
        for attempt in range(2):  # one retry, only for a rate-limit backoff
            try:
                await context.bot.copy_message(
                    chat_id=uid,
                    from_chat_id=target.chat_id,
                    message_id=target.message_id,
                )
                sent += 1
                break
            except RetryAfter as e:
                await asyncio.sleep(e.retry_after + 0.5)
                continue
            except Forbidden:
                # User blocked the bot, deleted their account, or never
                # actually opened a private chat with it (e.g. only ever
                # hit /start inside a group) — Telegram refuses to let a
                # bot DM-initiate to that user. Expected and common at
                # scale; just skip them, never raise.
                blocked += 1
                break
            except BadRequest:
                other_failed += 1
                break
            except TelegramError:
                other_failed += 1
                break

        if i % 25 == 0 or i == len(user_ids):
            try:
                await status.edit_text(
                    f"📢 Broadcasting to {len(user_ids)} user(s)... {sent} sent so far ({i}/{len(user_ids)})."
                )
            except TelegramError:
                pass  # "message not modified" or similar — never fatal to the broadcast itself

        await asyncio.sleep(_BROADCAST_SEND_DELAY)

    await status.edit_text(
        "📢 <b>BROADCAST COMPLETE</b>\n\n"
        f"✅ Delivered: {sent}\n"
        f"🚫 Blocked/unreachable: {blocked}\n"
        f"❌ Other failures: {other_failed}\n"
        f"👥 Total recorded users: {len(user_ids)}",
        parse_mode="HTML",
    )
    await audit.log(
        "broadcast_sent", update.effective_user.id,
        details={"sent": sent, "blocked": blocked, "other_failed": other_failed, "total": len(user_ids)},
    )


async def admin_panel_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Button-driven admin control center with persistent plan, force-join and role management."""
    query = update.callback_query
    permissions: Permissions = context.bot_data["permissions"]
    if not permissions.is_bot_admin(query.from_user.id):
        await query.answer("Not authorized", show_alert=True)
        return
    _, args = decode(query.data)
    action = args[0] if args else ""
    actor_id = query.from_user.id
    records = context.bot_data["records"]
    from telegram import InlineKeyboardButton
    from security.callbacks import encode
    from utils.keyboards import admin_submenu_keyboard, _btn

    # Junior admins are read-only: no configuration, role or payment changes.
    is_junior = permissions.is_junior_admin(actor_id)
    write_actions = {"plan_add", "plan_edit", "plan_remove", "forcejoin_add", "forcejoin_remove", "admin_add_start", "admin_add_junior", "admin_add_senior", "admin_add_role_junior", "admin_add_role_senior", "admin_remove_junior", "admin_remove_senior"}
    if is_junior and (action in write_actions or action in {"plans", "forcejoin", "admins"}):
        await query.answer("Junior Admin access is limited", show_alert=True)
        return

    if action in {"", "home"}:
        await query.answer()
        await safe_edit(query, "👑 <b>ADMIN CONSOLE</b>\n\nChoose a section below. Manage plans, force-join requirements and admin roles without commands.", parse_mode="HTML", reply_markup=admin_panel_keyboard())
        return

    if action in {"plans", "plan_add", "plan_edit_start", "plan_remove_start", "forcejoin", "forcejoin_add", "admins", "admin_add_start", "admin_add_junior", "admin_add_senior", "admin_add_role_junior", "admin_add_role_senior", "admin_remove_start", "premium"}:
        if action not in {"admin_add_role_junior", "admin_add_role_senior"}:
            await query.answer()
        if action == "premium":
            clear_awaiting_states(context.user_data)
            context.user_data["awaiting_admin_panel_input"] = {"kind": "premium_access"}
            await safe_edit(query, "👑 <b>PREMIUM ACCESS</b>\n\nSend one action:\n<code>grant USER_ID DAYS</code>\nor\n<code>revoke USER_ID</code>\n\nExample: <code>grant 123456789 30</code>\nSend /cancel to cancel.", parse_mode="HTML", reply_markup=admin_submenu_keyboard([]))
            return
        if action == "plans":
            plans = await context.bot_data["premium_service"].list_all_plans()
            rows = [[_btn("🆕 𝐀ᴅᴅ 𝐏ʟᴀɴ", encode("admin_panel", "plan_add"), "success")]]
            for plan in plans[:30]:
                label = f"{'🟢' if plan.data.get('active') else '⚪'} {plan.data.get('name','Plan')} · ₹{plan.data.get('price_inr',0)}"
                rows.append([_btn(label[:60], encode("admin_panel", "plan_edit_start", plan.id), "primary"), _btn("🚫 𝐑ᴇᴍᴏᴠᴇ 𝐏ʟᴀɴ" if plan.data.get("active") else "🔄 𝐔ɴᴅᴏ 𝐀ᴄᴛɪᴏɴ", encode("admin_panel", "plan_remove_start", plan.id), "danger" if plan.data.get("active") else "success")])
            await safe_edit(query, "💎 <b>PREMIUM PLAN MANAGER</b>\n\nSelect a plan to edit, remove/restore it, or add a new plan. Changes persist across restarts.", parse_mode="HTML", reply_markup=admin_submenu_keyboard(rows))
            return
        if action == "plan_add":
            clear_awaiting_states(context.user_data)
            context.user_data["awaiting_admin_panel_input"] = {"kind": "plan_add", "step": 0, "values": {}}
            await safe_edit(query, "<blockquote>💎 <b>𝐀ᴅᴅ 𝐏ʟᴀɴ · 𝐒ᴛᴇᴘ 𝟏/𝟑</b>\n\n📝 𝐒ᴇɴᴅ ᴛʜᴇ ᴘʟᴀɴ ɴᴀᴍᴇ.\n𝐄xᴀᴍᴘʟᴇ: <code>Weekly Premium</code>\n\n⬅️ 𝐒ᴇɴᴅ <code>/cancel</code> ᴛᴏ ᴄᴀɴᴄᴇʟ.</blockquote>", parse_mode="HTML", reply_markup=admin_submenu_keyboard([]))
            return
        if action == "plan_edit_start":
            if len(args) < 2:
                await safe_edit(query, "Plan not selected.", reply_markup=admin_panel_keyboard()); return
            plan = await records.get(args[1])
            if not plan or plan.type != "PREMIUM_PLAN":
                await safe_edit(query, "❌ Plan not found.", reply_markup=admin_panel_keyboard()); return
            clear_awaiting_states(context.user_data)
            context.user_data["awaiting_admin_panel_input"] = {"kind": "plan_edit", "record_id": plan.id}
            await safe_edit(query, f"✏️ <b>EDIT PLAN</b>\nCurrent: {esc(plan.data.get('name',''))} · ₹{plan.data.get('price_inr')} · {plan.data.get('duration_days')} days\n\nSend updated values:\n<code>Plan Name | duration_days | price_inr | description</code>\nExample: <code>Monthly Plus | 30 | 149 | Premium access</code>\nSend /cancel to cancel.", parse_mode="HTML", reply_markup=admin_submenu_keyboard([]))
            return
        if action == "plan_remove_start":
            if len(args) < 2:
                await safe_edit(query, "Plan not selected.", reply_markup=admin_panel_keyboard()); return
            plan = await records.get(args[1])
            if not plan or plan.type != "PREMIUM_PLAN":
                await safe_edit(query, "❌ Plan not found.", reply_markup=admin_panel_keyboard()); return
            premium = context.bot_data["premium_service"]
            await premium.set_plan_active(actor_id, plan.id, not bool(plan.data.get("active")))
            await safe_edit(query, ("🚫 Plan removed from checkout." if plan.data.get("active") else "✅ Plan restored to checkout.") + "\n\n" + esc(plan.data.get("name", "Plan")), parse_mode="HTML", reply_markup=admin_submenu_keyboard([[_btn("⭐ 𝐏ʀᴇᴍɪᴜᴍ 𝐏ʟᴀɴs", encode("admin_panel", "plans"), "success")]]))
            return
        if action == "forcejoin":
            channels = await records.find("CONFIG", key="force_join_channel")
            rows = [[_btn("➕ 𝐀ᴅᴅ 𝐂ʜᴀɴɴᴇʟ", encode("admin_panel", "forcejoin_add"), "success")]]
            for ch in channels:
                label = f"🔒 {ch.data.get('title','Required chat')} · {ch.data.get('chat_id')}"
                rows.append([_btn(label[:60], encode("admin_panel", "forcejoin_remove", ch.id), "danger")])
            text = "🔒 <b>FORCE-JOIN MANAGER</b>\n\nUsers must join every active chat listed here plus your default required channel. Bot must be a member/admin and the join link must be accessible.\n\n" + ("No extra force-join chats configured." if not channels else f"Configured extra chats: {len(channels)}")
            await safe_edit(query, text, parse_mode="HTML", reply_markup=admin_submenu_keyboard(rows))
            return
        if action == "forcejoin_add":
            clear_awaiting_states(context.user_data)
            context.user_data["awaiting_admin_panel_input"] = {"kind": "forcejoin_add"}
            await safe_edit(query, "➕ <b>ADD FORCE-JOIN CHAT</b>\n\nSend:\n<code>@publicchannel</code>\nor for private groups/channels:\n<code>-1001234567890 | https://t.me/+inviteLink</code>\n\nBot must already be in the chat. Send /cancel to cancel.", parse_mode="HTML", reply_markup=admin_submenu_keyboard([]))
            return
        if action == "admins":
            rows = []
            if permissions.is_owner(actor_id) or permissions.is_senior_admin(actor_id):
                rows.append([_btn("🆕 𝐀ᴅᴅ 𝐀ᴅᴍɪɴ", encode("admin_panel", "admin_add_start"), "success")])
            # Senior admins may manage junior roles; only the owner can grant/revoke senior roles.
            if permissions.is_owner(actor_id) or permissions.is_senior_admin(actor_id):
                rows += [[_btn(f"🟢 𝐉ᴜɴɪᴏʀ · {uid} · 𝐑ᴇᴍᴏᴠᴇ", encode("admin_panel", "admin_remove_junior", uid), "danger")] for uid in sorted(permissions.junior_admin_ids)]
            if permissions.is_owner(actor_id):
                rows += [[_btn(f"🟣 𝐒ᴇɴɪᴏʀ · {uid} · 𝐑ᴇᴍᴏᴠᴇ", encode("admin_panel", "admin_remove_senior", uid), "danger")] for uid in sorted(permissions.bot_admin_ids)]
            lines = ["<blockquote>👤 <b>𝐀ᴅᴍɪɴ 𝐌ᴀɴᴀɢᴇʀ</b>", "", f"👑 𝐎ᴡɴᴇʀ: <code>{CONFIG.owner_id}</code> (𝐏ᴇʀᴍᴀɴᴇɴᴛ)", f"🟢 𝐉ᴜɴɪᴏʀ 𝐀ᴅᴍɪɴs: {len(permissions.junior_admin_ids)}", f"🟣 𝐒ᴇɴɪᴏʀ 𝐀ᴅᴍɪɴs: {len(permissions.bot_admin_ids)}", "</blockquote>"]
            if not permissions.is_owner(actor_id):
                lines.append("\n<blockquote>Senior Admins can manage Junior Admins. Only the Owner can manage Senior Admins.</blockquote>")
            await safe_edit(query, "\n".join(lines), parse_mode="HTML", reply_markup=admin_submenu_keyboard(rows))
            return
        if action in {"admin_add_start", "admin_add_junior", "admin_add_senior"}:
            # New flow: identify the target first, then explicitly choose the role.
            if action == "admin_add_senior" and not permissions.is_owner(actor_id):
                await query.answer("Only owner can grant Senior Admin access", show_alert=True); return
            if action in {"admin_add_start", "admin_add_junior"} and not permissions.is_senior_admin(actor_id):
                await query.answer("Senior Admin access required", show_alert=True); return
            clear_awaiting_states(context.user_data)
            context.user_data.pop("pending_admin_target", None)
            context.user_data["awaiting_admin_panel_input"] = {"kind": "admin_add", "role": None}
            await safe_edit(query, "<blockquote>🆕 <b>𝐀ᴅᴅ 𝐀ᴅᴍɪɴ · 𝐒ᴛᴇᴘ 𝟏/𝟐</b>\n\n🫵 𝐒ᴇɴᴅ ᴛʜᴇ ᴜsᴇʀ's ɴᴜᴍᴇʀɪᴄ 𝐓ᴇʟᴇɢʀᴀᴍ 𝐈𝐃 ᴏʀ <code>@username</code>.\n\n👤 𝐅ᴏʀ ᴜsᴇʀɴᴀᴍᴇ ʟᴏᴏᴋᴜᴘ, ᴛʜᴇ ᴜsᴇʀ ᴍᴜsᴛ ʜᴀᴠᴇ sᴛᴀʀᴛᴇᴅ ᴛʜɪs ʙᴏᴛ ᴀᴛ ʟᴇᴀsᴛ ᴏɴᴄᴇ.\n\n⬅️ 𝐒ᴇɴᴅ <code>/cancel</code> ᴛᴏ ᴄᴀɴᴄᴇʟ.</blockquote>", parse_mode="HTML", reply_markup=admin_submenu_keyboard([]))
            return
        if action in {"admin_add_role_junior", "admin_add_role_senior"}:
            pending = context.user_data.get("pending_admin_target")
            if not pending:
                await query.answer("Start Add Admin again; target expired.", show_alert=True)
                return
            role = "junior" if action.endswith("junior") else "senior"
            if role == "senior" and not permissions.is_owner(actor_id):
                await query.answer("Only owner can grant Senior Admin access", show_alert=True); return
            if role == "junior" and not permissions.is_senior_admin(actor_id):
                await query.answer("Senior Admin access required", show_alert=True); return
            uid = int(pending["user_id"])
            if uid == actor_id or permissions.is_owner(uid):
                await query.answer("Invalid target user", show_alert=True); return
            audit = context.bot_data["audit_service"]
            if role == "junior":
                permissions.grant_junior_admin(uid)
                await permissions.persist_junior_admin_grant(uid)
                await permissions.persist_bot_admin_revoke(uid)
                event, label = "junior_admin_granted", "Junior Admin"
            else:
                permissions.grant_bot_admin(uid)
                await permissions.persist_bot_admin_grant(uid)
                await permissions.persist_junior_admin_revoke(uid)
                event, label = "senior_admin_granted", "Senior Admin"
            await audit.log(event, actor_id, details={"user_id": uid})
            context.user_data.pop("pending_admin_target", None)
            await query.answer("Admin added successfully")
            await safe_edit(query, f"<blockquote>✅ <b>𝐀ᴅᴍɪɴ 𝐀ᴅᴅᴇᴅ 𝐒ᴜᴄᴄᴇssғᴜʟʟʏ</b>\n\n🆔 𝐔sᴇʀ 𝐈𝐃: <code>{uid}</code>\n🛡 𝐑ᴏʟᴇ: <b>{label.upper()}</b></blockquote>", parse_mode="HTML", reply_markup=admin_submenu_keyboard([[_btn("👤 𝐌ᴀɴᴀɢᴇ 𝐀ᴅᴍɪɴs", encode("admin_panel", "admins"), "success")]]))
            return
        if action == "admin_remove_start":
            await safe_edit(query, "Choose an admin to remove.", reply_markup=admin_panel_keyboard()); return

    if action == "forcejoin_remove":
        await query.answer()
        if len(args) < 2: return
        rec = await records.get(args[1])
        if rec and rec.type == "CONFIG" and rec.data.get("key") == "force_join_channel":
            await records.update(rec.id, status="inactive", data={"active": False})
            await context.bot_data["audit_service"].log("force_join_removed", actor_id, details={"chat_id": rec.data.get("chat_id")})
            await safe_edit(query, "✅ Force-join chat removed.", reply_markup=admin_submenu_keyboard([[_btn("🔒 𝐉ᴏɪɴ 𝐒ᴇᴛᴛɪɴɢs", encode("admin_panel", "forcejoin"), "success")]]))
        else:
            await safe_edit(query, "❌ Force-join chat not found.", reply_markup=admin_panel_keyboard())
        return

    if action in {"admin_remove_junior", "admin_remove_senior"}:
        if action == "admin_remove_senior" and not permissions.is_owner(actor_id):
            await query.answer("Only owner can remove Senior Admins", show_alert=True); return
        if action == "admin_remove_junior" and not permissions.is_senior_admin(actor_id):
            await query.answer("Senior Admin access required", show_alert=True); return
        await query.answer()
        try: uid = int(args[1])
        except (IndexError, ValueError):
            await safe_edit(query, "Invalid admin ID.", reply_markup=admin_panel_keyboard()); return
        audit = context.bot_data["audit_service"]
        if action == "admin_remove_junior":
            permissions.revoke_junior_admin(uid); await permissions.persist_junior_admin_revoke(uid)
            await audit.log("junior_admin_revoked", actor_id, details={"user_id": uid})
        else:
            if permissions.is_owner(uid):
                await safe_edit(query, "❌ Owner cannot be removed.", reply_markup=admin_panel_keyboard()); return
            permissions.revoke_bot_admin(uid); await permissions.persist_bot_admin_revoke(uid)
            await audit.log("senior_admin_revoked", actor_id, details={"user_id": uid})
        await safe_edit(query, f"✅ Admin <code>{uid}</code> removed.", parse_mode="HTML", reply_markup=admin_submenu_keyboard([[_btn("👤 𝐌ᴀɴᴀɢᴇ 𝐀ᴅᴍɪɴs", encode("admin_panel", "admins"), "success")]]))
        return

    # Operational dashboard buttons call their actual implementation directly.
    # Do NOT route these through admin_cmd: that command intentionally opens the
    # panel only, and routing through it made every old callback show a warning.
    action_handlers = {
        "overview": (_overview, []),
        "storage": (_storage, []),
        "ai": (_ai, []),
        "filter": (_filter, ["view"]),
        "moderation": (_moderation, []),
        "transactions": (_transactions, []),
        "voters": (_voters, []),
        "audit": (_audit, []),
        "banner": (_banner_start, []),
        "broadcast": (broadcast_cmd, []),
    }
    handler_spec = action_handlers.get(action)
    if handler_spec is None:
        await query.answer("Unknown panel action", show_alert=True)
        return
    handler, command_args = handler_spec
    await query.answer()
    from types import SimpleNamespace
    fake_update = SimpleNamespace(message=query.message, effective_user=query.from_user)
    fake_context = SimpleNamespace(args=command_args, bot_data=context.bot_data, user_data=context.user_data, bot=context.bot)
    if handler in (_filter, _moderation, _transactions, _voters, _audit):
        await handler(fake_update, fake_context, command_args)
    else:
        await handler(fake_update, fake_context)


async def admin_panel_text_handler(update: Update, context: ContextTypes.DEFAULT_TYPE) -> bool:
    """Consumes text input requested by the button-driven admin panel."""
    state = context.user_data.get("awaiting_admin_panel_input")
    if not state or not update.effective_user or not update.message:
        return False
    permissions: Permissions = context.bot_data["permissions"]
    actor_id = update.effective_user.id
    if not permissions.is_bot_admin(actor_id):
        context.user_data.pop("awaiting_admin_panel_input", None)
        return True
    raw = (update.message.text or "").strip()
    if raw.lower() in {"/cancel", "cancel", "❌ cancel"}:
        context.user_data.pop("awaiting_admin_panel_input", None)
        context.user_data.pop("pending_admin_target", None)
        await update.message.reply_text("<blockquote>Cancelled. Open the Owner / Admin Console button to continue.</blockquote>", parse_mode="HTML", reply_markup=admin_panel_keyboard())
        return True
    kind = state.get("kind")
    records = context.bot_data["records"]
    # This handler runs in a separate update path from admin_panel_callback;
    # import the shared button factory here too (function-local imports do not leak).
    from utils.keyboards import _btn, admin_submenu_keyboard
    from security.callbacks import encode
    try:
        if kind == "plan_add":
            step = int(state.get("step", 0))
            values = dict(state.get("values", {}))
            if step == 0:
                name = raw.strip()
                if not name or len(name) > 80:
                    raise ValueError("Plan name must be between 1 and 80 characters.")
                values["name"] = name
                state.update({"step": 1, "values": values})
                await update.message.reply_text("<blockquote>🗓 <b>𝐀ᴅᴅ 𝐏ʟᴀɴ · 𝐒ᴛᴇᴘ 𝟐/𝟑</b>\n\n⏳ 𝐒ᴇɴᴅ ᴛʜᴇ ᴘʟᴀɴ ᴅᴜʀᴀᴛɪᴏɴ ɪɴ ᴅᴀʏs.\n𝐄xᴀᴍᴘʟᴇ: <code>30</code></blockquote>", parse_mode="HTML")
                return True
            if step == 1:
                try:
                    days = int(raw)
                except ValueError:
                    raise ValueError("Send the duration as a whole number of days, e.g. 30.")
                if days < 1 or days > 36500:
                    raise ValueError("Duration must be between 1 and 36500 days.")
                values["days"] = days
                state.update({"step": 2, "values": values})
                await update.message.reply_text("<blockquote>💳 <b>𝐀ᴅᴅ 𝐏ʟᴀɴ · 𝐒ᴛᴇᴘ 𝟑/𝟑</b>\n\n💰 𝐒ᴇɴᴅ ᴛʜᴇ ᴘʟᴀɴ ᴘʀɪᴄᴇ ɪɴ 𝐈𝐍𝐑.\n𝐄xᴀᴍᴘʟᴇ: <code>149</code></blockquote>", parse_mode="HTML")
                return True
            if step == 2:
                try:
                    price = int(raw)
                except ValueError:
                    raise ValueError("Send the price as a whole number in INR, e.g. 149.")
                if price < 0 or price > 100000000:
                    raise ValueError("Price must be between ₹0 and ₹100,000,000.")
                name = values["name"]
                days = int(values["days"])
                base = re.sub(r"[^a-z0-9]+", "_", name.lower()).strip("_") or "premium_plan"
                base = base[:32]
                plan_id = base
                suffix = 2
                while await context.bot_data["premium_service"].get_plan(plan_id):
                    plan_id = f"{base[:35]}_{suffix}"
                    suffix += 1
                await context.bot_data["premium_service"].create_plan(actor_id, plan_id, name, days, price, "")
                await update.message.reply_text(f"<blockquote>✅ <b>𝐏ʟᴀɴ 𝐂ʀᴇᴀᴛᴇᴅ 𝐒ᴜᴄᴄᴇssғᴜʟʟʏ</b>\n\n📝 𝐍ᴀᴍᴇ: {esc(name)}\n⏳ 𝐃ᴜʀᴀᴛɪᴏɴ: {days} ᴅᴀʏs\n💰 𝐏ʀɪᴄᴇ: ₹{price}</blockquote>", parse_mode="HTML", reply_markup=admin_panel_keyboard())
                context.user_data.pop("awaiting_admin_panel_input", None)
                return True
            raise ValueError("This plan setup expired. Please start Add Plan again.")
        elif kind == "plan_edit":
            plan = await records.get(state["record_id"])
            if not plan or plan.type != "PREMIUM_PLAN": raise ValueError("Plan not found.")
            parts = [x.strip() for x in raw.split("|", 3)]
            if len(parts) < 3: raise ValueError("Format: Plan Name | days | price | description(optional)")
            name, days_s, price_s = parts[:3]; days, price = int(days_s), int(price_s)
            if not name or days < 1 or price < 0: raise ValueError("Use a name, days >= 1 and price >= 0.")
            await records.update(plan.id, data={"name": name, "duration_days": days, "price_inr": price, "description": parts[3] if len(parts) > 3 else plan.data.get("description", "")})
            await context.bot_data["audit_service"].log("premium_plan_updated", actor_id, details={"plan_id": plan.data.get("plan_id")})
            await update.message.reply_text(f"✅ Plan <b>{esc(name)}</b> updated.", parse_mode="HTML", reply_markup=admin_panel_keyboard())
        elif kind == "forcejoin_add":
            parts = [x.strip() for x in raw.split("|", 1)]
            ref = parts[0]
            supplied_url = parts[1] if len(parts) > 1 else ""
            chat = await context.bot.get_chat(ref)
            bot_member = await context.bot.get_chat_member(chat.id, context.bot.id)
            if getattr(bot_member, "status", "") not in {"administrator", "creator"}:
                raise ValueError("Reliable membership checks ke liye bot ko channel/group ka admin banao.")
            url = supplied_url or (f"https://t.me/{chat.username}" if getattr(chat, "username", None) else "")
            if not url.startswith("https://t.me/"):
                raise ValueError("Private chat ke liye valid invite URL bhi bhejo: chat_id | https://t.me/+invite")
            existing = await records.find_one("CONFIG", key="force_join_channel", chat_id=chat.id)
            data = {"key": "force_join_channel", "chat_id": chat.id, "title": chat.title or getattr(chat, "username", "Required chat"), "username": getattr(chat, "username", None), "join_url": url, "active": True}
            if existing:
                await records.update(existing.id, data=data, status="active")
            else:
                await records.save("CONFIG", data, status="active")
            await context.bot_data["audit_service"].log("force_join_added", actor_id, details={"chat_id": chat.id})
            await update.message.reply_text(f"✅ Force-join enabled for <b>{esc(data['title'])}</b>.", parse_mode="HTML", reply_markup=admin_panel_keyboard())
        elif kind == "premium_access":
            parts = raw.split()
            if len(parts) not in {2, 3} or parts[0].lower() not in {"grant", "revoke"}: raise ValueError("Use: grant USER_ID DAYS or revoke USER_ID")
            action = parts[0].lower(); uid = int(parts[1])
            if uid <= 0: raise ValueError("Enter a valid Telegram user ID.")
            premium = context.bot_data["premium_service"]
            if action == "grant":
                if len(parts) != 3: raise ValueError("Grant requires days: grant USER_ID DAYS")
                days = int(parts[2])
                if days < 1: raise ValueError("Days must be at least 1.")
                _, _, expiry = await premium.activate_or_extend(uid, actor_id, days, source="owner_grant")
                await update.message.reply_text(f"✅ Premium granted to <code>{uid}</code> for {days} days. Expiry: {fmt_time(expiry)}", parse_mode="HTML", reply_markup=admin_panel_keyboard())
            else:
                await premium.revoke(uid, actor_id, reason="owner_revoke")
                await update.message.reply_text(f"✅ Premium revoked for <code>{uid}</code>.", parse_mode="HTML", reply_markup=admin_panel_keyboard())
        elif kind == "admin_add":
            # First step accepts a numeric ID or username. Telegram does not
            # expose arbitrary username -> user ID resolution, so usernames
            # are resolved only from users who have started this bot.
            target = raw.strip()
            uid = None
            username = target.lstrip("@").strip().lower() if target.startswith("@") else None
            if username:
                known_users = await records.list("BOT_USER")
                match = next((r for r in known_users if str(r.data.get("username") or "").lower() == username), None)
                if match:
                    uid = int(match.data["user_id"])
                else:
                    raise ValueError("Username not found in bot users. Ask that user to press /start first, or send their numeric Telegram ID.")
            else:
                try:
                    uid = int(target)
                except ValueError:
                    raise ValueError("Send a numeric Telegram ID or a username starting with @.")
            if uid <= 0 or permissions.is_owner(uid):
                raise ValueError("Enter a valid non-owner Telegram user ID.")
            if uid == actor_id:
                raise ValueError("You cannot add yourself as an admin.")
            if permissions.is_bot_admin(uid):
                raise ValueError("This user is already an admin.")
            context.user_data.pop("awaiting_admin_panel_input", None)
            context.user_data["pending_admin_target"] = {"user_id": uid, "username": username}
            from telegram import InlineKeyboardButton, InlineKeyboardMarkup
            from security.callbacks import encode
            role_buttons = [_btn("🐸 𝐉ᴜɴɪᴏʀ 𝐀ᴅᴍɪɴ", encode("admin_panel", "admin_add_role_junior"), "primary")]
            if permissions.is_owner(actor_id):
                role_buttons.append(_btn("🛡 𝐒ᴇɴɪᴏʀ 𝐀ᴅᴍɪɴ", encode("admin_panel", "admin_add_role_senior"), "success"))
            role_rows = [role_buttons]
            await update.message.reply_text(
                f"<blockquote>👤 <b>𝐔sᴇʀ 𝐅ᴏᴜɴᴅ</b>\n\n🆔 𝐔sᴇʀ 𝐈𝐃: <code>{uid}</code>\n\n🛡 𝐂ʜᴏᴏsᴇ ᴛʜᴇ 𝐀ᴅᴍɪɴ 𝐑ᴏʟᴇ:</blockquote>",
                parse_mode="HTML", reply_markup=InlineKeyboardMarkup(role_rows),
            )
        else:
            raise ValueError("Unknown admin panel input flow.")
    except (ValueError, TypeError) as exc:
        await update.message.reply_text(f"<blockquote>❌ {esc(str(exc))}\n\nPlease try again, or send /cancel.</blockquote>", parse_mode="HTML")
        return True
    except Exception as exc:
        # Never expose tokens or raw stack traces to a chat; logs hold details.
        import logging
        logging.getLogger("admin_panel").exception("Admin panel input failed")
        await update.message.reply_text("<blockquote>❌ Could not complete that action. Check that the bot has the required chat access and try again.</blockquote>", parse_mode="HTML")
        return True
    context.user_data.pop("awaiting_admin_panel_input", None)
    return True

