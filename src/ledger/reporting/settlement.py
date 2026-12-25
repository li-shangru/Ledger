"""Whether a period's answer may be shown as settled.

The dashboard gives an answer its full weight only when nothing known can still
change it. That takes entries in the period, no undecided review group among them,
and, for every account that matters to the period, statements that are shown to
cover each of its days. Anything short of that leaves the amount unverified, with
the reason. A statement known to be missing takes the total away.

What a statement shows depends on what was recorded for it. Printed start and end
dates show exactly those days. A month label alone names the month a statement ends
in, on a day nobody recorded: a card that closes on November 12 is filed under
November, and November 13 to 30 stand on the December statement. So a label shows
its own month only once the next statement in the account's cadence is here too,
because statements follow one another without a break. The newest label therefore
never settles its own month, whatever day the account really closes on.

An account matters from its first covered day on. It also matters before that day,
and without any statement at all, as soon as it has entries in or before the period:
those entries show it existed, and nothing shows what else it held. Only a closure
the owner recorded ends that. Long silence does not, because a missing statement
and a quiet account look the same from here.

This withholds emphasis; it never asserts that an institution issued a statement
and never claims real-world completeness. Cadence, delivery grace, dormancy and
lifecycle come from the modules behind ``ledger.coverage``. One question is wider on
purpose. Coverage reports only trailing gaps, because an interior gap on an
irregular account is not evidence of a missing statement. A finished period is
interior by nature, so a skipped statement is called missing here when most of that
account's own intervals agree on the cadence it broke, and unverified when they
don't.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from datetime import date, timedelta
from pathlib import Path
from typing import Literal, get_args

from sqlalchemy import func
from sqlalchemy.orm import Session

from ledger.analysis.statement_cadence import (
    GAP_DORMANT,
    Cadence,
    classify_gap,
    estimate_cadence,
    gap_evaluation_date,
    month_index,
    period_at,
)
from ledger.analysis.statement_population import (
    CoveragePopulation,
    gather_coverage_population,
    lifecycle_status,
)
from ledger.core.account_identity import lifecycle_account_ids
from ledger.import_review import pending_reviews_touching
from ledger.query import LedgerQueryService
from ledger.storage.database import (
    AccountLifecycleDB,
    StatementCoverageDB,
    StatementCoverageIntervalDB,
    TransactionDB,
    TransferDB,
)

# Above this share of matching intervals an account keeps to its cadence, so a
# statement it skipped is a break in the record rather than an irregular habit.
STEADY_CADENCE = 0.5

# A statement filed under one of these was seen but never read.
_UNREAD_STATEMENTS = ("parser_exception", "statement_validation_failed")
_ONE_DAY = timedelta(days=1)

# Why a period can't be verified, the reason to say first standing first.
Unverified = Literal[
    "review_unreadable",
    "no_entries",
    "no_records",
    "running",
    "before_first",
    "dormant",
    "irregular",
    "short_history",
    "uncovered",
    "in_delivery",
    "next_statement",
    "month_only",
]


@dataclass(frozen=True)
class MissingStatement:
    """One statement an account's cadence expected, and the days it leaves unknown.

    ``period`` is the month that statement would end in, as Ledger files it. The days
    can reach into the months around it.
    """

    account_slug: str
    institution: str
    period: str
    start: date
    end: date


@dataclass(frozen=True)
class PeriodSettlement:
    """What can still change a period's answer, and nothing about its amount."""

    waiting_groups: int
    missing: tuple[MissingStatement, ...]
    # Why the statements can't be shown to cover the period, when that is so.
    unverified: Unverified | None

    @property
    def settled(self) -> bool:
        return not (self.waiting_groups or self.missing or self.unverified)


@dataclass(frozen=True)
class _Statement:
    """``label`` is the month index it ends in; without printed dates that is all."""

    label: int
    start: date | None = None
    end: date | None = None


@dataclass(frozen=True)
class _Hole:
    """Days no statement is shown to cover: a missing statement's label, or a doubt."""

    start: date
    end: date
    why: int | Unverified


@dataclass(frozen=True)
class _Account:
    slug: str
    institution: str
    statements: tuple[_Statement, ...]
    # Transfers included, whatever the period.
    first_entry: date | None
    last_entry: date | None
    closed: bool
    closed_on: date | None


def _first_day(month: int) -> date:
    return date(month // 12, month % 12 + 1, 1)


def _last_day(month: int) -> date:
    return _first_day(month + 1) - _ONE_DAY


def _expected_end(before: _Statement, month: int) -> date:
    """The day a statement for ``month`` ends if the account keeps its closing day."""
    last = _last_day(month)
    if before.end is None or before.end == _last_day(before.label):
        return last
    return last.replace(day=min(before.end.day, last.day))


def _statement_holes(
    before: _Statement, labels: Iterable[int], start: date, until: date | None
) -> Iterable[_Hole]:
    """Share out the days from ``start`` among the statements missing after ``before``."""
    expected = list(labels)
    for label in expected:
        end = _expected_end(before, label)
        if until is not None and (label == expected[-1] or end > until):
            end = until
        if start <= end:
            yield _Hole(start, end, label)
            start = end + _ONE_DAY


def _after(statement: _Statement) -> date:
    """The first day that is certainly not on this statement."""
    if statement.end is not None:
        return statement.end + _ONE_DAY
    return _first_day(statement.label + 1)


def _month_doubt(statement: _Statement) -> Iterable[_Hole]:
    """A label's own month, when no next statement shows where it ended."""
    if statement.end is None:
        yield _Hole(_first_day(statement.label), _last_day(statement.label), "month_only")


def _steady_step(cadence: Cadence) -> int | None:
    """Months between statements, when the account keeps to them often enough to say."""
    return cadence.months if cadence.confidence > STEADY_CADENCE else None


def _no_step(cadence: Cadence) -> Unverified:
    return "short_history" if cadence.months is None else "irregular"


def _between(before: _Statement, after: _Statement, cadence: Cadence) -> Iterable[_Hole]:
    """The days between two statements that no statement is shown to cover."""
    start = _after(before)
    until = after.start - _ONE_DAY if after.start is not None else None
    if until is not None and start > until:
        return
    dated = before.end is not None and until is not None
    step = _steady_step(cadence)
    apart = after.label - before.label
    if not dated and apart <= (step or 1):
        # Nothing was skipped, so the first statement's own month is covered. Printed
        # dates on the later one can still show days that fell between the two.
        if until is not None:
            yield _Hole(start, until, "uncovered")
        return
    yield from _month_doubt(before)
    if step is not None and apart > step and apart % step == 0:
        labels = range(before.label + step, after.label, step)
        yield from _statement_holes(before, labels, start, until)
        return
    why: Unverified = "uncovered" if dated else _no_step(cadence)
    yield _Hole(start, until or _last_day(after.label - 1), why)


def _trailing(
    account: _Account, last: _Statement, cadence: Cadence, until: date, today: date
) -> Iterable[_Hole]:
    """The days after an account's newest statement, up to ``until``."""
    start = _after(last)
    if account.closed:
        # Nothing is expected after a recorded closure. Entries, or a closing date,
        # later than the last statement show days that no statement here covers.
        known = [day for day in (account.closed_on, account.last_entry) if day is not None]
        if known and max(known) >= start:
            yield _Hole(start, max(known), "uncovered")
        return
    yield from _month_doubt(last)
    if start > until:
        return
    step = _steady_step(cadence)
    if step is None:
        yield _Hole(start, until, _no_step(cadence))
        return
    assessment = classify_gap(
        last_covered=period_at(last.label), cadence=cadence, today=today, lifecycle_status=None
    )
    if assessment.classification == GAP_DORMANT:
        yield _Hole(start, until, "dormant")
        return
    overdue = {month_index(period) for period in assessment.missing_periods}
    this_month = month_index(f"{today:%Y-%m}")
    label = last.label + step
    while start <= until:
        end = _expected_end(last, label)
        why: int | Unverified = "next_statement"
        if label in overdue:
            why = label
        elif label < this_month:
            why = "in_delivery"
        yield _Hole(start, end, why)
        start = end + _ONE_DAY
        label += step


def _holes(account: _Account, start: date, end: date, today: date) -> Iterable[_Hole]:
    """Every stretch of days up to ``end`` that keeps this account from being covered."""
    had_entries = account.first_entry is not None and account.first_entry <= end
    if not account.statements:
        # Without a closing date, a closed account's last entry is the last sign of it.
        known = [day for day in (account.closed_on, account.last_entry) if day is not None]
        over = account.closed and (not known or max(known) < start)
        if not over and (had_entries or account.first_entry is None):
            yield _Hole(start, end, "no_records")
        return
    first = account.statements[0]
    first_day = first.start or _first_day(first.label)
    if had_entries and first_day > start:
        yield _Hole(start, first_day - _ONE_DAY, "before_first")
    cadence = estimate_cadence([period_at(item.label) for item in account.statements])
    newest = first
    for statement in account.statements[1:]:
        if None not in (newest.end, statement.end) and _after(statement) <= _after(newest):
            continue
        yield from _between(newest, statement, cadence)
        newest = statement
    yield from _trailing(account, newest, cadence, end, today)


def _statements(
    session: Session, population: CoveragePopulation
) -> dict[str, tuple[_Statement, ...]]:
    """Each account's statements in order, with printed dates wherever they exist."""
    dated: dict[str, dict[int, list[_Statement]]] = {}
    for slug, start, end in session.query(
        StatementCoverageIntervalDB.account_slug,
        StatementCoverageIntervalDB.start_date,
        StatementCoverageIntervalDB.end_date,
    ).filter(StatementCoverageIntervalDB.evidence_basis == "printed_statement_period"):
        label = month_index(f"{end:%Y-%m}")
        dated.setdefault(str(slug), {}).setdefault(label, []).append(_Statement(label, start, end))
    unread = {
        (str(slug), str(period))
        for slug, period in session.query(
            StatementCoverageDB.account_slug, StatementCoverageDB.period
        )
        .filter(StatementCoverageDB.row_count == 0)
        .filter(StatementCoverageDB.skipped_reason.in_(_UNREAD_STATEMENTS))
    }
    found: dict[str, tuple[_Statement, ...]] = {}
    for slug in population.all_slugs | set(dated):
        with_dates = dated.get(slug, {})
        labels = {
            month_index(period)
            for period in population.periods.get(slug, ())
            if (slug, period) not in unread
        }
        found[slug] = tuple(
            statement
            for label in sorted(labels | set(with_dates))
            for statement in sorted(
                with_dates.get(label, [_Statement(label)]),
                key=lambda item: (item.end or date.min, item.start or date.min),
            )
        )
    return found


def _entry_dates(session: Session) -> dict[str, tuple[str, date, date]]:
    """Institution, first and last entry for each account that has one."""
    found: dict[str, tuple[str, date, date]] = {}
    for table in (TransactionDB, TransferDB):
        for account, institution, first, last in session.query(
            table.account,
            func.min(table.institution),
            func.min(table.posting_date),
            func.max(table.posting_date),
        ).group_by(table.account):
            known = found.get(str(account), (str(institution), first, last))
            found[str(account)] = (known[0], min(known[1], first), max(known[2], last))
    return found


def _closure(
    slug: str,
    institution: str,
    population: CoveragePopulation,
    closed_on: Mapping[str, date | None],
) -> tuple[bool, date | None]:
    status = lifecycle_status(population.lifecycle, population.stored_ids, slug, institution)
    if status != "closed":
        return False, None
    ids = lifecycle_account_ids(population.stored_ids, slug, institution)
    return True, next((closed_on[item] for item in ids if item in closed_on), None)


def _accounts(session: Session) -> list[_Account]:
    """Every account a statement or an entry tells of."""
    population = gather_coverage_population(session)
    statements = _statements(session, population)
    entries = _entry_dates(session)
    closed_on = {
        str(account_id): day
        for account_id, day in session.query(
            AccountLifecycleDB.account_id, AccountLifecycleDB.closed_on
        ).filter(AccountLifecycleDB.status == "closed")
    }
    accounts = []
    for slug in sorted(set(statements) | set(entries)):
        entered_as, first, last = entries.get(slug, ("", None, None))
        institution = population.institutions.get(slug, "") or entered_as
        closed, on = _closure(slug, institution, population, closed_on)
        accounts.append(
            _Account(slug, institution, statements.get(slug, ()), first, last, closed, on)
        )
    return accounts


def period_settlement(
    db_path: Path,
    start_date: date,
    end_date: date,
    *,
    review_db: Path | None = None,
    today: date | None = None,
) -> PeriodSettlement:
    """Judge one period. Reads only; the caller's database keeps its schema."""
    today = today or gap_evaluation_date()
    with LedgerQueryService(Path(db_path))._open_session() as session:
        accounts = _accounts(session)
        has_entries = (
            session.query(TransactionDB.txn_id)
            .filter(TransactionDB.posting_date >= start_date)
            .filter(TransactionDB.posting_date <= end_date)
            .first()
            is not None
        )
    doubts: set[Unverified] = set()
    missing: list[MissingStatement] = []
    for account in accounts:
        for hole in _holes(account, start_date, end_date, today):
            if hole.end < start_date or hole.start > end_date:
                continue
            if isinstance(hole.why, int):
                missing.append(
                    MissingStatement(
                        account.slug,
                        account.institution,
                        period_at(hole.why),
                        hole.start,
                        hole.end,
                    )
                )
            else:
                doubts.add(hole.why)
    if not has_entries:
        doubts.add("no_entries")
    if (end_date.year, end_date.month) >= (today.year, today.month):
        # A month that isn't over has statements still to come.
        doubts.add("running")
    waiting_groups = 0
    try:
        waiting_groups = pending_reviews_touching(review_db or db_path, start_date, end_date)
    except PermissionError:
        # The review reader refuses a file that isn't owner-only. Its refusal stands,
        # and an unread queue is one more thing that can change the answer.
        doubts.add("review_unreadable")
    return PeriodSettlement(
        waiting_groups=waiting_groups,
        missing=tuple(sorted(missing, key=lambda gap: (gap.period, gap.account_slug))),
        unverified=next((reason for reason in get_args(Unverified) if reason in doubts), None),
    )


__all__ = ["MissingStatement", "PeriodSettlement", "Unverified", "period_settlement"]
