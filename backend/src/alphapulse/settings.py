from pathlib import Path
from typing import Literal

from pydantic import Field, ValidationInfo, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Every runtime setting, read from environment variables of the same name."""

    # An error names the setting at fault and never quotes the values, which may be private.
    model_config = SettingsConfigDict(frozen=True, hide_input_in_errors=True)

    database_url: str
    # Compose mounts the database password as a file so it never sits in an env var.
    database_password_file: Path | None = None
    redis_url: str = "redis://localhost:6379/0"
    api_host: str = "127.0.0.1"
    api_port: int = 8000
    log_level: Literal["DEBUG", "INFO", "WARNING", "ERROR"] = "INFO"
    # Send the login cookie only over HTTPS. Turn off only where the app is served over plain
    # HTTP: the dev stack, tests, or a tailnet reached without `tailscale serve --https`.
    auth_cookie_secure: bool = True
    # How often the worker looks for runs requested through the API.
    job_poll_seconds: float = 2.0
    # Run each job slot missed just before the worker started. Off where a test starts a
    # worker and must not reach the network.
    job_catch_up: bool = True
    # Raw downloads, stored by content hash. The worker writes here and the API reads.
    raw_data_dir: Path = Path(".data/raw")
    # A file holding Kushagra's FRED API key. Only the worker mounts it.
    fred_api_key_file: Path | None = None
    # A file holding the OpenAI API key for document extraction. Only the worker mounts it.
    openai_api_key_file: Path | None = None
    upstox_analytics_token_file: Path | None = None
    # Files holding Kushagra's Groww TOTP token and its base32 secret, which log in with no
    # click. Only the worker mounts them.
    groww_totp_token_file: Path | None = None
    groww_totp_secret_file: Path | None = None
    # Files holding a Groww approval key and its secret, read only when neither TOTP file is
    # set. That key logs in only on a day Kushagra approved it on Groww Cloud. With all four
    # unset, Groww is off.
    groww_api_key_file: Path | None = None
    groww_api_secret_file: Path | None = None
    # A file holding the token of Kushagra's Telegram bot, which only the worker mounts, and the
    # id of his own chat with the bot, where suggestions are copied. With both unset, Telegram
    # is off.
    telegram_bot_token_file: Path | None = None
    # Kept as text and read when a message is sent, so a mistyped id fails that message and
    # not the worker.
    telegram_chat_id: str | None = None
    # Kushagra's Grok Bot routine: the HTTPS webhook alerts are POSTed to, and a file holding
    # the shared secret each POST is signed with. Only the worker mounts the file. With either
    # unset, the Grok Bot channel is off.
    grok_webhook_url: str | None = Field(default=None, repr=False)
    grok_webhook_secret_file: Path | None = None
    # Where Kushagra opens the app, such as https://alphapulse.example.ts.net, for the deep link
    # in a Grok Bot alert. Unset, the alert carries the screen's path only.
    app_url: str | None = None
    # The mutual fund consensus store (`spikes/mf-consensus`), whose `raw/<amc>/<month>/`
    # folders the reminder for missing AMC portfolio files reads. Unset, there is no reminder.
    mf_consensus_dir: Path | None = None
    # RBI's disclaimer asks for its permission to cache or deep-link its pages. Kushagra's
    # deployment reads its RSS feeds and keeps each item's title, date and link for one reader
    # (PROGRESS, decisions of 23 Nov 2026); anywhere else they stay off.
    news_rbi_feeds: bool = False
    # The pause between AMFI history requests, so a backfill stays polite.
    amfi_history_delay_seconds: float = 5.0
    # How many months before this one the TER job keeps until each is stored complete.
    # AMFI's terms say "You shall not store electronically any significant portion". Kushagra's
    # deployment runs the monthly TER job for one reader and redistributes nothing (PROGRESS,
    # decisions of 23 Nov 2026); anywhere else it stays off.
    amfi_ter_enabled: bool = False
    amfi_ter_months: int = 12
    # The pause before each AMFI TER file request.
    amfi_ter_delay_seconds: float = 5.0

    @field_validator("*", mode="before")
    @classmethod
    def _blank_is_unset(cls, value: object, info: ValidationInfo) -> object:
        # An env file or Compose passes an unset variable as an empty string, which would
        # otherwise read as the path "." or fail to parse.
        name = info.field_name or ""
        optional = name.endswith("_file") or name in (
            "telegram_chat_id",
            "mf_consensus_dir",
            "grok_webhook_url",
            "app_url",
        )
        return None if optional and isinstance(value, str) and not value.strip() else value
