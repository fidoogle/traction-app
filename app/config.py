from pydantic_settings import BaseSettings, SettingsConfigDict

DEFAULT_SECRET_KEY = "dev-only-change-me"


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    database_url: str = (
        "postgresql+psycopg://traction:traction@localhost:5432/traction"
    )
    secret_key: str = DEFAULT_SECRET_KEY
    access_token_expire_minutes: int = 60 * 24
    # Set true once served over HTTPS (e.g. behind a reverse proxy) so the
    # session cookie is marked Secure. False by default so local/plain-HTTP
    # on-prem dev setups still work.
    cookie_secure: bool = False
    # How far back the Activity page goes; older entries are pruned.
    activity_retention_days: int = 90
    # How long the record of sent emails is kept.
    notification_log_retention_days: int = 90

    # Outgoing email. Entirely optional: with no SMTP host (or from-address,
    # or base URL) the app runs exactly as before and sends nothing. Point it
    # at the church's own mail relay; no hosted email service is involved.
    smtp_host: str = ""
    smtp_port: int = 587
    # "starttls" (port 587), "ssl" (implicit TLS, port 465) or "none" (a plain
    # internal relay, usually port 25).
    smtp_security: str = "starttls"
    smtp_username: str = ""
    smtp_password: str = ""
    smtp_from_address: str = ""
    smtp_from_name: str = "Traction"
    smtp_timeout_seconds: int = 10
    # A send that fails in a way that may pass is retried this many more times,
    # pausing 2s, then 4s, ... between tries. A server that cannot be reached at
    # all is then left alone for the cooldown, so an outage doesn't stall the app.
    smtp_retries: int = 2
    smtp_retry_delay_seconds: float = 2.0
    smtp_down_cooldown_seconds: int = 60
    # Safety net against a bug sending the same person a flood: at most this many
    # (non-account) emails per person per hour; the rest are dropped and logged.
    email_max_per_user_per_hour: int = 20
    # Fallback time zone, used only when an organization's own setting (Settings
    # page; US Central to begin with) is missing or unrecognised. An IANA name.
    default_timezone: str = "America/Chicago"
    # Public address of this app (e.g. https://traction.church.org), used to
    # build links inside emails.
    base_url: str = ""

    # Chat (see PLAN-CHAT.md). Always on, but it can only answer once an Anthropic
    # API key is set; without one the chat drawer says it isn't configured and
    # nothing else is affected. The key can be the church's own: swap it in .env.
    anthropic_api_key: str = ""
    chat_model: str = "claude-sonnet-5-5"
    # low | medium | high | xhigh | max. Medium suits tool-heavy Q&A; tune on real questions.
    chat_effort: str = "medium"
    # Conversations older than this are deleted.
    chat_retention_days: int = 90
    # Safety nets. Per person per hour, and for the whole org per calendar month
    # (input + output tokens; 0 = no monthly cap).
    chat_max_messages_per_user_per_hour: int = 60
    chat_monthly_token_budget: int = 0

    # Meeting recorder (see PLAN-MEETING-TRANSCRIBE.md). While a host records, short pieces of
    # audio go to this speech-to-text service and come back as text; nothing is kept. Blank =
    # the recorder isn't offered. Needs the AI recap (ANTHROPIC_API_KEY) to be useful.
    openai_api_key: str = ""
    stt_model: str = "gpt-4o-transcribe"
    stt_language: str = "en"
    # Safety net per running meeting (about 45 seconds each): 400 is roughly five hours.
    stt_max_segments_per_meeting: int = 400

    @property
    def stt_configured(self) -> bool:
        return bool(self.openai_api_key)

    @property
    def chat_configured(self) -> bool:
        return bool(self.anthropic_api_key)

    @property
    def email_enabled(self) -> bool:
        return bool(self.smtp_host and self.smtp_from_address and self.base_url)

    def absolute_url(self, path: str) -> str:
        return f"{self.base_url.rstrip('/')}/{path.lstrip('/')}"


settings = Settings()
