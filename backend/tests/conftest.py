import os

import pytest


def pytest_configure(config: pytest.Config) -> None:
    if "DATABASE_URL" not in os.environ:
        pytest.exit('DATABASE_URL is not set. Run: eval "$(../scripts/dev-db)"', returncode=2)
