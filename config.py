"""
config.py
Central configuration loader. Reads all secrets from environment variables
(.env locally, Railway Variables in production). Never hard-code secrets here.
"""
import os
from dataclasses import dataclass
from dotenv import load_dotenv

load_dotenv()


def _required(name: str) -> str:
    val = os.getenv(name, "").strip()
    if not val:
        raise RuntimeError(
            f"Missing required environment variable: {name}. "
            f"Set it in your .env (local) or Railway Variables (production)."
        )
    return val


def _optional(name: str, default: str = "") -> str:
    return os.getenv(name, default).strip()


@dataclass(frozen=True)
class Config:
    bot_token: str
    owner_id: int
    storage_chat_id: int
    default_review_chat_id: int | None
    google_api_keys: list[str]
    groq_api_keys: list[str]
    payment_provider: str
    payment_api_key: str
    payment_api_secret: str
    manual_payment_instructions: str
    required_channel: str
    voting_channel: str
    moderation_alert_chat_id: int | None
    premium_max_channels: int
    proxy_url: str | None
    connect_timeout: float
    read_timeout: float
    ai_moderation_timeout: float
    display_timezone: str
    upi_id: str


def _normalize_chat_ref(raw: str) -> str:
    """Accepts '@name', 'name', or a numeric chat id string and returns
    whatever the Bot API expects as a `chat_id` value: '@name' for a
    public username, or the raw numeric string for a numeric id."""
    raw = raw.strip()
    if not raw:
        return raw
    if raw.lstrip("-").isdigit():
        return raw
    return raw if raw.startswith("@") else f"@{raw}"


def load_config() -> Config:
    bot_token = _required("BOT_TOKEN")
    owner_id = int(_required("OWNER_ID"))
    storage_chat_id = int(_required("STORAGE_CHAT_ID"))

    review_raw = _optional("DEFAULT_REVIEW_CHAT_ID")
    default_review_chat_id = int(review_raw) if review_raw else None

    # Keep the ENV setup simple: only two Groq keys are supported.
    # Empty keys are ignored; AI moderation can fall back to manual review.
    google_keys = []  # Legacy compatibility; no Google keys are required.
    groq_keys = [key for key in (_optional("GROQ_API_KEY_1"), _optional("GROQ_API_KEY_2")) if key]

    # Keep deployment ENV minimal: voting uses the same hardcoded default
    # channel as the required-join channel unless changed in this file.
    required_channel = ""  # Force Join is managed only from the Owner Admin Panel.
    voting_channel = ""  # No implicit hardcoded voting channel.

    mod_alert_raw = _optional("MODERATION_ALERT_CHAT_ID")
    moderation_alert_chat_id = int(mod_alert_raw) if mod_alert_raw else default_review_chat_id

    # How many of their OWN channels a Premium host may connect (spec:
    # "n number of GC/channel can be added"). Free hosts connect zero —
    # they always use the bot's single default channel instead (see
    # handlers/channel.py + handlers/giveaway_wizard.py). 0 or a negative
    # value here means "no limit" for Premium hosts.
    premium_max_channels_raw = _optional("PREMIUM_MAX_CHANNELS", "10")
    try:
        premium_max_channels = int(premium_max_channels_raw)
    except ValueError:
        premium_max_channels = 10

    # Optional proxy for reaching api.telegram.org. Leave blank on a normal
    # connection. Set this (e.g. "http://127.0.0.1:10809" or
    # "socks5://127.0.0.1:1080") if this machine's ISP/network/firewall
    # blocks or throttles Telegram directly — that shows up as
    # httpcore.ConnectTimeout -> telegram.error.TimedOut on every request,
    # including the very first get_me() call at startup.
    proxy_url = _optional("PROXY_URL") or None

    # How long to wait when opening the TCP connection / reading a response
    # before PTB raises TimedOut. The library defaults (~5s connect) are too
    # short on slower or congested networks and turn brief hiccups into hard
    # crashes. Override via .env if needed.
    try:
        connect_timeout = float(_optional("CONNECT_TIMEOUT", "20"))
    except ValueError:
        connect_timeout = 20.0
    try:
        read_timeout = float(_optional("READ_TIMEOUT", "20"))
    except ValueError:
        read_timeout = 20.0

    # How long to wait on a single AI moderation call before giving up on
    # that key and either trying another key or falling back to UNCERTAIN
    # (manual review). Previously there was NO timeout at all on these
    # calls, so a slow/hanging response made entry submission hang indefinitely
    # for that user — this is what made the AI moderation feature feel
    # "very slow". A name only ever needs at most two such calls
    # (first check + double-check for a SUSPICIOUS result), so a modest
    # per-call timeout keeps the worst case bounded and fast.
    try:
        ai_moderation_timeout = float(_optional("AI_MODERATION_TIMEOUT_SECONDS", "8"))
    except ValueError:
        ai_moderation_timeout = 8.0

    # Timezone used when showing exact timestamps to hosts — most visibly
    # in the owner voter-lookup screen, which prints the exact
    # second each vote landed. Any IANA name works ("Asia/Kolkata",
    # "Europe/London", "UTC"). Stored data is ALWAYS a UTC epoch; this only
    # changes how it is rendered, so changing it never rewrites history.
    display_timezone = _optional("DISPLAY_TIMEZONE", "UTC") or "UTC"

    return Config(
        bot_token=bot_token,
        owner_id=owner_id,
        storage_chat_id=storage_chat_id,
        default_review_chat_id=default_review_chat_id,
        google_api_keys=google_keys,
        groq_api_keys=groq_keys,
        # Payment settings are deliberately hardcoded to keep Railway ENV simple.
        payment_provider="MANUAL",
        payment_api_key="",
        payment_api_secret="",
        manual_payment_instructions="Pay via UPI and submit the transaction reference for verification.",
        required_channel=required_channel,
        voting_channel=voting_channel,
        moderation_alert_chat_id=moderation_alert_chat_id,
        premium_max_channels=premium_max_channels,
        proxy_url=proxy_url,
        connect_timeout=connect_timeout,
        read_timeout=read_timeout,
        ai_moderation_timeout=ai_moderation_timeout,
        display_timezone=display_timezone,
        upi_id="yourupi@bank",  # Replace with the real UPI ID in this file.
    )


CONFIG = load_config()
