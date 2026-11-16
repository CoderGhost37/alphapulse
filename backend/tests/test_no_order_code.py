"""AlphaPulse never places, changes or cancels orders. This guard keeps it that way."""

import os
import re
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]

FORBIDDEN: dict[str, re.Pattern[str]] = {
    "order method": re.compile(
        r"\b(?:(?:place|modify|cancel)_(?:multi_|gtt_|smart_)?order|create_smart_order|exit_positions)\b"
    ),
    "order SDK class": re.compile(
        r"\b(?:OrderApi(?:V3)?|(?:Place|Modify|Multi)Order(?:V3)?Request|GttPlaceOrderRequest)\b"
    ),
    "order REST path": re.compile(
        r"/order[\w-]*(?:/[\w-]+)*/(?:place|create|modify|cancel|exit)\b"
    ),
}
SCANNED_SUFFIXES = {".py", ".ts", ".tsx", ".js", ".mjs", ".sh", ".toml", ".yaml", ".yml", ".json"}
SKIPPED_DIRS = {
    ".git",
    ".claude",
    ".venv",
    "node_modules",
    "dist",
    ".data",
    ".audit",
    "docs",
    "__pycache__",
}


def find_order_references(root: Path) -> list[str]:
    hits = []
    for directory, subdirs, files in os.walk(root):
        subdirs[:] = [d for d in subdirs if d not in SKIPPED_DIRS and not d.endswith("_cache")]
        for name in files:
            path = Path(directory, name)
            if path.suffix not in SCANNED_SUFFIXES or path.samefile(__file__):
                continue
            for lineno, line in enumerate(path.read_text(errors="ignore").splitlines(), 1):
                hits += [
                    f"{path.relative_to(root)}:{lineno}: {kind}: {line.strip()}"
                    for kind, pattern in FORBIDDEN.items()
                    if pattern.search(line)
                ]
    return hits


def test_codebase_has_no_order_code() -> None:
    assert find_order_references(REPO) == []


@pytest.mark.parametrize(
    "snippet",
    [
        "upstox_client.OrderApiV3(client).place_order(body)",
        "groww.modify_order(order_id, quantity=1)",
        "groww.create_smart_order(spec)",
        "api.place_gtt_order(request)",
        'httpx.post(f"{BASE}/v1/order/create", json=payload)',
        'session.delete("https://api.upstox.com/v2/order/cancel")',
    ],
)
def test_guard_catches_order_calls(tmp_path: Path, snippet: str) -> None:
    (tmp_path / "broker.py").write_text(f"{snippet}\n")
    assert find_order_references(tmp_path)
