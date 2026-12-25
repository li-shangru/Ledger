"""The answer band and its tables: exact amounts in, plain HTML out.

Nothing here adds up money that a reporting service didn't return. Amounts stay
Decimal until they are written, to the cent.
"""

from __future__ import annotations

import calendar
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import Decimal
from html import escape

from ledger.reporting.settlement import PeriodSettlement
from ledger.utils.dates import next_month_start

NBSP = "\u00a0"
MINUS = "\u2212"
MAX_COLUMNS = 6
# A month with a statement missing: nothing known, or only part of it.
MISSING = "Missing"
INCOMPLETE = "Incomplete"


@dataclass(frozen=True)
class Span:
    label: str
    start: date
    end: date

    def months(self) -> set[str]:
        found = set()
        current = self.start.replace(day=1)
        while current <= self.end:
            found.add(f"{current:%Y-%m}")
            current = next_month_start(current)
        return found


def amount(value: Decimal, *, symbol: str = "") -> str:
    """``-1234.5`` as a typographic minus and ``1,234.50``. The sign stands before the currency."""
    cents = value.quantize(Decimal("0.01"))
    return f"{MINUS if cents < 0 else ''}{symbol}{abs(cents):,.2f}"


def day(value: date, *, year: bool = True) -> str:
    text = f"{calendar.month_name[value.month]}{NBSP}{value.day}"
    return f"{text}, {value.year}" if year else text


def dates(start: date, end: date, *, year: bool = True) -> str:
    """The shortest exact way to say both ends of a period."""
    if not year:
        return dates(start, end).removesuffix(f", {end.year}")
    if start == end:
        return day(start)
    if (start.year, start.month) == (end.year, end.month):
        return f"{day(start, year=False)} to{NBSP}{end.day}, {end.year}"
    return f"{day(start, year=start.year != end.year)} to {day(end)}"


def period_name(start: date, end: date) -> str:
    """The period in a word or two, for a label that sits near its exact dates."""
    if (start.year, start.month) == (end.year, end.month):
        return calendar.month_name[start.month]
    return "this period"


def month_name(period: str) -> str:
    year, month = period.split("-")
    return f"{calendar.month_name[int(month)]} {year}"


def _months(start: date, end: date) -> list[Span]:
    spans = []
    several_years = start.year != end.year
    first = start
    while first <= end:
        last = min(next_month_start(first) - timedelta(days=1), end)
        whole = first.day == 1 and (last + timedelta(days=1)).day == 1
        name = calendar.month_name[first.month]
        if not whole:
            name = f"{name} {first.day} to {last.day}" if first != last else f"{name} {first.day}"
        spans.append(Span(f"{name}, {first.year}" if several_years else name, first, last))
        first = last + timedelta(days=1)
    return spans


def split_period(start: date, end: date) -> list[Span]:
    """Months while they fit side by side, then quarters, then years."""
    months = _months(start, end)
    if len(months) <= MAX_COLUMNS:
        return months
    for size, name in ((3, "quarter"), (12, "year")):
        groups: dict[tuple[int, int], list[Span]] = {}
        for span in months:
            groups.setdefault((span.start.year, (span.start.month - 1) // size), []).append(span)
        if len(groups) <= MAX_COLUMNS or name == "year":
            break
    several_years = start.year != end.year
    spans = []
    for (year, _index), members in groups.items():
        first, last = members[0].start, members[-1].end
        if name == "year":
            label = str(year)
        else:
            label = f"{calendar.month_abbr[first.month]} to {calendar.month_abbr[last.month]}"
            label = label if first.month != last.month else calendar.month_name[first.month]
            label = f"{label} {year}" if several_years else label
        spans.append(Span(label, first, last))
    return spans


def open_reason(settlement: PeriodSettlement) -> str | None:
    """Why an amount isn't settled, in one sentence, when it can still be shown."""
    groups = settlement.waiting_groups
    if groups:
        noun, verb = ("group", "waits") if groups == 1 else ("groups", "wait")
        return f"Not settled: {groups}{NBSP}{noun} of entries {verb} for your review, and can change it."
    if settlement.unverified == "review_unreadable":
        return "Not settled: Ledger can\u2019t read the review queue of this database."
    if settlement.unverified == "no_records":
        return (
            "Not settled: some of these entries have no statement on record, "
            "so a missing one can\u2019t be ruled out."
        )
    if settlement.unverified == "running":
        return "Not settled: the last month isn\u2019t over, and its statements are still to come."
    if settlement.unverified == "short_history":
        return "Not settled: one account has too few statements to tell if a later one is missing."
    return None


def _institution(name: str) -> str:
    """Statements are filed under lower-case names. ``rbc`` reads as RBC, ``harbour`` as Harbour."""
    if not name:
        return "one account"
    if not name.islower():
        return name
    return name.upper() if len(name) <= 4 else name.replace("_", " ").title()


def missing_sentence(settlement: PeriodSettlement) -> str:
    """Name the account and month Ledger holds no statement for."""
    periods = sorted({gap.period for gap in settlement.missing})
    names = sorted({_institution(gap.institution) for gap in settlement.missing})
    if len(periods) == 1 and len(names) == 1:
        return f"Ledger has no {month_name(periods[0])} statement for {names[0]}. No total."
    if len(names) == 1:
        return (
            f"Ledger has no statement for {names[0]} in {len(periods)} of these months. No total."
        )
    return f"Ledger has no statement for {len(names)} accounts in this period. No total."


def _working(rows: Sequence[tuple[Decimal | None, str]]) -> str:
    return "".join(
        f"<li><span>{'' if value is None else amount(value)}</span><span>{escape(label)}</span></li>"
        for value, label in rows
    )


def band(
    rows: Sequence[tuple[Decimal | None, str]],
    *,
    answer: Decimal | None,
    says: str,
    settled: bool,
    label: str,
) -> str:
    """The working on the left, the answer on the right.

    Only a settled answer gets the black, the equals sign and the heavy weight.
    Without an answer the sentence takes its place.
    """
    working = f'<ul class="from">{_working(rows)}</ul>'
    if answer is None:
        right = f'<div class="then level"><p class="title">{escape(says)}</p></div>'
    else:
        tag = "p" if not settled else 'p class="note"'
        right = (
            (
                '<span class="is" aria-hidden="true">='
                '<span class="half"><span>=</span></span></span>'
                if settled
                else ""
            )
            + f'<p class="big">{amount(answer, symbol="$")}</p>'
            + f'<div class="then"><{tag}>{escape(says)}</p></div>'
        )
    state = "settled" if settled and answer is not None else "open"
    return (
        f'<section class="sum-band {state}" aria-label="{escape(label, quote=True)}">'
        f'{working}<div class="far">{right}</div></section>'
    )


def bar(value: Decimal, largest: Decimal) -> str:
    share = max(Decimal(0), value / largest) if largest > 0 else Decimal(0)
    return f'<span class="bar" aria-hidden="true" style="width:{share * 100:.2f}%"></span>'


def bar_and_amount(value: Decimal, largest: Decimal) -> str:
    return (
        f'<div class="bar-row"><span class="track">{bar(value, largest)}</span>'
        f'<span class="n">{amount(value)}</span></div>'
    )


def amounts_head(name: str, value: str) -> str:
    return (
        f'<div class="table-head"><span>{escape(name)}</span><span>Bars from 0</span>'
        f'<span class="n">{escape(value)}</span></div>'
    )


def amounts_plain(name: str, value: Decimal) -> str:
    return (
        f'<div class="table-foot thin"><span>{escape(name)}</span>'
        f'<span class="n">{amount(value)}</span></div>'
    )


def amounts_total(name: str, total: Decimal | None, *, settled: bool) -> str:
    text = "No total" if total is None else amount(total)
    text = f"<b>{text}</b>" if settled and total is not None else text
    return f'<div class="table-foot"><span>{escape(name)}</span><span class="n">{text}</span></div>'


@dataclass(frozen=True)
class Months:
    """One table of amounts by month. ``states`` names the months with a statement missing.

    A month with nothing known says so in place of its amounts. One known in part
    shows what it has under a heading that says it is incomplete. Neither leaves a
    total.
    """

    spans: tuple[Span, ...]
    states: tuple[str | None, ...]
    settled: bool

    @property
    def whole(self) -> bool:
        return not any(self.states)

    @property
    def last(self) -> str:
        words = {2: "Both", 3: "All three", 4: "All four", 5: "All five", 6: "All six"}
        return words.get(len(self.spans), "Total")

    @staticmethod
    def _open(columns: int) -> str:
        return f'<div class="cells{" many" if columns > 4 else ""}" style="--n:{columns}">'

    def _labels(self) -> list[str]:
        return [
            f"{span.label}, incomplete" if state == INCOMPLETE else span.label
            for span, state in zip(self.spans, self.states, strict=True)
        ]

    def _cells(self, texts: Sequence[str]) -> str:
        labels = self._labels()
        if len(labels) > 1:
            labels.append(self.last)
        return (
            self._open(len(labels))
            + "".join(
                f'<span class="n"><span class="h">{escape(label)}</span> {text}</span>'
                for label, text in zip(labels, texts, strict=True)
            )
            + "</div>"
        )

    def head(self) -> str:
        labels = self._labels()
        if len(labels) > 1:
            labels.append(self.last)
        cells = "".join(f'<span class="n">{escape(label)}</span>' for label in labels)
        return (
            '<div class="table-head spans"><span>Category</span>'
            f"{self._open(len(labels))}{cells}</div></div>"
        )

    def amounts(self, values: Sequence[Decimal], total: Decimal, *, strong: bool = False) -> str:
        texts = [
            MISSING if state == MISSING else amount(value)
            for state, value in zip(self.states, values, strict=True)
        ]
        if len(texts) > 1:
            texts.append(amount(total) if self.whole else "No total")
        if strong and self.settled and self.whole:
            texts[-1] = f"<b>{texts[-1]}</b>"
        return self._cells(texts)

    def row(self, values: Sequence[Decimal], total: Decimal, largest: Decimal) -> str:
        under = f'<div class="under">{bar(total, largest)}</div>' if self.whole else ""
        return self.amounts(values, total) + under

    def foot(self, name: str, values: Sequence[Decimal], total: Decimal) -> str:
        return (
            f'<div class="table-foot spans"><span>{escape(name)}</span>'
            f"{self.amounts(values, total, strong=True)}</div>"
        )


def facts(*pairs: tuple[str, str]) -> str:
    return (
        '<dl class="facts">'
        + "".join(
            f"<div><dt>{escape(term)}</dt><dd>{escape(value)}</dd></div>" for term, value in pairs
        )
        + "</dl>"
    )


__all__ = [
    "INCOMPLETE",
    "MINUS",
    "MISSING",
    "NBSP",
    "Months",
    "Span",
    "amount",
    "amounts_head",
    "amounts_plain",
    "amounts_total",
    "band",
    "bar_and_amount",
    "dates",
    "day",
    "facts",
    "missing_sentence",
    "month_name",
    "open_reason",
    "period_name",
    "split_period",
]
