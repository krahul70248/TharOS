"""High-level send helpers with HTML -> plain-text fallback."""
from __future__ import annotations

from pathlib import Path

from .formatting import md_to_html, split_markdown, split_plain
from .telegram_api import Bot, TelegramError

PHOTO_EXT = {".jpg", ".jpeg", ".png", ".webp"}


def keyboard(buttons) -> dict | None:
    """Inline keyboard from rows of (label, data): data is a command the bot runs on tap
    ("/takeit pid:123"), "!"-prefixed to remove the buttons once used. None = no buttons."""
    if not buttons:
        return None
    return {"inline_keyboard": [[{"text": t, "callback_data": d[:64]} for t, d in row] for row in buttons if row]}


def send_html(bot: Bot, chat_id: int, html_text: str, reply_to: int | None = None,
              silent: bool = False, plain_fallback: str | None = None, buttons=None) -> int | None:
    params = {"chat_id": chat_id, "text": html_text, "parse_mode": "HTML",
              "disable_web_page_preview": True, "disable_notification": silent}
    if buttons:
        params["reply_markup"] = keyboard(buttons)
    if reply_to:
        params["reply_parameters"] = {"message_id": reply_to, "allow_sending_without_reply": True}
    try:
        return bot.call("sendMessage", params)["message_id"]
    except TelegramError as e:
        if e.code != 400:
            raise
        params.pop("parse_mode")
        params["text"] = (plain_fallback or html_text)[:4000]
        return bot.call("sendMessage", params)["message_id"]


def send_markdown(bot: Bot, chat_id: int, md: str, reply_to: int | None = None,
                  silent: bool = False) -> list[int]:
    ids = []
    for i, chunk in enumerate(split_markdown(md)):
        if not chunk.strip():
            continue
        try:
            mid = send_html(bot, chat_id, md_to_html(chunk), reply_to if i == 0 else None, silent,
                            plain_fallback=chunk)
        except TelegramError:
            mid = None
            for part in split_plain(chunk):
                mid = bot.call("sendMessage", {"chat_id": chat_id, "text": part,
                                               "disable_notification": silent})["message_id"]
        if mid:
            ids.append(mid)
    return ids


def edit_html(bot: Bot, chat_id: int, message_id: int, html_text: str, buttons=None) -> None:
    """Edit a message. Its buttons are kept only if passed again (an edit without them removes them)."""
    params = {"chat_id": chat_id, "message_id": message_id, "text": html_text,
              "parse_mode": "HTML", "disable_web_page_preview": True}
    if buttons:
        params["reply_markup"] = keyboard(buttons)
    try:
        bot.call("editMessageText", params, retries=1)
    except TelegramError as e:
        if "not modified" not in str(e).lower():
            raise


def send_file(bot: Bot, chat_id: int, path: str | Path, caption: str | None = None,
              reply_to: int | None = None, as_photo: bool | None = None) -> int:
    p = Path(path)
    size = p.stat().st_size
    if size > 50 * 1024 * 1024:
        raise TelegramError(f"{p.name} is {size / 1e6:.1f} MB; Telegram bots can send at most 50 MB")
    photo = (p.suffix.lower() in PHOTO_EXT and size < 10 * 1024 * 1024) if as_photo is None else as_photo
    params = {"chat_id": chat_id}
    if caption:
        params["caption"] = caption[:1000]
    if reply_to:
        params["reply_parameters"] = {"message_id": reply_to, "allow_sending_without_reply": True}
    method, field = ("sendPhoto", "photo") if photo else ("sendDocument", "document")
    try:
        return bot.call(method, params, files={field: p}, timeout=300)["message_id"]
    except TelegramError:
        if photo:  # e.g. dimensions too large -> send as document
            return bot.call("sendDocument", params, files={"document": p}, timeout=300)["message_id"]
        raise
