"""The dashboard as a reader meets it: the menu, the band's states and the way in."""

from __future__ import annotations

import re
from datetime import date
from pathlib import Path

import pytest
from streamlit.testing.v1 import AppTest
from test_financial_brief import _insert_transaction
from test_period_settlement import _cover, _months, _review

from ledger.reporting import settlement
from ledger.storage.migrations import ensure_schema
from ledger.ui import shell

REPO_ROOT = Path(__file__).resolve().parents[1]
ACCOUNT = "synthetic_checking"


@pytest.fixture
def db(tmp_path: Path, monkeypatch) -> Path:
    path = tmp_path / "ledger.db"
    path.parent.chmod(0o700)
    ensure_schema(path)
    path.chmod(0o600)
    for label, on, amount, merchant, category in (
        ("pay", date(2026, 9, 15), "4891.85", "SYNTHETIC EMPLOYER", "Employment Income"),
        ("rent", date(2026, 9, 3), "-1350.00", "SYNTHETIC RENTALS", "Housing"),
        ("food", date(2026, 9, 9), "-655.74", "SYNTHETIC MARKET", "Groceries"),
        ("august", date(2026, 8, 9), "-672.01", "SYNTHETIC MARKET", "Groceries"),
    ):
        _insert_transaction(path, label, on, amount, merchant, category)
    monkeypatch.setenv("LEDGER_DB", str(path))
    monkeypatch.setattr(settlement, "gap_evaluation_date", lambda: date(2026, 12, 20))
    return path


def _open(path: str) -> AppTest:
    at = AppTest.from_file(str(REPO_ROOT / "streamlit_app.py"), default_timeout=60).run()
    assert not at.exception
    return _go(at, path)


def _go(at: AppTest, path: str) -> AppTest:
    """Follow the real link. AppTest can't click one, so replay its page hash."""
    if path not in {link.proto.page for link in at.get("page_link")}:
        # Not the first page behind its word: open the word, then the line under it.
        at = _go(at, shell.MENU[str(shell.section_of(path))][0])
    link = next(link.proto for link in at.get("page_link") if link.proto.page == path)
    at._page_hash = link.page_script_hash
    at.run()
    assert not at.exception
    return at


def _html(at: AppTest) -> str:
    return "\n".join(str(element.proto.body) for element in at.get("html"))


def _accounts(db: Path) -> list[str]:
    from ledger.storage.database import TransactionDB, session_scope

    with session_scope(db) as session:
        return [str(row[0]) for row in session.query(TransactionDB.account).distinct()]


def _cover_all(db: Path, *periods: str) -> None:
    for account in _accounts(db):
        _cover(db, account, *periods, institution="harbour", closes=0)


def test_every_page_opens_from_the_menu(db: Path) -> None:
    at = _open("overview")
    for word, paths in shell.MENU.items():
        labels = [link.proto.label for link in at.get("page_link")][: len(shell.MENU)]
        assert labels == list(shell.MENU)
        _go(at, paths[0])
        for path in paths[1:]:
            _go(at, path)
        assert shell.section_of(paths[-1]) == word


def test_a_page_without_a_period_leaves_the_chosen_one_alone(db: Path) -> None:
    at = _open("overview")
    at.selectbox(key="period_preset").select("All Time").run()
    _go(at, "import-center")
    assert not [box for box in at.selectbox if box.key == "period_preset"]
    _go(at, "categories")
    assert at.selectbox(key="period_preset").value == "All Time"


def test_a_covered_month_with_nothing_waiting_gets_the_black(db: Path) -> None:
    _cover_all(db, *_months(4, 9))
    html = _html(_open("overview"))
    assert 'class="sum-band settled"' in html
    assert "$2,886.11" in html
    assert "nothing waits for your review" in html
    assert "<b>2,005.74</b>" in html


def test_a_waiting_group_takes_the_black_away_and_keeps_the_amount(db: Path) -> None:
    _cover_all(db, *_months(4, 9))
    _review(db, "group", [], day="2026-09-09")
    at = _open("overview")
    html = _html(at)
    assert 'class="sum-band open"' in html and "sum-band settled" not in html
    assert "$2,886.11" in html and "Not settled:" in html
    assert "<b>" not in html
    assert "Review it" in [link.proto.label for link in at.get("page_link")]


def test_a_missing_statement_leaves_no_total(db: Path) -> None:
    _cover_all(db, *_months(4, 7), "2026-09")
    at = _open("overview")
    at.selectbox(key="period_preset").select("All Time").run()
    html = _html(at)
    assert "Ledger has no August 2026 statement for Harbour. No total." in html
    assert "sum-band settled" not in html and 'class="big"' not in html
    assert "2,214.10" not in html
    at = _go(at, "categories")
    html = _html(at)
    assert 'class="big"' not in html and "No total" in html


def test_no_statement_records_is_open_not_settled(db: Path) -> None:
    html = _html(_open("overview"))
    assert "sum-band settled" not in html
    assert "no statement on record" in html


def test_a_missing_ledger_says_so_on_every_page(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setenv("LEDGER_DB", str(tmp_path / "none" / "ledger.db"))
    at = _open("transactions")
    assert "No ledger here yet" in _html(at)
    assert [button.label for button in at.button] == ["Create ledger"]
    _go(at, "overview")
    assert "No ledger here yet" in _html(at)


def test_opened_words_open_one_section_and_close_it(db: Path) -> None:
    at = _open("overview")
    before = len(at.get("plotly_chart"))
    at.button(key="overview_more_Merchants").click().run()
    assert not at.exception
    assert len(at.get("plotly_chart")) == before + 1
    at.button(key="overview_more_Merchants").click().run()
    assert len(at.get("plotly_chart")) == before


def test_private_names_never_reach_an_address(db: Path) -> None:
    """A category link carries a one-shot token, and nothing about the category."""
    at = _open("overview")
    links = [link.proto for link in at.get("page_link") if link.proto.query_string]
    assert links
    for link in links:
        assert re.fullmatch(r"\??brief=[A-Za-z0-9_-]+", link.query_string)
