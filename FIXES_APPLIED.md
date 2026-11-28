# Premium Vote — Admin Console fixes

## Changes in this build

- Fixed the **Premium Plans** button route. It now opens the active plan list directly instead of opening the premium-access gate. The button sends a new message so the list is not hidden by the spoiler-protected welcome photo.
- Kept `/plans` working through the same active-plan service and plan-selection callbacks.
- Changed Premium Plan creation to the requested three-step flow: **Plan Name → Duration in Days → Price in INR**. The plan ID is generated from the plan name and made unique automatically.
- Added per-step validation for plan name, duration and price before saving.
- Changed admin onboarding to **Add Admin → numeric Telegram ID or @username → choose Junior Admin / Senior Admin → success confirmation**.
- Username lookup uses known `/start` users saved by the bot. Telegram does not allow bots to resolve an arbitrary username to a user ID, so the target must have started this bot; numeric IDs can be entered directly.
- Senior Admins can add/remove Junior Admins; only the Owner sees and can grant/revoke Senior Admins.
- Kept role changes persistent and audited, and reject duplicate/self/owner promotions.
- Tightened home-menu layout so Profile and Connected Channels share a row; New Giveaway and Manage Giveaways share a row.
- Preserved `/start`, `/menu`, `/help`, the custom button font/emoji setup, and spoiler protection for the welcome banner.
- Removed duplicate audit logging when creating a Premium Plan.
- Packaged the project with `main.py`, `requirements.txt`, and `Procfile` at the ZIP root so deployment tools can discover the dependency file.

## Validation

- Python source compilation passed (`compileall`).
- ZIP integrity and root deployment files are checked when the archive is built.
- Full pytest execution could not run in this environment because `python-telegram-bot` is not installed and package-network access is unavailable. Run `pip install -r requirements.txt && pytest -q` in the deployment/build environment for the full suite.


## V4 fixes (2026-10-16)
- Fixed `NameError: _btn is not defined` in the admin text-input flow by importing the button factory in that handler's own scope. This was the direct cause of the generic “Could not complete that action” message during Add Admin.
- Shortened home-menu labels and changed the Admin/Help row to a two-column row to reduce long/full-width button footprint. Telegram controls do not expose a pixel-height setting; shorter labels and balanced rows are the supported way to make the keyboard feel more compact.
- Button icon pools now prioritize the IDs from the latest `BUTTONS EMOJI.txt` upload, including variants for repeated emoji. Telegram may still reject individual IDs if they are unavailable to the bot/client; fallback behavior remains.

## V5 — Emoji lists split (messages vs buttons)
- Message text/captions now use IDs from `NEW_EMOJI.txt` (`MESSAGE_CUSTOM_EMOJI_POOLS`), applied through the single `emojify_html()` choke point.
- Button icons use IDs from `BUTTONS_EMOJI.txt` only (`BUTTON_CUSTOM_EMOJI_POOLS`, 1:1 with the file).
- Button-only aliases (🟣→💜, 🐸→🟢, 🛡→🔒, 🆔→👤) fill emojis missing from the buttons file without changing message text.
- Text emojis not present in NEW_EMOJI.txt (e.g. ❌ ⚠ ℹ 🏆 🥇) keep the previous mapping/fallback.
- Static audit: every callback_data action emitted by keyboards/handlers matches a registered CallbackQueryHandler; all admin_panel sub-actions are dispatched.
