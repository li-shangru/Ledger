"""When a period's answer may be shown as settled."""

from __future__ import annotations

import json
import sqlite3
from contextlib import closing
from datetime import UTC, date, datetime, timedelta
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
    StatementCoverageIntervalDB,
    TransactionDB,
    session_scope,
)
from ledger.storage.migrations import ensure_schema
from ledger.utils.dates import month_end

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


def _cover(
    db: Path,
    slug: str,
    *periods: str,
    institution: str = "Synthetic Bank",
    closes: int | None = None,
) -> None:
    """File one statement per month. ``closes`` prints dates on them: 0 for whole
    calendar months, or the day of the month each one ends on."""
    with session_scope(db) as session:
        for period in periods:
            session.add(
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
            )
            if closes is None:
                continue
            first = date.fromisoformat(f"{period}-01")
            before = first - timedelta(days=1)
            start = before.replace(day=closes) + timedelta(days=1) if closes else first
            end = first.replace(day=closes) if closes else month_end(first)
            _print_dates(session, slug, start, end, institution)


def _print_dates(
    session, slug: str, start: date, end: date, institution: str = "Synthetic Bank"
) -> None:
    session.add(
        StatementCoverageIntervalDB(
            interval_id=f"{slug}-{start}-{end}",
            institution=institution,
            account_slug=slug,
            start_date=start,
            end_date=end,
            evidence_basis="printed_statement_period",
            imported_at=STAMP,
        )
    )


def _enter(db: Path, slug: str, *days: date) -> list[str]:
    """One purchase on each day, filed under the account."""
    ids = [_insert_transaction(db, f"{slug}-{day}", day, "-20", "SHOP", "Other") for day in days]
    with session_scope(db) as session:
        session.query(TransactionDB).filter(TransactionDB.txn_id.in_(ids)).update(
            {"account": slug, "institution": "Synthetic Bank"}
        )
    return ids


def _close(db: Path, slug: str, on: date | None = None) -> None:
    with session_scope(db) as session:
        session.add(
            AccountLifecycleDB(
                account_id=lifecycle_account_ids({}, slug, "Synthetic Bank")[0],
                status="closed",
                closed_on=on,
                created_at=STAMP,
                updated_at=STAMP,
            )
        )


def _months(first: int, last: int, year: int = 2026) -> list[str]:
    return [f"{year}-{month:02d}" for month in range(first, last + 1)]


def _month(year: int, month: int) -> tuple[date, date]:
    return date(year, month, 1), month_end(date(year, month, 1))


def _settle(db: Path, period: tuple[date, date], *, today: date = TODAY):
    return period_settlement(db, *period, review_db=db, today=today)


def _gaps(result) -> list[tuple[str, str]]:
    return [(gap.account_slug, gap.period) for gap in result.missing]


@pytest.fixture
def ledger(db: Path) -> Path:
    """A chequing account whose printed statements cover April to September 2026."""
    _cover(db, "chequing", *_months(4, 9), closes=0)
    _enter(db, "chequing", *(date(2026, month, 5) for month in range(4, 10)))
    return db


# --- what covers a period ---------------------------------------------------


def test_a_covered_period_with_nothing_waiting_is_settled(ledger: Path) -> None:
    result = _settle(ledger, SUMMER)
    assert result.settled
    assert result.missing == () and result.unverified is None and result.waiting_groups == 0


def test_a_card_that_closes_mid_month_leaves_the_rest_of_the_month_open(db: Path) -> None:
    """A statement ending November 12 is filed under November and covers 12 days of it."""
    _cover(db, "card", *_months(6, 11), closes=12)
    _enter(db, "card", date(2026, 11, 5))
    november = _month(2026, 11)
    result = _settle(db, november, today=date(2026, 12, 25))
    assert not result.settled and result.missing == ()
    assert result.unverified == "next_statement"
    # The days it does cover are settled, and the next statement settles the rest.
    assert _settle(db, (date(2026, 11, 1), date(2026, 11, 12)), today=date(2026, 12, 25)).settled
    _cover(db, "card", "2026-12", closes=12)
    assert _settle(db, november, today=date(2026, 12, 25)).settled


def test_a_missing_mid_month_statement_belongs_to_both_months_it_covers(db: Path) -> None:
    _cover(db, "card", *_months(4, 9), "2026-11", "2026-12", closes=12)
    _enter(db, "card", *(date(2026, month, 5) for month in range(4, 12)))
    for month in (9, 10):
        result = _settle(db, _month(2026, month))
        assert _gaps(result) == [("card", "2026-10")]
        assert (result.missing[0].start, result.missing[0].end) == (
            date(2026, 9, 13),
            date(2026, 10, 12),
        )
    assert _settle(db, _month(2026, 8)).settled
    assert _settle(db, (date(2026, 10, 13), date(2026, 11, 30))).settled


def test_a_month_label_alone_never_settles_its_own_month(db: Path) -> None:
    """The label says which month a statement ends in, not on which day."""
    _cover(db, "chequing", *_months(4, 9))
    _enter(db, "chequing", date(2026, 8, 5), date(2026, 9, 5))
    assert _settle(db, _month(2026, 8)).settled  # September's statement begins where it ended
    result = _settle(db, SEPTEMBER, today=date(2026, 10, 20))
    assert not result.settled and result.missing == () and result.unverified == "month_only"
    _cover(db, "chequing", "2026-10")
    assert _settle(db, SEPTEMBER, today=date(2026, 11, 20)).settled


def test_a_month_label_before_a_missing_statement_is_open_too(db: Path) -> None:
    _cover(db, "card", *_months(4, 9), "2026-11", "2026-12")
    _enter(db, "card", date(2026, 9, 5), date(2026, 10, 5))
    assert _settle(db, SEPTEMBER).unverified == "month_only"
    assert _gaps(_settle(db, _month(2026, 10))) == [("card", "2026-10")]


def test_printed_dates_that_leave_days_out_are_open(db: Path) -> None:
    with session_scope(db) as session:
        _print_dates(session, "card", date(2026, 8, 1), date(2026, 8, 31))
        _print_dates(session, "card", date(2026, 9, 4), date(2026, 9, 30))
    _enter(db, "card", date(2026, 8, 5), date(2026, 9, 5))
    assert _settle(db, _month(2026, 8)).settled
    result = _settle(db, SEPTEMBER)
    assert result.unverified == "uncovered" and not result.missing


def test_two_statements_in_one_month_cover_it_together(db: Path) -> None:
    with session_scope(db) as session:
        _print_dates(session, "card", date(2026, 9, 1), date(2026, 9, 15))
        _print_dates(session, "card", date(2026, 9, 10), date(2026, 9, 30))
    _enter(db, "card", date(2026, 9, 5))
    assert _settle(db, SEPTEMBER).settled


def test_dates_nobody_printed_are_not_dates(ledger: Path) -> None:
    with session_scope(ledger) as session:
        session.query(StatementCoverageIntervalDB).update({"evidence_basis": "guessed"})
    assert _settle(ledger, SEPTEMBER, today=date(2026, 10, 20)).unverified == "month_only"


def test_a_statement_that_could_not_be_read_covers_nothing(ledger: Path) -> None:
    _cover(ledger, "card", *_months(4, 9))
    with session_scope(ledger) as session:
        session.query(StatementCoverageDB).filter_by(account_slug="card", period="2026-07").update(
            {"row_count": 0, "skipped_reason": "statement_validation_failed"}
        )
    assert _gaps(_settle(ledger, _month(2026, 7))) == [("card", "2026-07")]


@pytest.mark.parametrize("closes", [0, None])
def test_leap_day_and_the_turn_of_the_year(db: Path, closes: int | None) -> None:
    months = [*_months(10, 12, 2027), *_months(1, 4, 2028)]
    _cover(db, "chequing", *months, closes=closes)
    _enter(db, "chequing", date(2027, 12, 31), date(2028, 1, 1), date(2028, 2, 29))
    today = date(2028, 5, 20)
    assert _settle(db, _month(2028, 2), today=today).settled
    assert _settle(db, (date(2027, 12, 1), date(2028, 2, 29)), today=today).settled
    with session_scope(db) as session:
        for table in (StatementCoverageDB, StatementCoverageIntervalDB):
            column = table.period if table is StatementCoverageDB else table.end_date
            value = "2028-02" if table is StatementCoverageDB else date(2028, 2, 29)
            session.query(table).filter(column == value).delete()
    result = _settle(db, (date(2028, 2, 29), date(2028, 2, 29)), today=today)
    assert _gaps(result) == [("chequing", "2028-02")]


# --- missing, and what only looks like it -----------------------------------


def test_a_month_the_account_skipped_is_named_by_account(ledger: Path) -> None:
    _cover(ledger, "card", *_months(4, 7), "2026-09", institution="Synthetic Card", closes=0)
    result = _settle(ledger, SUMMER)
    assert not result.settled
    assert [(gap.account_slug, gap.institution, gap.period) for gap in result.missing] == [
        ("card", "Synthetic Card", "2026-08")
    ]
    # The gap belongs to August. September alone is still settled.
    assert _settle(ledger, SEPTEMBER).settled


def test_a_statement_in_delivery_is_not_missing_yet(db: Path) -> None:
    """On December 1 November's statement may still arrive. On the 6th it is missing."""
    _cover(db, "chequing", *_months(5, 10), closes=0)
    _enter(db, "chequing", date(2026, 11, 5))
    for day in (1, 5):
        result = _settle(db, _month(2026, 11), today=date(2026, 12, day))
        assert result.missing == () and result.unverified == "in_delivery" and not result.settled
    assert _gaps(_settle(db, _month(2026, 11), today=date(2026, 12, 6))) == [
        ("chequing", "2026-11")
    ]
    # October's gap is out of its grace while November's is still inside it.
    result = _settle(db, (date(2026, 11, 1), date(2026, 12, 31)), today=date(2027, 1, 2))
    assert _gaps(result) == [("chequing", "2026-11")] and result.unverified == "in_delivery"


def test_a_month_that_is_not_over_is_open_but_misses_nothing(db: Path) -> None:
    _cover(db, "chequing", *_months(4, 8), closes=0)
    _enter(db, "chequing", date(2026, 9, 5))
    result = _settle(db, SEPTEMBER, today=date(2026, 9, 30))
    assert result.missing == () and result.unverified == "running" and not result.settled
    # An earlier gap in the same period still counts.
    _cover(db, "card", *_months(4, 7), "2026-09", closes=0)
    result = _settle(db, SUMMER, today=date(2026, 9, 20))
    assert _gaps(result) == [("card", "2026-08")]


def test_a_two_month_account_is_not_missing_the_months_between(db: Path) -> None:
    _cover(db, "utility", "2026-01", "2026-03", "2026-05", "2026-07", "2026-09", "2026-11")
    _enter(db, "utility", date(2026, 7, 5))
    assert _settle(db, SUMMER).settled


def test_a_two_month_statement_that_is_missing_takes_both_months(db: Path) -> None:
    kept = ("2025-09", "2025-11", "2026-01", "2026-03", "2026-05", "2026-09", "2026-11")
    _cover(db, "utility", *kept)
    _enter(db, "utility", *(date(2026, month, 5) for month in range(5, 10)))
    for month in (6, 7):
        assert _gaps(_settle(db, _month(2026, month))) == [("utility", "2026-07")]
    assert _settle(db, _month(2026, 5)).unverified == "month_only"
    assert _settle(db, (date(2026, 8, 1), date(2026, 9, 30))).settled


def test_an_account_without_a_rhythm_can_not_rule_out_a_gap(ledger: Path) -> None:
    irregular = ("2026-01", "2026-02", "2026-04", "2026-05", "2026-08", "2026-09", "2026-11")
    _cover(ledger, "card", *irregular)
    result = _settle(ledger, SUMMER)
    assert result.missing == () and result.unverified == "irregular"
    assert _settle(ledger, _month(2026, 4)).settled  # two statements in a row still join


def test_a_short_history_cannot_rule_out_a_later_gap(ledger: Path) -> None:
    _cover(ledger, "new-card", "2026-07", closes=0)
    result = _settle(ledger, SUMMER)
    assert not result.settled
    assert result.missing == () and result.unverified == "short_history"
    assert _settle(ledger, _month(2026, 7)).settled


def test_waiting_never_settles_a_known_gap(db: Path) -> None:
    """Long silence is a doubt of its own. Only the owner can say an account is closed."""
    _cover(db, "chequing", *_months(1, 7), closes=0)
    _enter(db, "chequing", date(2026, 8, 5))
    august = _month(2026, 8)
    for today in (date(2026, 9, 10), date(2026, 10, 10)):
        assert _gaps(_settle(db, august, today=today)) == [("chequing", "2026-08")]
    for today in (date(2026, 11, 10), date(2026, 12, 10), date(2029, 1, 1)):
        result = _settle(db, august, today=today)
        assert result.missing == () and result.unverified == "dormant" and not result.settled


def test_only_a_recorded_closure_expects_nothing(ledger: Path) -> None:
    _cover(ledger, "old-card", *_months(1, 4), closes=0)
    _enter(ledger, "old-card", date(2026, 3, 5))
    assert _settle(ledger, SEPTEMBER).unverified == "dormant"
    _close(ledger, "old-card")
    assert _settle(ledger, SEPTEMBER).settled
    assert _settle(ledger, SEPTEMBER, today=date(2026, 10, 1)).settled


def test_a_closure_covers_nothing_before_it(ledger: Path) -> None:
    _cover(ledger, "old-card", *_months(1, 4), closes=0)
    _enter(ledger, "old-card", date(2026, 3, 5))
    _close(ledger, "old-card", on=date(2026, 6, 10))
    assert _settle(ledger, _month(2026, 5)).unverified == "uncovered"
    assert _settle(ledger, _month(2026, 6)).unverified == "uncovered"
    assert _settle(ledger, _month(2026, 7)).settled


def test_an_entry_after_the_last_statement_outweighs_a_closure(ledger: Path) -> None:
    _cover(ledger, "old-card", *_months(1, 4), closes=0)
    _enter(ledger, "old-card", date(2026, 9, 9))
    _close(ledger, "old-card")
    assert _settle(ledger, SEPTEMBER).unverified == "uncovered"
    assert _settle(ledger, _month(2026, 7)).unverified == "uncovered"


# --- accounts and periods without a record ----------------------------------


@pytest.mark.parametrize(
    "period",
    [(date(2020, 1, 1), date(2020, 12, 31)), _month(2026, 3), (date(2026, 9, 6), SEPTEMBER[1])],
)
def test_a_period_without_entries_is_never_settled(ledger: Path, period) -> None:
    result = _settle(ledger, period)
    assert result.unverified == "no_entries" and not result.settled and not result.missing


def test_a_ledger_without_anything_is_not_settled(db: Path) -> None:
    assert _settle(db, SEPTEMBER).unverified == "no_entries"


def test_months_before_the_first_statement_need_an_entry_to_matter(ledger: Path) -> None:
    _cover(ledger, "new-card", "2026-09", closes=0)
    assert _settle(ledger, SUMMER).settled
    _enter(ledger, "new-card", date(2026, 9, 5))
    assert _settle(ledger, SUMMER).unverified == "before_first"
    assert _settle(ledger, SEPTEMBER).settled
    # What it held in August is unknown once it is known to exist by then.
    _enter(ledger, "new-card", date(2026, 7, 5))
    assert _settle(ledger, _month(2026, 8)).unverified == "before_first"
    assert _settle(ledger, _month(2026, 6)).settled


def test_no_statement_records_is_unverified_and_never_settled(db: Path) -> None:
    _enter(db, "csv", date(2026, 9, 4))
    result = _settle(db, SEPTEMBER)
    assert not result.settled
    assert result.unverified == "no_records"


def test_an_account_fed_only_by_csv_is_open_in_a_quiet_month_too(ledger: Path) -> None:
    _enter(ledger, "csv", date(2026, 7, 4), date(2026, 9, 4))
    for month in (7, 8, 9):
        assert _settle(ledger, _month(2026, month)).unverified == "no_records"
    # It isn't known to exist before its first entry.
    assert _settle(ledger, _month(2026, 6)).settled
    _close(ledger, "csv")
    assert _settle(ledger, SEPTEMBER).unverified == "no_records"


def test_a_closed_account_without_statements_stops_mattering(ledger: Path) -> None:
    _enter(ledger, "csv", date(2026, 5, 4))
    assert _settle(ledger, SEPTEMBER).unverified == "no_records"
    _close(ledger, "csv")
    assert _settle(ledger, SEPTEMBER).settled
    assert _settle(ledger, _month(2026, 5)).unverified == "no_records"


def test_a_review_queue_that_cannot_be_read_holds_the_answer_open(ledger: Path) -> None:
    ledger.chmod(0o444)
    result = _settle(ledger, SEPTEMBER)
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


def test_only_reviews_that_touch_the_period_hold_it_open(ledger: Path) -> None:
    db = ledger
    ids = _enter(db, "chequing", date(2026, 7, 4))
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
