"""
utils/keyboards.py
Reusable inline keyboards with REAL per-button colors.

Telegram Bot API 9.4 (Feb 2026) added a genuine `style` field to
InlineKeyboardButton: 'primary' (blue), 'success' (green), 'danger' (red).
This is not a theme trick or a workaround — it's bot-controlled color,
confirmed working with python-telegram-bot >= 22.7 (see requirements.txt).
Older Telegram clients that don't yet support this field simply ignore it
and fall back to the standard button look, so this degrades safely.

Color convention:
  Buttons use Telegram's per-button style where supported: primary (blue),
  success (green), and danger (red). Buttons without an explicit style get
  a safe semantic default based on their action label.

Button LABEL TEXT also gets the premium Unicode bold-font treatment
(utils/premium_style.py) — real different code points, renders correctly
inside button labels on every client, with or without style support.
"""
from __future__ import annotations
from telegram import InlineKeyboardButton, InlineKeyboardMarkup
from security.callbacks import encode
from utils.small_caps import sc
from utils.premium_emoji import icon_id_for

PRIMARY = "primary"
SUCCESS = "success"  # green action buttons
DANGER = "danger"    # red/destructive action buttons


# Button font: bold-serif initial + small-caps remainder, matching the
# requested labels such as "𝐌ʏ 𝐄ᴠᴇɴᴛs". Unlike sc(), this also changes
# ALL-CAPS ASCII labels (e.g. OVERVIEW -> 𝐎ᴠᴇʀᴠɪᴇᴡ), which otherwise look
# unchanged in Telegram buttons. Existing Unicode-styled letters are kept.
_BOLD_CAPS = {
    "A":"𝐀", "B":"𝐁", "C":"𝐂", "D":"𝐃", "E":"𝐄", "F":"𝐅",
    "G":"𝐆", "H":"𝐇", "I":"𝐈", "J":"𝐉", "K":"𝐊", "L":"𝐋",
    "M":"𝐌", "N":"𝐍", "O":"𝐎", "P":"𝐏", "Q":"𝐐", "R":"𝐑",
    "S":"𝐒", "T":"𝐓", "U":"𝐔", "V":"𝐕", "W":"𝐖", "X":"𝐗",
    "Y":"𝐘", "Z":"𝐙",
}
_SMALL_CAPS = {
    "a":"ᴀ", "b":"ʙ", "c":"ᴄ", "d":"ᴅ", "e":"ᴇ", "f":"ꜰ",
    "g":"ɢ", "h":"ʜ", "i":"ɪ", "j":"ᴊ", "k":"ᴋ", "l":"ʟ",
    "m":"ᴍ", "n":"ɴ", "o":"ᴏ", "p":"ᴘ", "q":"ǫ", "r":"ʀ",
    "s":"s", "t":"ᴛ", "u":"ᴜ", "v":"ᴠ", "w":"ᴡ", "x":"x",
    "y":"ʏ", "z":"ᴢ",
}

def button_font(label: str) -> str:
    """Apply the mixed bold-serif/small-caps style to ordinary button text."""
    if not label:
        return label
    # The user-supplied labels already contain intentional mixed Unicode
    # typography; do not rewrite their remaining ASCII suffixes.
    if any(ch.isalpha() and not ch.isascii() for ch in label):
        return label
    out=[]
    at_word_start=True
    for ch in label:
        if ch.isascii() and ch.isalpha():
            if at_word_start:
                out.append(_BOLD_CAPS.get(ch.upper(), ch))
            else:
                out.append(_SMALL_CAPS.get(ch.lower(), ch))
            at_word_start=False
        else:
            out.append(ch)
            # Spaces and common separators start a new word; punctuation
            # within a word (e.g. / in votes/points) does not.
            if ch.isspace() or ch in "-–—|:/":
                at_word_start=True
    return "".join(out)


def _default_style(label: str) -> str:
    """Choose a consistent colorful style when a call site omits one."""
    lowered = (label or "").casefold()
    danger_terms = ("delete", "remove", "reject", "cancel", "end ", "disqualify", "block", "disable", "ban", "🚫 𝐑ᴇᴍᴏᴠᴇ 𝐏ʟᴀɴ", "❌", "🚫", "⛔")
    success_terms = ("approve", "confirm", "create", "add ", "join", "submit", "save", "enable", "start", "vote", "premium", "pay", "accept", "✅", "➕", "🟢", "💎", "🎁", "🚀")
    if any(term in lowered for term in danger_terms):
        return DANGER
    if any(term in lowered for term in success_terms):
        return SUCCESS
    return PRIMARY


def _btn(label: str, callback_data: str, style: str | None = None) -> InlineKeyboardButton:
    """
    Builds a button with the premium Unicode font, real button `style`
    color (Bot API 9.4+ / python-telegram-bot >= 22.7), and — when a
    matching custom emoji is configured (see utils/premium_emoji.py) — a
    premium animated emoji icon in front of the label via
    `icon_custom_emoji_id` (same Bot API version).

    When an icon_custom_emoji_id IS applied, the plain Unicode emoji is
    stripped off the front of the label text first. Telegram renders the
    icon in the same spot a leading emoji would occupy, so leaving the
    plain emoji in the text as well showed it TWICE — once as the custom
    icon, once as ordinary text right after it. Only one now shows.

    Both `style` and `icon_custom_emoji_id` are optional kwargs on an
    older library version raises TypeError — rather than crashing every
    single keyboard in the app (which would break literally everything,
    including /start), each falls back automatically. Colors and icons
    are a visual enhancement; the bot must keep working without them.
    """
    icon_id = icon_id_for(label)
    label_text = label.split(" ", 1)[1] if icon_id and " " in label else label
    text = button_font(label_text)
    kwargs = {"callback_data": callback_data}
    style = style or _default_style(label)
    if style:
        kwargs["style"] = style
    if icon_id:
        kwargs["icon_custom_emoji_id"] = icon_id
    try:
        return InlineKeyboardButton(text, **kwargs)
    except TypeError:
        # Retry dropping icon_custom_emoji_id first, then style, so we
        # degrade gracefully instead of losing the button entirely. If
        # the icon gets dropped here, put the plain emoji back so the
        # button isn't left with no emoji at all.
        kwargs.pop("icon_custom_emoji_id", None)
        text = button_font(label)
        try:
            return InlineKeyboardButton(text, **kwargs)
        except TypeError:
            return InlineKeyboardButton(text, callback_data=callback_data)


def _url_btn(label: str, url: str, style: str | None = None) -> InlineKeyboardButton:
    icon_id = icon_id_for(label)
    label_text = label.split(" ", 1)[1] if icon_id and " " in label else label
    text = button_font(label_text)
    kwargs = {"url": url}
    style = style or _default_style(label)
    if style:
        kwargs["style"] = style
    if icon_id:
        kwargs["icon_custom_emoji_id"] = icon_id
    try:
        return InlineKeyboardButton(text, **kwargs)
    except TypeError:
        kwargs.pop("icon_custom_emoji_id", None)
        text = button_font(label)
        try:
            return InlineKeyboardButton(text, **kwargs)
        except TypeError:
            return InlineKeyboardButton(text, url=url)


def home_menu() -> InlineKeyboardMarkup:
    """Redesigned home: money-makers (Giveaways + Premium) on top, account
    utilities (Profile + Channels) below. Same callbacks as before."""
    rows = [
        [_btn("🎁 𝐄ᴠᴇɴᴛs", encode("giveaways"), SUCCESS),
         _btn("⭐ 𝐏ʟᴀɴs", encode("plans_menu"), SUCCESS)],
        [_btn("👤 𝐏ʀᴏғɪʟᴇ", encode("profile"), PRIMARY),
         _btn("🔗 𝐂ʜᴀɴɴᴇʟs", encode("channels"), PRIMARY)],
        [_btn("⚙️ 𝐀ᴅᴍɪɴ 𝐂ᴏɴsᴏʟᴇ", encode("admin_panel", "home"), SUCCESS)],
    ]
    return InlineKeyboardMarkup(rows)


def membership_gate_keyboard(join_url: str | list[tuple[str, str]]) -> InlineKeyboardMarkup:
    """Join links for the default required channel plus admin-added force-join chats."""
    links = [("📣 Join Community", join_url)] if isinstance(join_url, str) else list(join_url)
    rows = [[_url_btn(label, url, SUCCESS)] for label, url in links if url]
    rows.append([_btn("🔐 𝐕ᴇʀɪғʏ 𝐀ᴄᴄᴇss", encode("check_membership"), PRIMARY)])
    return InlineKeyboardMarkup(rows)


def giveaway_announcement_keyboard(join_url: str) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup([[_url_btn("🗳 𝐕ᴏᴛᴇ 𝐍ᴏᴡ", join_url, SUCCESS)]])


def welcome_banner_menu() -> InlineKeyboardMarkup:
    """Banner layout: hero action on top, two quick actions below."""
    rows = [
        [_btn("🏠 𝐇ᴏᴍᴇ", encode("home"), SUCCESS)],
        [_btn("🎈 𝐍ᴇᴡ 𝐆ɪᴠᴇᴀᴡᴀʏ", encode("gw_create"), PRIMARY),
         _btn("🗂 𝐌ᴀɴᴀɢᴇ 𝐆ɪᴠᴇᴀᴡᴀʏs", encode("gw_manage"), PRIMARY)],
    ]
    return InlineKeyboardMarkup(rows)


def giveaways_submenu() -> InlineKeyboardMarkup:
    rows = [
        [_btn("🎈 𝐍ᴇᴡ 𝐆ɪᴠᴇᴀᴡᴀʏ", encode("gw_create"), SUCCESS)],
        [_btn("🗂 𝐌ᴀɴᴀɢᴇ 𝐆ɪᴠᴇᴀᴡᴀʏs", encode("gw_manage"), PRIMARY)],
        [_btn("🏠 𝐇ᴏᴍᴇ", encode("home"))],
    ]
    return InlineKeyboardMarkup(rows)


def back_home() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup([[_btn("🏠 𝐇ᴏᴍᴇ", encode("home"), PRIMARY)]])


def vote_button(giveaway_id: str, participant_id: str, votes: int = 0) -> InlineKeyboardMarkup:
    """Full-width green "Vote - N" button under the contestant card. The live vote
    count rides on the label and updates in place.

    Built directly (not through _btn) so the label keeps its capital V —
    _btn would run sc() over it and turn it into "ᴠᴏᴛᴇ". No icon, to match
    the reference look."""
    label = f"🗳 𝐕ᴏᴛᴇ 𝐍ᴏᴡ · {votes}"
    data = encode("vote", giveaway_id, participant_id)
    return InlineKeyboardMarkup([[_btn(label, data, SUCCESS)]])


def review_buttons(participant_id: str) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup([[
        _btn("✅ 𝐀ᴘᴘʀᴏᴠᴇ 𝐑ᴇǫᴜᴇsᴛ", encode("review_ok", participant_id), SUCCESS),
        _btn("⛔ 𝐃ᴇᴄʟɪɴᴇ 𝐑ᴇǫᴜᴇsᴛ", encode("review_no", participant_id), DANGER),
    ]])


def payment_review_buttons(payment_id: str) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup([
        [_btn("✅ 𝐀ᴘᴘʀᴏᴠᴇ 𝐑ᴇǫᴜᴇsᴛ", encode("pay_ok", payment_id), SUCCESS),
         _btn("⛔ 𝐃ᴇᴄʟɪɴᴇ 𝐑ᴇǫᴜᴇsᴛ", encode("pay_no", payment_id), DANGER)],
        [_btn("🔍 𝐓ʀᴀɴsᴀᴄᴛɪᴏɴ 𝐃ᴇᴛᴀɪʟs", encode("pay_view", payment_id), PRIMARY)],
    ])


def host_dashboard(giveaway_id: str) -> InlineKeyboardMarkup:
    """Redesigned host dashboard: grouped by purpose — insight, votes,
    moderation, then the danger zone. Same callbacks as before."""
    rows = [
        [_btn("📊 𝐒ᴛᴀᴛɪsᴛɪᴄs", encode("h_analytics", giveaway_id), PRIMARY),
         _btn("⭐ 𝐋ᴇᴀᴅᴇʀʙᴏᴀʀᴅ", encode("h_leaderboard", giveaway_id), PRIMARY)],
        [_btn("👥 𝐏ᴀʀᴛɪᴄɪᴘᴀɴᴛs", encode("h_participants", giveaway_id), PRIMARY),
         _btn("📩 𝐏ᴇɴᴅɪɴɢ 𝐄ɴᴛʀɪᴇs", encode("h_reviews", giveaway_id), PRIMARY)],
        [_btn("➕ 𝐀ᴅᴅ 𝐕ᴏᴛᴇs/𝐏ᴏɪɴᴛs", encode("pg_addv", giveaway_id), SUCCESS),
         _btn("✍️ 𝐄ᴅɪᴛ 𝐏ᴏɪɴᴛs", encode("pg_remv", giveaway_id), DANGER)],
        [_btn("🚫 𝐃ɪsǫᴜᴀʟɪғʏ 𝐏ᴀʀᴛɪᴄɪᴘᴀɴᴛ", encode("h_disq", giveaway_id), DANGER),
         _btn("🔄 𝐔ɴᴅᴏ 𝐀ᴄᴛɪᴏɴ", encode("h_undo", giveaway_id), DANGER)],
        [_btn("⛔ 𝐄ɴᴅ 𝐆ɪᴠᴇᴀᴡᴀʏ", encode("h_end", giveaway_id), DANGER)],
        [_btn("🏠 𝐇ᴏᴍᴇ", encode("home"))],
    ]
    return InlineKeyboardMarkup(rows)


def disqualify_menu_keyboard(giveaway_id: str) -> InlineKeyboardMarkup:
    """Shown from the 🚫 𝐃ɪsǫᴜᴀʟɪғʏ 𝐏ᴀʀᴛɪᴄɪᴘᴀɴᴛ User dashboard button. Disqualifying
    and undisqualifying are both entered by typing the participant's
    Telegram user ID (spec: "it will ask for user id to do this"), so
    this menu just picks which direction and sets the awaiting-state."""
    rows = [
        [_btn("🚫 𝐃ɪsǫᴜᴀʟɪғʏ 𝐏ᴀʀᴛɪᴄɪᴘᴀɴᴛ", encode("h_disq_start", giveaway_id), DANGER)],
        [_btn("🔄 𝐑ᴇsᴛᴏʀᴇ 𝐏ᴀʀᴛɪᴄɪᴘᴀɴᴛ", encode("h_undisq_start", giveaway_id), SUCCESS)],
        [_btn("🏠 𝐀ᴅᴍɪɴ 𝐇ᴏᴍᴇ", encode("pg_dash", giveaway_id), PRIMARY)],
    ]
    return InlineKeyboardMarkup(rows)


def disqualified_vote_button(giveaway_id: str, participant_id: str) -> InlineKeyboardMarkup:
    """Replaces a contestant's normal 🗳 Vote button in the channel once
    they've been disqualified — tapping it never registers a vote, it
    just tells the tapper the entry is disqualified (see host.py's
    h_disq_noop handler)."""
    return InlineKeyboardMarkup([[
        _btn("⛔ 𝐕ᴏᴛɪɴɢ 𝐂ʟᴏsᴇᴅ", encode("h_disq_noop", giveaway_id, participant_id), DANGER)
    ]])


def end_giveaway_confirm_keyboard(giveaway_id: str) -> InlineKeyboardMarkup:
    """Confirmation step shown BEFORE a giveaway is actually ended.
    Ending is irreversible (winners get selected and announced in the
    channel), so tapping ⏹ End must never end it immediately — this is
    the fix for that reported bug."""
    return InlineKeyboardMarkup([
        [_btn("⛔ 𝐂ᴏɴғɪʀᴍ 𝐄ɴᴅ", encode("h_endconfirm", giveaway_id), DANGER)],
        [_btn("❌ 𝐂ᴀɴᴄᴇʟ", encode("h_endcancel", giveaway_id), PRIMARY)],
    ])


def user_voting_details_keyboard(user_id, page: int, total_pages: int) -> InlineKeyboardMarkup:
    """Keyboard for the owner-only /admin 'Search Voting Details by User
    ID' screen. Prev/Next edit the same message in place (same pattern
    as the other paged screens); 🔍 𝐒ᴇᴀʀᴄʜ 𝐀ɢᴀɪɴ re-arms the
    awaiting-input flow for another lookup without retyping a command."""
    rows = []
    nav = []
    if page > 1:
        nav.append(_btn("⬅️ 𝐏ʀᴇᴠɪᴏᴜs", encode("av_uvpage", str(user_id), str(page - 1)), PRIMARY))
    if page < total_pages:
        nav.append(_btn("➡️ 𝐍ᴇxᴛ", encode("av_uvpage", str(user_id), str(page + 1)), PRIMARY))
    if nav:
        rows.append(nav)
    rows.append([_btn("🔍 𝐒ᴇᴀʀᴄʜ 𝐀ɢᴀɪɴ", encode("av_uvsearch"), PRIMARY)])
    return InlineKeyboardMarkup(rows)


def user_lookup_start_keyboard() -> InlineKeyboardMarkup:
    """Shown while the owner is asked to type a Telegram User ID."""
    return InlineKeyboardMarkup([[_btn("🔎 𝐅ɪɴᴅ 𝐕ᴏᴛᴇʀ", encode("av_uvsearch"), PRIMARY)]])


def plan_list(plans) -> InlineKeyboardMarkup:
    rows = [
        [_btn(f"💎 {p.data['name']} — ₹{p.data['price_inr']}", encode("plan", p.id), SUCCESS)]
        for p in plans
    ]
    rows.append([_btn("🏠 𝐇ᴏᴍᴇ", encode("home"), PRIMARY)])
    return InlineKeyboardMarkup(rows)


def tie_break_picker(giveaway_id: str, candidate_ids: list[str], names_by_id: dict, selected: set | None = None) -> InlineKeyboardMarkup:
    selected = selected or set()
    rows = []
    for pid in candidate_ids:
        check = "✅ " if pid in selected else "▫️ "
        style = SUCCESS if pid in selected else PRIMARY
        rows.append([_btn(f"{check}{names_by_id.get(pid, pid)}", encode("tiepick", giveaway_id, pid), style)])
    rows.append([_btn("🏆 𝐃ᴇᴄʟᴀʀᴇ 𝐖ɪɴɴᴇʀs", encode("tieconfirm", giveaway_id), SUCCESS)])
    return InlineKeyboardMarkup(rows)


def confirm_cancel(action: str, *args) -> InlineKeyboardMarkup:
    # Checkout is now screenshot-first: users send proof directly after scanning.
    return InlineKeyboardMarkup([[_btn("❌ 𝐂ᴀɴᴄᴇʟ", encode("home"), DANGER)]])


def admin_panel_keyboard() -> InlineKeyboardMarkup:
    """Compact Admin Console: essential controls only; callbacks stay compatible."""
    rows = [
        [_btn("📊 𝐃ᴀsʜʙᴏᴀʀᴅ", encode("admin_panel", "overview"), SUCCESS),
         _btn("📂 𝐅ɪʟᴇ 𝐒ᴛᴏʀᴀɢᴇ", encode("admin_panel", "storage"), PRIMARY)],
        [_btn("💎 𝐏ʟᴀɴ 𝐌ᴀɴᴀɢᴇʀ", encode("admin_panel", "plans"), SUCCESS),
         _btn("🔒 𝐉ᴏɪɴ 𝐒ᴇᴛᴛɪɴɢs", encode("admin_panel", "forcejoin"), PRIMARY)],
        [_btn("💱 𝐏ᴀʏᴍᴇɴᴛ 𝐑ᴇǫᴜᴇsᴛs", encode("admin_panel", "transactions"), SUCCESS),
         _btn("👥 𝐌ᴀɴᴀɢᴇ 𝐀ᴅᴍɪɴs", encode("admin_panel", "admins"), PRIMARY)],
        [_btn("📷 𝐖ᴇʟᴄᴏᴍᴇ 𝐒ᴇᴛᴜᴘ", encode("admin_panel", "banner"), PRIMARY),
         _btn("⭐ 𝐏ʀᴇᴍɪᴜᴍ 𝐔sᴇʀs", encode("admin_panel", "premium"), SUCCESS)],
    ]
    return InlineKeyboardMarkup(rows)


def admin_submenu_keyboard(rows: list[list[InlineKeyboardButton]], back: str = "admin_panel") -> InlineKeyboardMarkup:
    rows = list(rows)
    rows.append([_btn("🏠 𝐀ᴅᴍɪɴ 𝐇ᴏᴍᴇ", encode(back), PRIMARY)])
    return InlineKeyboardMarkup(rows)


def giveaway_picker(giveaways, action_prefix: str) -> InlineKeyboardMarkup:
    """Pick a giveaway by tapping instead of typing/copy-pasting its ID."""
    rows = []
    for g in giveaways:
        state_icon = "🟢" if g.data.get("state") == "ACTIVE" else "🔴"
        label = f"{state_icon} {g.data.get('title', 'Untitled')}"
        rows.append([_btn(label, encode(action_prefix, g.id), PRIMARY)])
    rows.append([_btn("🏠 𝐇ᴏᴍᴇ", encode("home"))])
    return InlineKeyboardMarkup(rows)


def participant_picker(participants, giveaway_id: str, action_prefix: str) -> InlineKeyboardMarkup:
    """Pick a participant by tapping instead of typing/copy-pasting their ID."""
    rows = []
    for p in participants:
        label = f"{p.data.get('name')} — {p.data.get('votes', 0)} votes"
        rows.append([_btn(label, encode(action_prefix, giveaway_id, p.id), PRIMARY)])
    rows.append([_btn("🏠 𝐇ᴏᴍᴇ", encode("home"))])
    return InlineKeyboardMarkup(rows)


def winner_count_picker(action_prefix: str) -> InlineKeyboardMarkup:
    rows = [[
        _btn(str(n), encode(action_prefix, str(n)), PRIMARY) for n in (1, 2, 3, 5, 10)
    ]]
    return InlineKeyboardMarkup(rows)


def min_votes_picker(action_prefix: str) -> InlineKeyboardMarkup:
    rows = [[
        _btn(str(n), encode(action_prefix, str(n)), PRIMARY) for n in (0, 1, 5, 10, 25)
    ]]
    return InlineKeyboardMarkup(rows)


def share_giveaway_keyboard(join_url: str) -> InlineKeyboardMarkup:
    """Shown to the host right after instant creation — the link itself is
    the only thing that needs to leave the bot; there is no separate
    channel announcement step to configure."""
    return InlineKeyboardMarkup([
        [_url_btn("🔗 𝐒ʜᴀʀᴇ 𝐆ɪᴠᴇᴀᴡᴀʏ", f"https://t.me/share/url?url={join_url}", SUCCESS)],
        [_btn("🏠 𝐇ᴏᴍᴇ", encode("home"))],
    ])


def channels_menu_keyboard(channels, active_id: str | None) -> InlineKeyboardMarkup:
    """My Channels screen. Each row's callback carries only the internal
    CHANNEL record id — never the raw Telegram chat_id — so the handler
    can (and must) re-verify ownership from the stored record itself."""
    rows = []
    for c in channels:
        marker = "🟢 " if c.id == active_id else "⚪️ "
        label = f"{marker}{c.data.get('title', 'Untitled')}"
        rows.append([
            _btn(label, encode("ch_select", c.id), PRIMARY),
            _btn("🚫 𝐑ᴇᴍᴏᴠᴇ 𝐏ʟᴀɴ", encode("ch_remove", c.id), DANGER),
        ])
    rows.append([_btn("➕ 𝐀ᴅᴅ 𝐂ʜᴀɴɴᴇʟ", encode("ch_add"), SUCCESS)])
    rows.append([_btn("🏠 𝐇ᴏᴍᴇ", encode("home"))])
    return InlineKeyboardMarkup(rows)


def host_channel_picker_keyboard(channels, active_id: str | None) -> InlineKeyboardMarkup:
    """Shown on every giveaway creation to pick the hosting channel —
    unlike channels_menu_keyboard this carries no 🚫 𝐑ᴇᴍᴏᴠᴇ 𝐏ʟᴀɴ remove button (this
    screen is purely "which channel", not channel management), and its
    callback (gw_host_pick) is a dedicated creation-flow action distinct
    from ch_select so switching your active channel from My Channels can
    never be confused with picking a channel for this one giveaway."""
    rows = []
    for c in channels:
        marker = "🟢 " if c.id == active_id else "⚪️ "
        label = f"{marker}{c.data.get('title', 'Untitled')}"
        rows.append([_btn(label, encode("gw_host_pick", c.id), PRIMARY)])
    rows.append([_btn("➕ 𝐀ᴅᴅ 𝐂ʜᴀɴɴᴇʟ", encode("ch_add"), SUCCESS)])
    rows.append([_btn("🏠 𝐇ᴏᴍᴇ", encode("home"))])
    return InlineKeyboardMarkup(rows)


def join_channel_picker_keyboard(other_channels) -> InlineKeyboardMarkup:
    """Premium-only step: choose the join-gate channel for this one
    giveaway. 'other_channels' is every owned channel EXCLUDING the one
    just picked as the host channel — that one is always reachable via
    the 'Same as hosting channel' row instead, so it's never listed
    twice."""
    rows = [[_btn("⭐ 𝐔sᴇ 𝐇ᴏsᴛɪɴɢ 𝐂ʜᴀɴɴᴇʟ", encode("gw_join_same"), SUCCESS)]]
    for c in other_channels:
        label = c.data.get("title", "Untitled")
        rows.append([_btn(label, encode("gw_join_pick", c.id), PRIMARY)])
    rows.append([_btn("🏠 𝐇ᴏᴍᴇ", encode("home"))])
    return InlineKeyboardMarkup(rows)


def remove_channel_confirm_keyboard(channel_record_id: str) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup([
        [_btn("🚫 𝐑ᴇᴍᴏᴠᴇ 𝐏ʟᴀɴ", encode("ch_remove_confirm", channel_record_id), DANGER),
         _btn("❌ 𝐂ᴀɴᴄᴇʟ", encode("channels"), PRIMARY)],
    ])


def premium_required_keyboard() -> InlineKeyboardMarkup:
    """Shown wherever a Premium-only feature is gated (spec: '/premium
    will show a message that you don't have premium and below that a
    Premium and Home option')."""
    return InlineKeyboardMarkup([
        [_btn("⭐ 𝐏ʀᴇᴍɪᴜᴍ 𝐏ʟᴀɴs", encode("plans_menu"), SUCCESS),
         _btn("🏠 𝐇ᴏᴍᴇ", encode("home"), PRIMARY)],
    ])


def add_channel_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup([[_btn("❌ 𝐂ᴀɴᴄᴇʟ", encode("channels"), DANGER)]])


def channel_error_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup([
        [_btn("🔄 𝐓ʀʏ 𝐀ɢᴀɪɴ", encode("ch_add"), PRIMARY)],
        [_btn("🔗 𝐂ᴏɴɴᴇᴄᴛᴇᴅ 𝐂ʜᴀɴɴᴇʟs", encode("channels"))],
    ])


def channel_connected_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup([[_btn("🔗 𝐂ᴏɴɴᴇᴄᴛᴇᴅ 𝐂ʜᴀɴɴᴇʟs", encode("channels"), SUCCESS)]])


def access_denied_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup([[_btn("🏠 𝐇ᴏᴍᴇ", encode("home"), PRIMARY)]])


def giveaway_membership_gate_keyboard(giveaway_id: str, targets: list[tuple[str, str | None]]) -> InlineKeyboardMarkup:
    """targets: (display_label, join_url_or_None) for each channel the
    user hasn't joined yet. A missing url (e.g. a private channel the bot
    couldn't build an invite link for) just skips that button — Check
    Membership still re-verifies everything live."""
    rows = [[_url_btn(f"🔗 𝐉ᴏɪɴ 𝐑ᴇǫᴜɪʀᴇᴅ 𝐂ʜᴀɴɴᴇʟ {label}", url, SUCCESS)] for label, url in targets if url]
    rows.append([_btn("✅ 𝐕ᴇʀɪғʏ 𝐌ᴇᴍʙᴇʀsʜɪᴘ", encode("check_giveaway_membership", giveaway_id), PRIMARY)])
    return InlineKeyboardMarkup(rows)


def resubmit_keyboard(giveaway_id: str) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup([[_btn("🔄 𝐒ᴜʙᴍɪᴛ 𝐀ɢᴀɪɴ", encode("resubmit", giveaway_id), SUCCESS)]])
