"""
handlers/premium.py
💎 PREMIUM menu: view plans, my premium status, start a purchase (spec 37-43, 53-54).
"""
from __future__ import annotations
from io import BytesIO
from urllib.parse import urlencode
import qrcode
from utils.telegram_helpers import safe_edit
from telegram import Update
from telegram.ext import ContextTypes
from security.callbacks import decode
from services.premium_service import PremiumService
from config import CONFIG
from utils.helpers import clear_awaiting_states
from utils.formatting import (
    premium_status_text, premium_checkout_text, premium_payment_done_prompt,
    premium_plans_header, premium_command_list_text, premium_required_text,
)
from utils.small_caps import sc
from utils.keyboards import plan_list, confirm_cancel, back_home, premium_required_keyboard


async def premium_menu_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """/premium — spec: shows ALL premium commands. Usable if the caller
    has Premium; otherwise shows 'you don't have premium' plus a 💎
    Premium / 🏠 Home choice, exactly as spec'd."""
    premium: PremiumService = context.bot_data["premium_service"]
    active = await premium.is_active(update.effective_user.id)

    if not active:
        await update.message.reply_text(
            premium_required_text("Premium commands"), parse_mode="HTML", reply_markup=premium_required_keyboard(),
        )
        return

    acc = await premium.get_account(update.effective_user.id)
    text = (
        premium_status_text(
            active, acc.data.get("plan_id") if acc else None,
            acc.data.get("started_at") if acc else None,
            acc.data.get("expires_at") if acc else None,
        )
        + "\n" + premium_command_list_text(active)
    )
    await update.message.reply_text(text, parse_mode="HTML", reply_markup=back_home())


async def premium_menu_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Home menu's 💎 Premium button — same gating/content as /premium,
    plus a direct link into plan browsing since that's the natural next
    action for a non-Premium user landing here."""
    query = update.callback_query
    premium: PremiumService = context.bot_data["premium_service"]
    active = await premium.is_active(update.effective_user.id)

    if not active:
        await query.answer()
        text = premium_required_text("Premium commands") + f"\n\n{sc('Send /plans to view Premium plans')}."
        await safe_edit(query, text, parse_mode="HTML", reply_markup=premium_required_keyboard())
        return

    await query.answer()
    acc = await premium.get_account(update.effective_user.id)
    text = (
        premium_status_text(
            active, acc.data.get("plan_id") if acc else None,
            acc.data.get("started_at") if acc else None,
            acc.data.get("expires_at") if acc else None,
        )
        + "\n" + premium_command_list_text(active)
        + f"\n{sc('Send /plans to view or renew Premium plans')}."
    )
    await safe_edit(query, text, parse_mode="HTML", reply_markup=back_home())


async def _show_plans(context: ContextTypes.DEFAULT_TYPE, message):
    """Single source of truth for /plans and its active-plan listing."""
    premium: PremiumService = context.bot_data["premium_service"]
    plans = await premium.list_active_plans()
    if not plans:
        await message.reply_text(
            "<blockquote>📦 <b>PREMIUM PLANS</b>\n\nNo plans are available right now. Please try again later.</blockquote>",
            parse_mode="HTML", reply_markup=back_home(),
        )
        return
    await message.reply_text(
        premium_plans_header(), parse_mode="HTML", reply_markup=plan_list(plans),
    )

async def plans_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await _show_plans(context, update.message)


async def plans_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Open active plans from any Premium Plans button and always answer the callback.

    Send a new text message instead of editing the welcome-photo caption. The
    welcome photo is intentionally spoiler-protected; editing its caption would
    leave the plan list hidden behind the spoiler until the user reveals it.
    """
    query = update.callback_query
    await query.answer()
    premium: PremiumService = context.bot_data["premium_service"]
    plans = await premium.list_active_plans()
    if not plans:
        await context.bot.send_message(
            chat_id=update.effective_chat.id,
            text="<blockquote>📦 <b>PREMIUM PLANS</b>\n\nNo plans are available right now. Please try again later.</blockquote>",
            parse_mode="HTML", reply_markup=back_home(),
        )
        return
    await context.bot.send_message(
        chat_id=update.effective_chat.id,
        text=premium_plans_header(), parse_mode="HTML", reply_markup=plan_list(plans),
    )


async def plan_selected_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    _, args = decode(query.data)
    plan_record_id = args[0]
    premium: PremiumService = context.bot_data["premium_service"]
    plan = await premium.records.get(plan_record_id)
    if plan is None:
        await query.answer("Plan no longer available.", show_alert=True)
        return

    context.user_data["pending_plan_record_id"] = plan_record_id
    amount = float(plan.data["price_inr"])
    upi_id = CONFIG.upi_id
    text = (
        f"💎 <b>{plan.data['name']}</b>\n"
        f"⏳ Duration: <b>{plan.data['duration_days']} days</b>\n"
        f"💰 Amount: <b>₹{amount:g}</b>\n\n"
        f"📲 Scan the UPI QR below and pay ₹{amount:g}.\n"
        "After paying, send the payment screenshot here. The bot will then ask for your UTR."
    )
    await safe_edit(query, text, parse_mode="HTML", reply_markup=confirm_cancel("premium", plan_record_id))

    # UPI QR is generated per selected plan and exact amount.
    upi_uri = "upi://pay?" + urlencode({
        "pa": upi_id, "pn": "VoteBot Premium", "am": f"{amount:.2f}",
        "cu": "INR", "tn": f"Premium {plan.data['name']}"
    })
    qr_img = qrcode.make(upi_uri)
    qr_buffer = BytesIO()
    qr_buffer.name = "premium-payment-qr.png"
    qr_img.save(qr_buffer, format="PNG")
    qr_buffer.seek(0)
    context.user_data["awaiting_payment_screenshot_for"] = plan_record_id
    context.user_data.pop("awaiting_payment_reference_for", None)
    context.user_data.pop("pending_payment_proof_file_id", None)
    await context.bot.send_photo(
        chat_id=update.effective_user.id,
        photo=qr_buffer,
        caption=(f"💳 Pay ₹{amount:g} to <code>{upi_id}</code>.\n"
                 "After payment, send the screenshot as a photo in this chat."),
        parse_mode="HTML",
    )
    await query.answer()


async def payment_done_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    _, args = decode(query.data)
    plan_record_id = args[0]
    clear_awaiting_states(context.user_data)
    context.user_data["awaiting_payment_reference_for"] = plan_record_id
    await safe_edit(query, premium_payment_done_prompt(), parse_mode="HTML")
    await query.answer()
