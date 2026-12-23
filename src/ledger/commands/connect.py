"""Print the MCP client entry, after saying what a connected client can read."""

from __future__ import annotations

import json
import shutil
import sys
from pathlib import Path
from typing import Annotated

import typer

from ledger.commands.common import resolve_db_path

READ_SERVER = "ledger-mcp"

NOTICE = """\
Before you connect an AI client:
  It can read this whole ledger: dates, amounts, merchants and payees,
  categories, institutions, balances, budgets, plans, and investments.
  Ledger sends nothing itself, but the client may send what it reads to its AI
  provider. That leaves your device.
  Accounts appear as codes, statement files stay here, and this entry cannot
  change your ledger.
Connect only a client you trust. Add this entry to its MCP settings:
"""


def _server_command() -> str:
    """Name this installation's own server, so the entry works from any directory."""
    beside_python = Path(sys.executable).with_name(READ_SERVER)
    if beside_python.is_file():
        return str(beside_python)
    return shutil.which(READ_SERVER) or READ_SERVER


def connect(
    db_path: Annotated[Path | None, typer.Option("--db", help="SQLite database path")] = None,
    config_file: Annotated[
        Path | None,
        typer.Option("--config", help="CLI defaults config file (overrides default locations)"),
    ] = None,
) -> None:
    """Show what a connected AI client can read, then print its MCP entry."""
    database = resolve_db_path(db_path, config_file)
    entry = {"command": _server_command(), "args": ["--db", str(database)]}
    # The notice goes to stderr so the entry alone can be piped into a settings file.
    typer.echo(NOTICE, err=True)
    typer.echo(json.dumps(entry, ensure_ascii=False, indent=2))


__all__ = ["NOTICE", "connect"]
