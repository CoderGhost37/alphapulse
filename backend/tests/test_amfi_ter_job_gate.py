"""The monthly TER job does nothing until Kushagra turns it on (AMFI's storage clause)."""

import pytest

from alphapulse.amfi import ter_job


class _Context:
    pass


def test_amfi_ter_is_off_until_enabled(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("AMFI_TER_ENABLED", raising=False)

    def fail(*args: object, **kwargs: object) -> int:
        raise AssertionError("the TER job fetched while off")

    monkeypatch.setattr(ter_job, "ingest_ter", fail)
    assert ter_job.amfi_ter(_Context()) == 0  # type: ignore[arg-type]
