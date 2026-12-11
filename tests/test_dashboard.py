"""The dashboard is strictly read-only: outputs and data are unchanged."""

from __future__ import annotations

import hashlib
from pathlib import Path

from streamlit.testing.v1 import AppTest


def _snapshot() -> dict[str, str]:
    hashes: dict[str, str] = {}
    root = Path.cwd()
    for folder in ("outputs", "data"):
        base = root / folder
        for path in sorted(base.rglob("*")):
            if path.is_file():
                digest = hashlib.sha256(path.read_bytes()).hexdigest()
                hashes[str(path.relative_to(root))] = digest
    return hashes


def test_dashboard_does_not_modify_outputs_or_data():
    before = _snapshot()
    assert before, "expected committed outputs and data"
    script = Path(__file__).resolve().parent.parent / "app.py"
    app = AppTest.from_file(str(script), default_timeout=60)
    app.run()
    assert not app.exception
    after = _snapshot()
    assert after == before

    logs = [
        frame.value
        for frame in app.dataframe
        if hasattr(frame.value, "columns") and "event_status" in frame.value.columns
    ]
    assert logs, "decision log dataframe was not rendered"
    assert len(logs[0]) > 0
