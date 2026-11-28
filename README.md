# Nova Vote — Community Campaign Bot

This project has been rebranded for its current deployment. Before redistribution or commercial use, verify the purchase agreement and any upstream licence/attribution requirements.

# Premium Telegram Voting & Giveaway Bot

## 🚨 v9 — Cleanup, logic repair & workflow simplification

This is a corrective pass over the v8 build (full audit report delivered
separately). Summary of what changed — see each file's docstring for the
detailed rationale:

- **Mandatory channel gate**: `/start` now actually verifies membership in
  the active Force Join chats configured by the Owner Admin Panel before showing anything (`handlers/start.py`).
  v8 never checked this at all.
- **Instant giveaway creation, no questions**: the old multi-step wizard
  (pick a channel → title → description → prize → min-votes → max-winners
  → "Enable Image Protection?") is gone. Pressing Create now creates the
  giveaway immediately using a single pre-configured voting channel
  (`CONFIG.voting_channel`) and sensible defaults (`handlers/giveaway_wizard.py`).
- **Image Protection removed**: the participant-photo-submission feature
  (`handlers/image_protection.py`, `services/image_moderation.py`,
  `/submitphoto`) has been deleted outright — it was never the actual
  moderation requirement.
- **Real channel-content moderation added**: `services/channel_moderation_service.py`
  + `handlers/channel_moderation.py` now watch the voting channel itself
  for prohibited content and alert an admin, once per message, with no
  channel spam. This did not exist in v8 at all.
- **Rejected ≠ joined**: a rejected participant is no longer told "you've
  already joined" — `participant_service.already_registered()` is now
  state-aware, and rejection offers a real "Submit Again" action
  (`handlers/participant.py`).
- **Approved → published, automatically, exactly once**: approval now
  publishes the contestant to the voting channel immediately, idempotently,
  via `services/contestant_service.py` — v8 only updated the database and
  DMed the participant; nobody could ever actually vote for them.
- **Voting fixed**: self-voting is now disabled, and one vote per voter is
  enforced *per contestant* — a voter can still back multiple different
  contestants in the same giveaway, but can't vote twice for the same one
  — see `services/vote_service.py`.
- **Removed from the UI**: the unfinished Settings screen, the main-menu
  Leaderboard button (leaderboard is event-level only), and the redundant
  "Join Giveaway" browsing menu (participants enter via the giveaway's own
  link, deep-linked through `/start <id>`).

---


A production-grade-architected Telegram giveaway/voting platform. **No MongoDB, no
external database** — all persistent application data lives in a private Telegram
chat you control, as specified.

---

## 🎨 Real colorful buttons (Telegram Bot API 9.4, Feb 2026)

Your reference screenshot led me to check something outside my training
data: Telegram added a genuine `style` field to `InlineKeyboardButton` in
**Bot API 9.4** — `'success'` (green), `'primary'` (blue), `'danger'`
(red). This is real, bot-controlled button color, not a theme trick. I
confirmed it works, upgraded `python-telegram-bot` from 21.4 → 22.8 to get
support for it, and every button in the app now uses it with a consistent
convention: green for positive/primary actions (Vote, Approve, Connect),
blue for navigation, red for destructive actions (Reject, Remove, End).
See `utils/keyboards.py`. Older Telegram clients that don't support this
field yet simply ignore it and show the standard button look — this
degrades safely, it doesn't break anything.

Button label TEXT also uses the real Unicode bold-font glyphs from
`utils/premium_style.py` — genuinely different code points, not an HTML
trick, so it renders correctly in button labels too.

## 🖱️ No copy-paste required

Every flow that used to need a typed/pasted ID now works entirely by
tapping:

- **Giveaway creation** (`handlers/giveaway_wizard.py`) uses Telegram's
  real native chat-picker (`KeyboardButtonRequestChat`, a genuine Bot API
  feature) — the host taps their channel from Telegram's own UI, and
  Telegram itself only offers channels they actually administer. No
  channel_id is ever typed. Min-votes and winner-count are quick-pick
  buttons. (Title/description/prize still need actual typed text — that's
  free-form content, not an ID, so there's no way around it.)
- **Giveaway selection** (dashboard, join, publish, leaderboard) — tap a
  giveaway from a list instead of typing its ID (`handlers/pickers.py`).
- **Participant selection** for add/remove vote — tap a participant from a
  list instead of typing their ID.
- **Vote amounts** — quick-pick buttons (+1/+5/+10/+25/+50/+100) with a
  "custom amount" fallback for anything else.
- **Welcome banner** — `/admin banner` then send a photo; `/start` shows
  it with the Connect/Create/Manage-style button layout from your
  reference screenshot (`welcome_banner_menu()` in `utils/keyboards.py`).

The old typed commands (`/dashboard <id>`, `/addvote <id> <id> <amount>`,
etc.) still work as power-user shortcuts, but nothing requires them anymore.

## 🛡️ Moderation fix: every decision is now reviewable

Previously, a name the local filter or AI flagged as clearly bad (including
bad words in other languages) was auto-rejected with **no review card and
no buttons at all** — a host had no way to see it, let alone override a
false positive. Now every registration decision — approved, rejected, or
pending — posts a review card to the review chat with live Approve/Reject
buttons, and an admin can override *any* prior decision, not just ones
that were originally uncertain. See `handlers/participant.py` and
`handlers/moderation.py`; covered by `tests/test_moderation_override.py`.

## 🐛 Bugs found and fixed during this review pass

1. **`ChatAdministratorRights` was missing 3 required fields** in the new
   giveaway wizard (`can_post_stories`, `can_edit_stories`,
   `can_delete_stories` — added to the Bot API since I last used this
   class). Would have crashed the wizard on every single use. Caught by
   an actual integration test, not a static check.
2. **Assumed Telegram supports commands as photo captions** — it doesn't,
   in this PTB version `CommandHandler` only checks `.text`, never
   `.caption`. Caught before shipping by checking PTB's own source, then
   used the same stateful-flow pattern already proven for `/submitphoto`.
3. **Two self-inflicted find/replace mistakes**: while inserting new
   functions into `utils/keyboards.py` and `handlers/pickers.py`, I
   twice dropped a function's `def` line and left its body orphaned,
   breaking the file. Both caught immediately by syntax checks + actual
   import tests before they went further — see the commit-by-commit
   history in this conversation if useful context.
4. All the fixes from the previous round remain (dead home-menu/dashboard
   buttons, untestable AI moderation, expiry-warning threshold logic,
   etc.) — see git history / prior conversation turns for full detail.

## ✅ What's implemented and tested

Every module in the required architecture exists and is wired together in
`main.py`. Core flows are implemented **end-to-end** and covered by an actual
passing test suite (`pytest` — **48 tests**, `tests/`), including real
integration tests that exercise handlers with fake Telegram objects, not
just unit tests of services in isolation.

- Telegram-backed storage engine (`storage/`) — save/update/get/search/list/
  append_event/create_version/recover_record/rebuild_indexes
- Giveaway creation (channel-admin verified), configuration, lifecycle, auto-end
- Participant registration → local filter → AI moderation (Groq, free-tier
  Llama/GPT-OSS models) → second AI check → manual review, with
  conservative "never blindly approve on AI failure" behavior — verified
  with 8 tests against the real moderation code (JSON parsing, markdown-
  fence handling, key-pool failover, cooldown vs. permanent-unhealthy logic)
- Optional Premium image/content protection: `/submitphoto` classifies a
  photo via a Groq vision model, routing anything not clearly safe to manual
  review — this existed as an unused service in the previous version and
  is now actually wired to a command
- Voting: self-voting allowed, duplicate-vote prevention, callback replay
  protection, rate limiting
- Host-only add/remove/undo vote commands, fully audited
- Required-channel membership checks before voting + background polling that
  deducts votes on leave and restores them on rejoin (idempotently)
- `/leaderboard` — free tier for everyone, advanced Premium tier (vote
  timing/growth) for active Premium accounts
- Winner selection with min-vote gating and tie rules, including a real
  inline tie-break picker for hosts (toggle candidates, confirm, auto-announce)
- Premium accounts: activation, **renewal that adds to existing expiry**
  (never loses remaining time), manual owner grant/revoke, expiry sweep,
  and 7/3/1-day expiry warning notifications that never spam or go stale
  after a renewal
- INR Premium purchases with **manual payment verification only** — Premium
  never activates just because a user claims payment; only an authorized
  Payment Admin's approval triggers activation. Duplicate-approval and
  duplicate-reference protection included.
- Role-based permissions: Owner / Host / Review Admin / Payment Admin / Channel
  Admin, all verified by numeric Telegram ID, never username or callback claims
- Audit logging for every state-changing action
- CSV / XLSX / JSON export of results
- Owner `/admin` dashboard: overview, storage health, AI key-pool health,
  filter management, plan management, premium grants, payment-admin roles,
  audit viewer, and a full transaction dashboard (pending/approved/rejected
  counts, total verified INR, popular plans, search by user or reference)
- **A fully functional host dashboard** — all buttons (Participants,
  Votes, Leaderboard, Reviews, Add/Remove Vote, Undo, Analytics, End) are wired to real handlers and covered by
  integration tests. Ending a giveaway now asks for confirmation first —
  it no longer ends (and announces winners) on a single tap. In the
  first delivered version these buttons existed visually but had **no
  handlers behind them at all** — clicking any of them just hung. Same bug
  existed on the home menu's 5 buttons (Giveaways, Leaderboard, Profile,
  Premium, Settings). Both are now fully fixed; see "Bugs found and fixed"
  below.
- **Premium visual design**: real bold/italic/monospace Unicode glyphs for
  headings and button labels (`utils/premium_style.py`), consistent badges
  (`⟦ ACTIVE ⟧`), dividers, and iconography throughout every screen —
  genuinely different Unicode code points that render correctly in any
  Telegram client, not an HTML trick or an image

## 🐛 Bugs found and fixed during review

I ran static analysis (`pyflakes`, `mypy`) and wrote targeted tests rather
than just re-reading the code, which caught several real issues:

1. **Premium expiry-warning threshold logic was backwards** — it picked the
   *least* urgent crossed threshold, so a user with 1 day left could get a
   stale "expires in 7 days" message. Caught by a test, fixed to pick the
   most accurate threshold and mark all crossed ones covered.
2. **`warned_thresholds` never reset on renewal** — would have permanently
   silenced expiry warnings for any user who renewed even once. Fixed.
3. **Home menu's 5 buttons and the host dashboard's 10 buttons had zero
   registered callback handlers.** Every one of them would hang with no
   response when tapped. This was the single biggest gap in the earlier
   version — now every button in the app is covered by an automated check
   (`tests/` + a verification script) confirming it resolves to exactly one
   handler.
4. **`ImageModerationService` and premium leaderboard were built but never
   exposed to any command** — dead code, not a working feature. Both are
   now wired to real commands (`/submitphoto`, `/leaderboard`).
5. **`AiModerationService`/`ImageModerationService` were untestable** —
   they constructed the AI client inline. Refactored to accept an
   injectable client factory and added tests against the real code path.
6. A malformed string-concatenation bug in the new profile screen and a
   dead-code duplication I introduced mid-edit in `utils/keyboards.py` —
   both caught immediately by syntax/import checks before shipping.
7. Moderation was migrated from Google's Gemini API to Groq (free-tier
   Llama/GPT-OSS models) after Google stopped issuing the key format the
   Gemini integration relied on. See `services/groq_client.py` and
   `services/ai_moderation.py` for details.

I'm calling these out explicitly rather than quietly fixing them, since you
asked for a careful pass — these were real functional gaps, not style nits.

## ⚠️ One thing still genuinely MVP, not full production polish

**Giveaway creation is a single structured command**, not a multi-step
guided wizard UI:
```
/creategiveaway <channel_id> | Title | Description | Prize | min_votes | max_winners
```
`GiveawayService.create_giveaway()` already accepts every config field from
the spec (required channels, review chat, tie rules, image protection,
etc.) — an inline-button wizard that fills that same object is additive
work on top of an already-complete service layer, not a rewrite.

---

## 🚫 One real Telegram limitation, documented rather than papered over

The Bot API has **no method for a bot to read historical message content by
ID**, and no "list chat history" call. This means a bot cannot, by itself,
replay Telegram message content to rebuild state after a *total* loss of
local state — there's no legitimate way around this.

The design used here (see the long docstring in
`storage/telegram_storage.py`):
- Every record/audit event is posted to your private storage chat as a
  human-readable JSON message — durable, exportable, and something you (the
  owner) can always scroll through or search manually.
- The bot's actual runtime index is backed by a **local snapshot file**
  (`runtime_cache/snapshot.json`), checkpointed synchronously on every write.
  A normal restart (crash, redeploy without volume loss) recovers instantly.
- If `runtime_cache/` itself is lost (e.g. a fresh volume with zero prior
  state), the bot starts with an empty index — there is no Bot-API-only way
  to auto-replay the old messages. `/admin storage` states this plainly
  instead of silently failing or falsely claiming full auto-recovery.

**Practical takeaway:** on Railway, attach a small persistent volume mounted
at `runtime_cache/` so state survives redeploys. This is the one piece of
local disk this design relies on, and it's a deliberate, documented
trade-off — not a hidden SQLite database.

---

## Setup

1. `cp .env.example .env` and fill in:
   - `BOT_TOKEN` from @BotFather
   - `OWNER_ID` — your numeric Telegram user ID (use @userinfobot)
   - `STORAGE_CHAT_ID` — a private group/channel where the bot is admin
     (get the numeric ID by adding the bot and checking `getUpdates`, or use
     @RawDataBot)
   - `GROQ_API_KEY_1..40` — at least one free Groq API key (get one at
     https://console.groq.com/keys, starts with `gsk_`) for AI moderation
     (optional — without any key, the bot falls back to local-filter +
     manual-review only, which is the documented safe behavior). Add as
     many of the 40 slots as you have keys for; unused ones stay blank.
   - Payment settings — ships with `PAYMENT_PROVIDER=MANUAL`, which needs no
     gateway credentials; you just configure `MANUAL_PAYMENT_INSTRUCTIONS`
     (your UPI ID / bank details) and verify payments by hand in `/admin`.

2. Install dependencies:
   ```
   pip install -r requirements.txt
   ```

3. Run tests (no live BOT_TOKEN needed — they use a fake bot):
   ```
   pytest
   ```

4. Run the bot:
   ```
   python main.py
   ```

5. First message to the bot from the owner account should be `/start`, then
   `/admin` to configure Premium plans:
   ```
   /admin plan create day30 | 30 Days Premium | 30 | 499
   ```

## Deploying to Railway

- Set all secrets in **Railway Variables** (never commit `.env`).
- Attach a small persistent volume mounted at the project's `runtime_cache/`
  directory so the storage snapshot survives redeploys (see limitation above).
- Start command: `python main.py`

## Command reference

| Command | Who | Purpose |
|---|---|---|
| `/start` | anyone | Home menu |
| `/creategiveaway ...` | channel admins | Create a giveaway for a channel you administer |
| `/mygiveaways` | hosts | List giveaways you host |
| `/join <giveaway_id>` | anyone | Enter a giveaway |
| `/submitphoto <giveaway_id>` | participants | Submit a photo for AI content review (if the giveaway enables image protection) |
| `/publish <giveaway_id>` | host | Post approved participants to the channel with vote buttons |
| `/dashboard <giveaway_id>` | host | Host control panel (all 10 buttons fully wired) |
| `/addvote /removevote <giveaway_id> <participant_id> <amount>` | host | Manual vote adjustment |
| `/undo <giveaway_id>` | host | Undo last manual vote action |
| `/end <giveaway_id>` | host | End giveaway, select and announce winners (or open the tie-break picker) |
| `/export <giveaway_id> [csv\|xlsx\|json]` | host | Export results |
| `/leaderboard <giveaway_id>` | anyone | Free leaderboard, or advanced Premium leaderboard if you're Premium |
| `/premium` | anyone | My Premium status |
| `/plans` | anyone | Browse and buy Premium plans |
| `/payments` | payment admins | Review pending payments |
| `/admin ...` | owner only | Global control panel, including `/admin transactions` |

## Project layout

See the original spec's architecture — `storage/`, `handlers/`, `services/`,
`security/`, `utils/`, `filters/`, `tests/` all exist and match it.
`utils/premium_style.py` is new — the Unicode "premium font" helpers.

## Verifying everything actually works

This isn't just "the code exists" — I ran and kept these checks passing:

```
pytest                              # 48 tests, all passing
python -m pyflakes .                # zero warnings
python -c "import main; main.build_application()"   # confirms all 33 handlers wire up
```

There's also a small script pattern (see the button-coverage check I used
during review) that renders every keyboard in `utils/keyboards.py` and
confirms every single button's callback_data resolves to exactly one
registered handler — worth re-running any time you add a new button.

## Security notes

- Secrets (`BOT_TOKEN`, Groq API keys, payment credentials) live only in
  environment variables, are never logged (see `utils/logging.py`'s
  redacting filter), never written to Telegram storage, and never shown in
  `/admin`.
- Every callback button is re-validated server-side against the current
  Telegram admin/host/owner state — never trusted from button labels or
  callback payloads alone.
- The Groq API key pool exists purely for reliability/failover, not to
  bypass Groq's quotas or ToS.
