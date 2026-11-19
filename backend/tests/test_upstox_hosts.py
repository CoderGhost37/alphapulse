from pathlib import Path

SOURCE = Path(__file__).resolve().parents[1] / "src" / "alphapulse"
UPSTOX = SOURCE / "upstox"


def upstox_hosts_outside(root: Path, allowed: Path) -> list[str]:
    return [
        f"{path.relative_to(root)}:{lineno}"
        for path in sorted(root.rglob("*.py"))
        if not path.is_relative_to(allowed)
        for lineno, line in enumerate(path.read_text().splitlines(), 1)
        if "upstox.com" in line.lower()
    ]


def test_only_the_upstox_package_names_an_upstox_host() -> None:
    assert upstox_hosts_outside(SOURCE, UPSTOX) == []
    assert any("upstox.com" in path.read_text() for path in UPSTOX.rglob("*.py"))


def test_the_check_sees_a_host_named_elsewhere(tmp_path: Path) -> None:
    (tmp_path / "upstox").mkdir()
    (tmp_path / "upstox" / "client.py").write_text('HOST = "api.upstox.com"\n')
    (tmp_path / "bars.py").write_text('URL = "https://API.UPSTOX.COM/v3/historical-candle"\n')
    assert upstox_hosts_outside(tmp_path, tmp_path / "upstox") == ["bars.py:1"]
