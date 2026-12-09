# TharOS security notes

TharOS can run any command on this PC, so access to it equals access to the PC.

## Controls in place
- **Owner lock.** Only `OWNER_CHAT_ID` in a private chat is obeyed. Everything else is ignored silently and logged with the sender's id.
- **Pairing.** The owner id is set once via `/pair <one-time code>`. The code file is deleted after pairing.
- **Secrets.** The token lives only in `.env`, which is git-ignored. `.env.example` has no secrets.
- **Permission mode.** The default is `auto`, which uses Claude's safety classifier. `bypassPermissions` is opt-in per `/mode` and shows a warning.
- **Terminal takeover.** `/takeit` can type into any interactive Claude Code terminal on this PC, as you. It is owner-only like every command, writes only to `claude.exe` processes found by the hook registry or process scan, and never to other programs. Permission prompts are still answered by you (`/key`), not automatically.
- **Network exposure.** There are no open inbound ports: the bot uses outbound HTTPS long-polling only. The lock socket binds `127.0.0.1` and is never listened on.

## Recommendations
1. **Keep the bot token secret.** If it ever leaks, revoke it in @BotFather: `/revoke`, then pick your bot. Put the new token in `.env` and run `scripts\stop.ps1`, then `scripts\start.ps1`.
2. **Telegram account.** Turn on 2-step verification (Settings → Privacy → Two-Step Verification). Whoever controls your Telegram controls your PC.
3. Don't add the bot to groups. It ignores them anyway.
4. **Lost phone?** Revoke the token in @BotFather from another device. That cuts TharOS off instantly.
5. **Changing the owner.** Clear `OWNER_CHAT_ID` in `.env` and restart. The bot logs a new pairing code to `logs/tharos.log`.
