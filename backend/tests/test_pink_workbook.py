import zipfile
from types import SimpleNamespace

import pytest
from pink_workbook import workbook


def test_same_workbook_bytes_do_not_depend_on_wall_clock(monkeypatch: pytest.MonkeyPatch) -> None:
    stamp = [(2026, 11, 18, 12, 0, 0, 2, 322, 0)]
    clock = SimpleNamespace(time=lambda: 0, localtime=lambda _: stamp[0])
    monkeypatch.setattr(zipfile, "time", clock)

    first = workbook()
    stamp[0] = (2026, 11, 18, 12, 0, 4, 2, 322, 0)

    assert workbook() == first
