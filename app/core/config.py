"""Application settings, loaded once from the environment.

Every value here comes from an env var (see `.env.example`). App code reads
settings through `get_settings()`, never `os.environ` directly, so there is a
single typed, validated place where configuration enters the system.
"""

from __future__ import annotations

from functools import lru_cache
from typing import Literal
from urllib.parse import urlsplit

from pydantic import Field, SecretStr, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

Environment = Literal["development", "production"]

# Which of the two independent instances this process is (ADR-0006 addendum):
# "personal" - my laptop, local Postgres, manual ingestion only, real data.
# "demo"     - Render + Neon, public URL, daily GitHub Actions ingestion,
#              disposable sample data only. Same codebase, never the same
#              database. Orthogonal to `Environment` above, which only picks
#              a log format.
Deployment = Literal["personal", "demo"]

_LOCAL_HOSTS = {"localhost", "127.0.0.1", "::1"}


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_prefix="TORTOISEANDHIRE_",
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
        populate_by_name=True,
    )

    # Deployment platforms (Neon, Render, ...) inject a bare `DATABASE_URL`, so
    # this one field opts out of the TORTOISEANDHIRE_ prefix.
    database_url: str = Field(
        default="postgresql+psycopg://tortoiseandhire:tortoiseandhire@localhost:5432/tortoiseandhire",
        validation_alias="DATABASE_URL",
    )

    api_token: str = "change-me"
    env: Environment = "development"
    deployment: Deployment = "personal"
    log_level: str = "INFO"
    timezone: str = "America/New_York"
    discovery_ruleset_path: str = "config/discovery.yml"
    sources_config_path: str = "config/sources.yml"
    metrics_enabled: bool = True
    # Boards fetched at once within one source (each source also has its own
    # request rate limit). Sources themselves run side by side.
    ingest_target_concurrency: int = Field(default=8, ge=1, le=64)
    # profile.yml + resumes (ADR-0014). Deliberately outside the repo, which
    # sits in a synced folder and may be public. `~` is expanded by the loader.
    private_dir: str = "~/.local/share/TortoiseAndHire-private"
    # The AI port's own key (roadmap 2.5): TORTOISEANDHIRE_ANTHROPIC_API_KEY in .env,
    # deliberately not the SDK's ANTHROPIC_API_KEY. This machine also runs Claude
    # Code under a different Anthropic account; the pipeline must bill only the
    # account this key belongs to and never pick up another credential.
    anthropic_api_key: SecretStr | None = None
    # Hard spend caps on AI calls, in USD, over the calendar month / day in
    # `timezone` (decided 2026-11-27: $50 a month). The daily cap only stops a
    # runaway loop; the monthly one is the budget.
    llm_monthly_cap_usd: float = Field(default=50.0, gt=0)
    llm_daily_cap_usd: float = Field(default=5.0, gt=0)
    # A one-day top-up (decided 2026-12-06: "another $5 for the rest of today"): this much is added
    # to the daily cap on the calendar day (in `timezone`) named by `llm_daily_cap_extra_for`
    # ("2026-12-06"), and on no other day - it expires by itself, so nothing is left to undo.
    llm_daily_cap_extra_usd: float = Field(default=0.0, ge=0, le=100)
    llm_daily_cap_extra_for: str = ""
    # Auto-submit (roadmap 3.6, ADR-0014 §4-5): at most this many applications a day in total
    # (and three per company, fixed), over the calendar day in `timezone`. Only matters once an
    # ATS has earned auto-submit with its 20 clean runs.
    autosubmit_daily_cap: int = Field(default=120, ge=1, le=1000)
    # The first this-many forms that carry a cover letter are filled and left for me to read and
    # Submit even where auto-submit is earned (3.9b); after that many I have submitted myself,
    # they go like any other. 0 = no check.
    letter_forms_to_check: int = Field(default=10, ge=0, le=1000)
    # Workday free-text questions ("why are you interested in this role?") drafted while the form
    # is filled, from the chosen resume and my notes (3.8). On by default since 2026-12-20, behind
    # two gates in code: not before 20 clean Workday submissions, and only for a form where free
    # text is all that is left open. Off: such a question stops the form for me, as before. Costs
    # a drafting call and a fact-check call per question.
    workday_draft: bool = True
    # Workday auto-submit (3.8e): press Submit on a form that reached Review with every field
    # verified, once Workday has its 20 clean runs and inside the day's cap. A form that holds a
    # free-text answer written by the AI is left for me to read first (said 2026-12-29: "for a
    # while, till I think it works well"): set `workday_submit_drafted` to send those too.
    workday_submit: bool = True
    workday_submit_drafted: bool = False

    @property
    def is_production(self) -> bool:
        return self.env == "production"

    @model_validator(mode="after")
    def _demo_never_points_at_a_local_database(self) -> Settings:
        """Fail closed (ADR-0006 addendum) rather than silently running the
        public demo against a local/default database - this is exactly the
        shape of the incident that took `ingest` down for two days: a missing
        `DATABASE_URL` fell back to the local-dev default instead of erroring."""
        if self.deployment == "demo" and urlsplit(self.database_url).hostname in _LOCAL_HOSTS:
            raise ValueError(
                "TORTOISEANDHIRE_DEPLOYMENT=demo but DATABASE_URL points at "
                f"{urlsplit(self.database_url).hostname!r} - the public demo must never run "
                "against a local database. Set DATABASE_URL to the demo Neon connection string."
            )
        return self


@lru_cache
def get_settings() -> Settings:
    """The process-wide Settings instance. Cached so the environment is read once."""
    return Settings()
