"""When a period's answer may be shown as settled."""

from __future__ import annotations

import json
import sqlite3
from contextlib import closing
from datetime import UTC, date, datetime
from decimal import Decimal
from pathlib import Path

import pytest
from test_financial_brief import _insert_transaction

from ledger.core.account_identity import lifecycle_account_ids
from ledger.import_review import pending_reviews_touching, seed_review_candidates
from ledger.reporting.settlement import period_settlement
from ledger.storage.database import (
    AccountLifecycleDB,
    StatementCoverageDB,
    TransactionDB,
    session_scope,
)
from ledger.storage.migrations import ensure_schema

STAMP = datetime(2026, 10, 2, tzinfo=UTC).replace(tzinfo=None)
TODAY = date(2026, 12, 20)
SEPTEMBER = (date(2026, 9, 1), date(2026, 9, 30))
SUMMER = (date(2026, 7, 1), date(2026, 9, 30))


@pytest.fixture
def db(tmp_path: Path) -> Path:
    path = tmp_path / "ledger.db"
    path.parent.chmod(0o700)
    ensure_schema(path)
    path.chmod(0o600)
    return path


def _cover(db: Path, slug: str, *periods: str, institution: str = "Synthetic Bank") -> None:
    with session_scope(db) as session:
        session.add_all(
            StatementCoverageDB(
                account_slug=slug,
                period=period,
                institution=institution,
                statement_type="chequing",
                row_count=3,
                statement_count=1,
                skipped_reason="",
                imported_at=STAMP,
            )
            for period in periods
        )


def _months(first: int, last: int) -> list[str]:
    return [f"2026-{month:02d}" for month in range(first, last + 1)]


def _settle(db: Path, period: tuple[date, date], *, today: date = TODAY):
    return period_settlement(db, *period, review_db=db, today=today)


def test_a_covered_period_with_nothing_waiting_is_settled(db: Path) -> None:
    _cover(db, "chequing", *_months(4, 9))
    result = _settle(db, SUMMER)
    assert result.settled
    assert result.missing == () and result.unverified is None and result.waiting_groups == 0


def test_a_month_the_account_skipped_is_named_by_account(db: Path) -> None:
    _cover(db, "chequing", *_months(4, 9))
    _cover(db, "card", *_months(4, 7), "2026-09", institution="Synthetic Card")
    result = _settle(db, SUMMER)
    assert not result.settled
    assert [(gap.account_slug, gap.institution, gap.period) for gap in result.missing] == [
        ("card", "Synthetic Card", "2026-08")
    ]
    # The gap belongs to August. September alone is still settled.
    assert _settle(db, SEPTEMBER).settled


def test_a_statement_not_imported_yet_blocks_the_newest_month(db: Path) -> None:
    _cover(db, "chequing", *_months(4, 8))
    result = _settle(db, SEPTEMBER, today=date(2026, 10, 1))
    assert [gap.period for gap in result.missing] == ["2026-09"]


def test_a_month_that_is_not_over_is_open_but_misses_nothing(db: Path) -> None:
    _cover(db, "chequing", *_months(4, 8))
    result = _settle(db, SEPTEMBER, today=date(2026, 9, 30))
    assert result.missing == () and result.unverified == "running" and not result.settled
    # An earlier gap in the same period still counts.
    _cover(db, "card", *_months(4, 7), "2026-09")
    result = _settle(db, SUMMER, today=date(2026, 9, 20))
    assert [(gap.account_slug, gap.period) for gap in result.missing] == [("card", "2026-08")]


def test_a_two_month_account_is_not_missing_the_months_between(db: Path) -> None:
    _cover(db, "utility", "2026-01", "2026-03", "2026-05", "2026-07", "2026-09")
    assert _settle(db, SUMMER).settled


def test_months_before_the_first_statement_are_not_gaps(db: Path) -> None:
    _cover(db, "chequing", *_months(4, 9))
    _cover(db, "new-card", "2026-09")
    assert _settle(db, SUMMER).settled


def test_a_short_history_cannot_rule_out_a_later_gap(db: Path) -> None:
    _cover(db, "chequing", *_months(4, 9))
    _cover(db, "new-card", "2026-07")
    result = _settle(db, SUMMER)
    assert not result.settled
    assert result.missing == () and result.unverified == "short_history"


@pytest.mark.parametrize("quiet", ["closed", "dormant"])
def test_a_closed_or_long_silent_account_expects_nothing(db: Path, quiet: str) -> None:
    _cover(db, "chequing", *_months(4, 9))
    _cover(db, "old-card", "2026-01", "2026-02", "2026-03", "2026-04")
    if quiet == "closed":
        with session_scope(db) as session:
            session.add(
                AccountLifecycleDB(
                    account_id=lifecycle_account_ids({}, "old-card", "Synthetic Bank")[0],
                    status="closed",
                    created_at=STAMP,
                    updated_at=STAMP,
                )
            )
    today = date(2026, 6, 2) if quiet == "closed" else TODAY
    period = (date(2026, 5, 1), date(2026, 5, 31)) if quiet == "closed" else SEPTEMBER
    assert _settle(db, period, today=today).settled


def test_no_statement_records_is_unverified_and_never_settled(db: Path) -> None:
    _insert_transaction(db, "csv", date(2026, 9, 4), "-20", "SHOP", "Other")
    result = _settle(db, SEPTEMBER)
    assert not result.settled
    assert result.unverified == "no_records"


def test_an_account_with_entries_but_no_statement_records_is_unverified(db: Path) -> None:
    _cover(db, "chequing", *_months(4, 9))
    _insert_transaction(db, "csv", date(2026, 9, 4), "-20", "SHOP", "Other")
    assert _settle(db, SEPTEMBER).unverified == "no_records"
    assert _settle(db, (date(2026, 7, 1), date(2026, 7, 31))).settled


def test_a_review_queue_that_cannot_be_read_holds_the_answer_open(db: Path) -> None:
    _cover(db, "chequing", *_months(4, 9))
    db.chmod(0o444)
    result = _settle(db, SEPTEMBER)
    assert result.unverified == "review_unreadable" and not result.settled


def _review(db: Path, key: str, ids: list[str], *, day: str | None = None) -> None:
    examples = [{"posting_date": day, "amount_signed": "-1", "description": "x"}] if day else []
    seed_review_candidates(
        db,
        [
            {
                "key": key,
                "merchant": "SHOP",
                "txn_ids": ids,
                "examples": examples,
                "count": len(ids),
                "total_abs_amount": Decimal("1"),
            }
        ],
    )


def test_only_reviews_that_touch_the_period_hold_it_open(db: Path) -> None:
    _cover(db, "chequing", *_months(4, 9))
    _insert_transaction(db, "july", date(2026, 7, 4), "-20", "SHOP", "Other")
    with session_scope(db) as session:
        session.query(TransactionDB).update({"account": "chequing"})
        ids = [row.txn_id for row in session.query(TransactionDB).all()]
    _review(db, "july-shop", ids)
    assert pending_reviews_touching(db, *SEPTEMBER) == 0
    assert pending_reviews_touching(db, *SUMMER) == 1
    assert _settle(db, SEPTEMBER).settled
    result = _settle(db, SUMMER)
    assert not result.settled and result.waiting_groups == 1


def test_a_review_whose_entries_cannot_be_dated_counts_for_every_period(db: Path) -> None:
    _review(db, "lost", ["f" * 40])
    assert pending_reviews_touching(db, *SEPTEMBER) == 1


def test_resolved_reviews_do_not_hold_a_period_open(db: Path) -> None:
    _review(db, "done", ["f" * 40], day="2026-09-05")
    with closing(sqlite3.connect(db)) as connection, connection:
        connection.execute(
            "update import_review set status='resolved', merchant='SHOP', category='Other'"
        )
    assert pending_reviews_touching(db, *SEPTEMBER) == 0


def test_an_unreadable_review_reference_counts(db: Path) -> None:
    _review(db, "bad", ["f" * 40], day="2026-07-05")
    assert pending_reviews_touching(db, *SEPTEMBER) == 1  # one example dates one of its rows only
    with closing(sqlite3.connect(db)) as connection, connection:
        connection.execute("update import_review set txn_ids = ?", (json.dumps({"no": 1}),))
    assert pending_reviews_touching(db, *SEPTEMBER) == 1
