"""The month files AlphaPulse's hourly jobs read from `out/`."""

import json
import os
import pathlib


def _write_atomically(path: pathlib.Path, text: str) -> None:
    # The jobs read this folder every hour, so they must never see a half-written file.
    partial = path.parent / f".{path.name}.partial"
    partial.write_text(text)
    os.replace(partial, path)


def write_app_files(folder: pathlib.Path, month: str, consensus: dict[str, object], scheme_changes: dict[str, object] | None) -> None:
    """Writes `fund-consensus-<month>.json` and, for a month compared with an earlier one,
    `fund-scheme-changes-<month>.json`. Without a comparison a change file from an earlier build is removed.
    """
    _write_atomically(folder / f"fund-consensus-{month}.json", json.dumps(consensus, indent=1) + "\n")
    changes_path = folder / f"fund-scheme-changes-{month}.json"
    if scheme_changes is None:
        changes_path.unlink(missing_ok=True)
    else:
        _write_atomically(changes_path, json.dumps(scheme_changes, separators=(",", ":")) + "\n")
