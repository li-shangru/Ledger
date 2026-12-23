"""Connecting an AI client says what it can read before printing the entry."""

from __future__ import annotations

import json
from pathlib import Path

from typer.testing import CliRunner

from ledger.cli import app
from ledger.commands.connect import NOTICE
from ledger.storage.database import init_database


def test_connect_tells_the_operator_before_it_prints_the_entry(tmp_path: Path) -> None:
    db = tmp_path / "ledger.db"
    init_database(db)

    result = CliRunner().invoke(app, ["connect", "--db", str(db)])

    assert result.exit_code == 0, result.output
    entry = json.loads(result.stdout)
    assert Path(entry["command"]).name == "ledger-mcp"
    assert entry["args"] == ["--db", str(db.resolve())]
    assert result.stderr.strip() == NOTICE.strip()
    assert result.output.index("That leaves your device") < result.output.index('"command"')


def test_connect_refuses_a_missing_ledger_without_printing_an_entry(tmp_path: Path) -> None:
    result = CliRunner().invoke(app, ["connect", "--db", str(tmp_path / "missing.db")])

    assert result.exit_code == 1
    assert '"command"' not in result.output
