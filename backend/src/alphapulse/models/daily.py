from datetime import date, datetime
from typing import Any

from sqlalchemy import CheckConstraint
from sqlalchemy.orm import Mapped, mapped_column

from alphapulse.db import Base, Money


class DailyDay(Base):
    """Today's calls for one IST trading day, as `alphapulse.daily.rule` gave them when Groww
    had synced that morning. Only `alphapulse.daily.store` writes it, once per day, and never
    rewrites it, so the day's orders do not move while he places them. `body` holds the calls
    and the Groww counts they were built from.
    """

    __tablename__ = "daily_day"
    __table_args__ = (
        CheckConstraint("prices_session < trade_date", name="prices_before_trade_date"),
        CheckConstraint("freed_cash >= 0", name="freed_cash_not_negative"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    trade_date: Mapped[date] = mapped_column(unique=True)
    # The session whose closes the calls use.
    prices_session: Mapped[date]
    built_at: Mapped[datetime]
    groww_synced_at: Mapped[datetime]
    # An estimate of the money earlier sales freed, carried day to day: the buys' budget.
    freed_cash: Mapped[Money]
    body: Mapped[dict[str, Any]]
