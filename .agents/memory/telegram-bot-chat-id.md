---
name: Telegram bot chat ID setup
description: How to obtain a valid TELEGRAM_CHAT_ID for a bot that will proactively push messages to a user.
---

A Telegram bot cannot message a user until that user has sent the bot at least one message (Telegram platform restriction, not a bug). Symptoms when this isn't done yet:
- `sendMessage` returns `{"ok":false,"error_code":400,"description":"Bad Request: chat not found"}` even with a seemingly valid numeric chat_id.
- `getUpdates` on the bot's token returns `{"ok":true,"result":[]}` — this is the reliable signal that no message has ever reached this bot.

**How to apply:** When setting up a new Telegram bot integration needing a chat_id secret:
1. Get the bot token from BotFather, verify identity with `getMe` (compare returned `username` against what the user thinks they created — users sometimes hold a token for a different/older bot than the one they message).
2. Ask the user to open `https://t.me/<username>` directly (avoids typos in bot search) and send any message / tap Start.
3. Call `getUpdates` on the bot token — the numeric `message.chat.id` in the response is the correct TELEGRAM_CHAT_ID.
4. Verify end-to-end with a manual `sendMessage` test before declaring the integration working — don't trust "I sent it" without confirming via getUpdates, since users sometimes message the wrong bot.

Also note: sporadic `requests` read-timeouts against api.telegram.org (10s timeout) can happen transiently in the dev sandbox network even when the token/chat_id are correct — retry before assuming a config problem.
