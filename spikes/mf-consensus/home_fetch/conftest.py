from pathlib import Path

import amc_fetch
import pytest


@pytest.fixture
def vps(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """A stand-in for `ssh kushagra-vps`: the command runs under sh in a home directory of its own."""
    home = tmp_path / "home"
    home.mkdir()
    fake = tmp_path / "ssh"
    fake.write_text(f'#!/bin/sh\nshift\ncd {home} && exec sh -c "$1"\n')
    fake.chmod(0o755)
    monkeypatch.setattr(amc_fetch, "SSH", (str(fake),))
    return home
