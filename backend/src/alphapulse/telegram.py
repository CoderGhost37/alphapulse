"""Telegram, send only: a text message from Kushagra's bot to his own chat with it.

The bot's token is part of the request URL, so nothing here quotes a URL or an HTTP error's own
words, and `alphapulse.logs` redacts the token's shape wherever a library logs one.
"""

import json
import re
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field

import httpx2

from alphapulse.logs import redact
from alphapulse.settings import Settings

API_URL = "https://api.telegram.org"
TIMEOUT_SECONDS = 10.0
# Telegram's limit for one message.
TEXT_LENGTH = 4096
DETAIL_LENGTH = 400
TOKEN = re.compile(r"\d{6,12}:[\w-]{30,64}")
CHAT_ID = re.compile(r"-?\d{1,19}")


class TelegramError(Exception):
    """Why a message was not sent, in words safe to store: they never quote the token."""


@dataclass(frozen=True)
class Bot:
    token: str = field(repr=False)
    chat_id: int


def read_bot(settings: Settings) -> Bot | None:
    """The bot and the chat it sends to, or None when Telegram is off: neither setting is set.
    Raises TelegramError when one is set without the other or the token file cannot be used.
    """
    path, chat = settings.telegram_bot_token_file, settings.telegram_chat_id
    if path is None and chat is None:
        return None
    if path is None or chat is None:
        unset = "TELEGRAM_BOT_TOKEN_FILE" if path is None else "TELEGRAM_CHAT_ID"
        raise TelegramError(f"{unset} is not set.")
    if not CHAT_ID.fullmatch(chat.strip()):
        raise TelegramError("TELEGRAM_CHAT_ID must be the chat's number, such as 123456789.")
    chat_id = int(chat)
    try:
        token = path.read_text().strip()
    except FileNotFoundError:
        raise TelegramError(f"There is no file at {path}.") from None
    except (OSError, UnicodeDecodeError) as error:
        reason = error.strerror if isinstance(error, OSError) else "it is not UTF-8 text"
        raise TelegramError(f"{path} cannot be read: {reason}.") from None
    if not TOKEN.fullmatch(token):
        raise TelegramError(f"{path} does not hold a bot token as BotFather gives it.")
    return Bot(token, chat_id)


class Telegram:
    def __init__(self, http: httpx2.Client, bot: Bot) -> None:
        self._http = http
        self._bot = bot

    def send(self, text: str) -> None:
        """Sends `text` as plain text, cut to Telegram's limit. Raises TelegramError unless
        Telegram says it took the message.
        """
        try:
            response = self._http.post(
                f"{API_URL}/bot{self._bot.token}/sendMessage",
                json={"chat_id": self._bot.chat_id, "text": text[:TEXT_LENGTH]},
            )
        except httpx2.HTTPError as error:
            # The error's own words can quote the URL, which holds the token.
            raise TelegramError(f"Telegram could not be reached: {type(error).__name__}") from None
        try:
            body = json.loads(response.content)
        except ValueError:
            body = None
        if response.status_code == 200 and isinstance(body, dict) and body.get("ok") is True:
            return
        said = body.get("description") if isinstance(body, dict) else None
        reason = f": {said}" if isinstance(said, str) and said.strip() else ""
        detail = f"Telegram answered HTTP {response.status_code}{reason}"
        raise TelegramError(redact(detail.replace(self._bot.token, "[redacted]"))[:DETAIL_LENGTH])


@contextmanager
def open_telegram(bot: Bot, transport: httpx2.BaseTransport | None = None) -> Iterator[Telegram]:
    with httpx2.Client(
        transport=transport, timeout=TIMEOUT_SECONDS, follow_redirects=False
    ) as http:
        yield Telegram(http, bot)
