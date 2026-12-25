"""Whether a period's answer may be shown as settled.

The dashboard gives an answer its full weight only when nothing known can still
change it. Four things can: an undecided review group whose entries fall in the
period, a statement an account's own cadence expected and that was not imported,
an absence of statement records that leaves the second question open, and a last
month that isn't over.

This withholds emphasis; it never asserts that an institution issued a statement
and never claims real-world completeness. ``ledger.coverage`` stays the authority
on trailing silence: accounts it calls dormant expect nothing here either, and
cadence, lifecycle and population come from the same two modules. One question is
wider on purpose. Coverage reports only trailing gaps, because an interior gap on
an irregular account is not evidence of a missing statement. A finished period is
interior by nature, so a skipped month counts here when most of that account's
own intervals agree on the cadence it broke.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from itertools import pairwise
from pathlib import Path
from typing import Literal

from ledger.analysis.statement_cadence import (
    GAP_DORMANT,
    Cadence,
    classify_gap,
    estimate_cadence,
    gap_evaluation_date,
    month_index,
    period_at,
)
from ledger.analysis.statement_population import CoveragePopulation, gather_coverage_population
from ledger.import_review import pending_reviews_touching
from ledger.query import LedgerQueryService
from ledger.storage.database import TransactionDB

# Above this share of matching intervals an account keeps to its cadence, so a
# month it skipped is a break in the record rather than an irregular habit.
STEADY_CADENCE = 0.5

Unverified = Literal["review_unreadable", "no_records", "running", "short_history"]


@dataclass(frozen=True)
class MissingStatement:
    account_slug: str
    institution: str
    period: str


@dataclass(frozen=True)
class PeriodSettlement:
    """What can still change a period's answer, and nothing about its amount."""

    waiting_groups: int
    missing: tuple[MissingStatement, ...]
    # Why a missing statement cannot be ruled out, when none can be named.
    unverified: Unverified | None

    @property
    def settled(self) -> bool:
        return not (self.waiting_groups or self.missing or self.unverified)


def _expected_and_absent(
    covered: tuple[str, ...],
    cadence: Cadence,
    *,
    last_month: int,
    dormant: bool,
) -> set[int]:
    """Months this account's cadence expected, up to ``last_month``, without a statement."""
    step = cadence.months
    if step is None:
        return set()
    months = [month_index(period) for period in covered]
    absent: set[int] = set()
    if cadence.confidence > STEADY_CADENCE:
        for earlier, later in pairwise(months):
            absent.update(range(earlier + step, later, step))
    if not dormant:
        absent.update(range(months[-1] + step, last_month + 1, step))
    return absent


def _account_gaps(
    population: CoveragePopulation, first: int, last: int, today: date
) -> tuple[tuple[MissingStatement, ...], bool]:
    missing: list[MissingStatement] = []
    short_history = False
    for slug in population.slugs():
        covered = population.periods[slug]
        cadence = estimate_cadence(covered)
        assessment = classify_gap(
            last_covered=covered[-1],
            cadence=cadence,
            today=today,
            lifecycle_status=population.status(slug),
        )
        dormant = assessment.classification == GAP_DORMANT
        if cadence.months is None and not dormant:
            window = set(range(max(first, month_index(covered[0])), last + 1))
            short_history |= bool(window - {month_index(period) for period in covered})
            continue
        missing.extend(
            MissingStatement(slug, population.institutions.get(slug, ""), period_at(month))
            for month in sorted(
                _expected_and_absent(covered, cadence, last_month=last, dormant=dormant)
            )
            if first <= month <= last
        )
    return tuple(sorted(missing, key=lambda gap: (gap.period, gap.account_slug))), short_history


def period_settlement(
    db_path: Path,
    start_date: date,
    end_date: date,
    *,
    review_db: Path | None = None,
    today: date | None = None,
) -> PeriodSettlement:
    """Judge one period. Reads only; the caller's database keeps its schema."""
    first = month_index(f"{start_date:%Y-%m}")
    last = month_index(f"{end_date:%Y-%m}")
    with LedgerQueryService(Path(db_path))._open_session() as session:
        population = gather_coverage_population(session)
        accounts = {
            str(account)
            for (account,) in session.query(TransactionDB.account)
            .filter(TransactionDB.posting_date >= start_date)
            .filter(TransactionDB.posting_date <= end_date)
            .distinct()
        }
    today = today or gap_evaluation_date()
    # A month that isn't over has no statement to miss. It is open for that reason.
    last_closed = month_index(f"{today:%Y-%m}") - 1
    missing, short_history = _account_gaps(population, first, min(last, last_closed), today)
    waiting_groups = 0
    unverified: Unverified | None = None
    try:
        waiting_groups = pending_reviews_touching(review_db or db_path, start_date, end_date)
    except PermissionError:
        # The review reader refuses a file that isn't owner-only. Its refusal stands,
        # and an unread queue is one more thing that can change the answer.
        unverified = "review_unreadable"
    if unverified:
        pass
    elif not population.periods or accounts - set(population.periods):
        unverified = "no_records"
    elif last > last_closed:
        unverified = "running"
    elif short_history:
        unverified = "short_history"
    return PeriodSettlement(
        waiting_groups=waiting_groups,
        missing=missing,
        unverified=unverified,
    )


__all__ = ["MissingStatement", "PeriodSettlement", "period_settlement"]
