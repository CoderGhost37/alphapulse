"""What a data-health suggestion found, as its `detail` column stores it."""

from datetime import date, datetime
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, TypeAdapter

from alphapulse.models.enums import CorporateActionType, Provider, Source


class _Detail(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")


class JobFailed(_Detail):
    reason: Literal["job_failed"] = "job_failed"
    job: str
    run_id: int
    # Redacted by the runner before it was stored.
    error: str
    failed_at: datetime
    # The fund picks depend on the job (`Job.blocks_picks`), so its failure reaches Telegram.
    blocks_picks: bool = False


class LoginExpiring(_Detail):
    reason: Literal["login_expiring"] = "login_expiring"
    provider: Provider
    expires_at: datetime
    # IST calendar days left when the reminder was built.
    days_left: int
    checked_at: datetime


class InputDue(_Detail):
    """A file only Kushagra can supply has fallen due (`suggestions.inputs`)."""

    reason: Literal["input_due"] = "input_due"
    # A `ManualInput` value.
    input: str
    period: str
    # What is missing, or where to get it.
    items: list[str]


class ActionPending(_Detail):
    reason: Literal["action_pending"] = "action_pending"
    isin: str
    type: CorporateActionType
    ex_date: date
    ratio_from: int
    ratio_to: int
    source: Source
    dispute: str | None


Health = Annotated[
    JobFailed | LoginExpiring | InputDue | ActionPending, Field(discriminator="reason")
]
HEALTH: TypeAdapter[Health] = TypeAdapter(Health)
