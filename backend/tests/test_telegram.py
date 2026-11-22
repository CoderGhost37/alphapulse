"""The Telegram bot: one text message to one chat. Telegram is a MockTransport and the token
is made up.
"""

import json
import logging
from pathlib import Path

import httpx2
import pytest

from alphapulse.commands import telegram_test
from alphapulse.settings import Settings
from alphapulse.telegram import Bot, TelegramError, open_telegram, read_bot

TOKEN = "123456789:AAfake-telegram_bot-token-for-tests0000"  # gitleaks:allow
CHAT_ID = 4242
BOT = Bot(TOKEN, CHAT_ID)
OK = httpx2.Response(200, json={"ok": True, "result": {"message_id": 7}})


class FakeTelegram:
    def __init__(self, answer: httpx2.Response = OK) -> None:
        self.requests: list[httpx2.Request] = []
        self.answer = answer

    def __call__(self, request: httpx2.Request) -> httpx2.Response:
        self.requests.append(request)
        return self.answer

    def texts(self) -> list[str]:
        return [json.loads(request.content)["text"] for request in self.requests]


def token_file(tmp_path: Path, text: str = f"{TOKEN}\n") -> Path:
    path = tmp_path / "telegram_bot_token"
    path.write_text(text)
    return path


def send(telegram: FakeTelegram, text: str = "Hello") -> None:
    with open_telegram(BOT, httpx2.MockTransport(telegram)) as chat:
        chat.send(text)


def test_a_message_is_posted_as_plain_text_to_the_one_chat() -> None:
    telegram = FakeTelegram()
    send(telegram, "The Upstox token expires today")

    (request,) = telegram.requests
    assert request.method == "POST"
    assert str(request.url) == f"https://api.telegram.org/bot{TOKEN}/sendMessage"
    assert json.loads(request.content) == {
        "chat_id": CHAT_ID,
        "text": "The Upstox token expires today",
    }


def test_a_long_message_is_cut_to_telegrams_limit() -> None:
    telegram = FakeTelegram()
    send(telegram, "x" * 5000)
    assert telegram.texts() == ["x" * 4096]


@pytest.mark.parametrize(
    ("answer", "said"),
    [
        (
            httpx2.Response(
                403,
                json={
                    "ok": False,
                    "error_code": 403,
                    "description": "Forbidden: bot was blocked by the user",
                },
            ),
            "Telegram answered HTTP 403: Forbidden: bot was blocked by the user",
        ),
        (
            httpx2.Response(401, json={"ok": False, "description": f"Unauthorized {TOKEN}"}),
            "Telegram answered HTTP 401: Unauthorized [redacted]",
        ),
        (httpx2.Response(502, content=b"bad gateway"), "Telegram answered HTTP 502"),
        (httpx2.Response(200, json={"ok": False}), "Telegram answered HTTP 200"),
    ],
)
def test_a_message_telegram_does_not_take_says_why_without_the_token(
    answer: httpx2.Response, said: str
) -> None:
    with pytest.raises(TelegramError) as raised:
        send(FakeTelegram(answer))
    assert str(raised.value) == said


def test_an_unreachable_telegram_never_quotes_the_url() -> None:
    def down(request: httpx2.Request) -> httpx2.Response:
        raise httpx2.ConnectError(f"cannot reach {request.url}", request=request)

    with (
        pytest.raises(TelegramError) as raised,
        open_telegram(BOT, httpx2.MockTransport(down)) as chat,
    ):
        chat.send("Hello")
    assert str(raised.value) == "Telegram could not be reached: ConnectError"
    assert raised.value.__cause__ is None


def test_the_token_does_not_print() -> None:
    assert TOKEN not in repr(BOT)


def test_telegram_is_off_with_neither_setting_and_refused_with_one(tmp_path: Path) -> None:
    assert read_bot(Settings()) is None
    with pytest.raises(TelegramError, match=r"^TELEGRAM_CHAT_ID is not set\.$"):
        read_bot(Settings(telegram_bot_token_file=token_file(tmp_path)))
    with pytest.raises(TelegramError, match=r"^TELEGRAM_BOT_TOKEN_FILE is not set\.$"):
        read_bot(Settings(telegram_chat_id=str(CHAT_ID)))


def test_blank_settings_from_the_environment_are_unset(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("TELEGRAM_CHAT_ID", "")
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN_FILE", " ")
    monkeypatch.setenv("GROWW_TOTP_TOKEN_FILE", "")
    settings = Settings()
    assert settings.telegram_chat_id is None
    assert settings.telegram_bot_token_file is None
    assert settings.groww_totp_token_file is None
    assert read_bot(settings) is None


@pytest.mark.parametrize(("chat", "chat_id"), [("4242", 4242), (" -1001234 ", -1001234)])
def test_the_chat_id_is_read_as_a_number(tmp_path: Path, chat: str, chat_id: int) -> None:
    settings = Settings(telegram_bot_token_file=token_file(tmp_path), telegram_chat_id=chat)
    assert read_bot(settings) == Bot(TOKEN, chat_id)


def test_a_mistyped_chat_id_refuses_the_message_and_not_the_settings(tmp_path: Path) -> None:
    settings = Settings(telegram_bot_token_file=token_file(tmp_path), telegram_chat_id="@mychat")
    with pytest.raises(TelegramError, match="TELEGRAM_CHAT_ID must be the chat's number"):
        read_bot(settings)


def test_the_bot_is_read_from_its_file_and_a_bad_file_is_refused(tmp_path: Path) -> None:
    path = token_file(tmp_path)
    settings = Settings(telegram_bot_token_file=path, telegram_chat_id=str(CHAT_ID))
    assert read_bot(settings) == BOT

    path.write_text("not a token\n")
    with pytest.raises(TelegramError, match="does not hold a bot token") as raised:
        read_bot(settings)
    assert "not a token" not in str(raised.value)
    path.unlink()
    with pytest.raises(TelegramError, match="There is no file at"):
        read_bot(settings)


def test_the_test_command_sends_one_message_and_reports(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    settings = Settings(telegram_bot_token_file=token_file(tmp_path), telegram_chat_id=str(CHAT_ID))
    telegram = FakeTelegram()
    assert telegram_test(settings, transport=httpx2.MockTransport(telegram)) == 0
    assert telegram.texts() == [
        "AlphaPulse can reach this chat. Suggestions and reminders are copied here."
    ]
    assert capsys.readouterr().out == "Telegram took the test message.\n"

    refused = FakeTelegram(
        httpx2.Response(400, json={"description": "Bad Request: chat not found"})
    )
    assert telegram_test(settings, transport=httpx2.MockTransport(refused)) == 1
    assert capsys.readouterr().out == (
        "The test message was not sent. Telegram answered HTTP 400: Bad Request: chat not found\n"
    )
    assert telegram_test(Settings(), transport=httpx2.MockTransport(telegram)) == 1
    assert "Telegram is off" in capsys.readouterr().out


def test_no_log_line_of_a_send_holds_the_token(caplog: pytest.LogCaptureFixture) -> None:
    from alphapulse.logs import redact

    with caplog.at_level(logging.DEBUG):
        send(FakeTelegram())
    lines = [redact(record.getMessage()) for record in caplog.records]
    assert any("sendMessage" in line for line in lines)
    assert all(TOKEN not in line for line in lines)
