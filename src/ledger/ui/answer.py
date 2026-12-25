"""The answer band and its tables: exact amounts in, plain HTML out.

Nothing here adds up money that a reporting service didn't return. Amounts stay
Decimal until they are written, to the cent.
"""

from __future__ import annotations

import calendar
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import Decimal
from html import escape
from typing import Literal

from ledger.reporting.settlement import PeriodSettlement, Unverified
from ledger.utils.dates import month_end, next_month_start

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


Unit = Literal["month", "quarter", "year"]


@dataclass(frozen=True)
class Split:
    """A period cut into the parts a table can show, and what one part is."""

    unit: Unit
    spans: tuple[Span, ...]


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


def period_text(start: date, end: date) -> str:
    """What a relative choice like This Month stands for: whole months by name, or the dates."""
    if start.day != 1 or end != month_end(end):
        return dates(start, end)
    first, last = calendar.month_name[start.month], calendar.month_name[end.month]
    if (start.year, start.month) == (end.year, end.month):
        return f"{last} {end.year}"
    return f"{first if start.year == end.year else f'{first} {start.year}'} to {last} {end.year}"


def period_name(start: date, end: date) -> str:
    """The period in a word or two, for a label that sits near its exact dates."""
    if (start.year, start.month) == (end.year, end.month):
        return calendar.month_name[start.month]
    return "this period"


def month_name(period: str) -> str:
    year, month = period.split("-")
    return f"{calendar.month_name[int(month)]} {year}"


def month_spans(start: date, end: date) -> list[Span]:
    spans = []
    several_years = start.year != end.year
    first = start
    while first <= end:
        last = min(next_month_start(first) - timedelta(days=1), end)
        whole = first.day == 1 and (last + timedelta(days=1)).day == 1
        name = calendar.month_name[first.month]
        if not whole:
            name = f"{name} {first.day} to {last.day}" if first != last else f"{name} {first.day}"
        if several_years:
            name = f"{name} {first.year}" if whole else f"{name}, {first.year}"
        spans.append(Span(name, first, last))
        first = last + timedelta(days=1)
    return spans


def split_period(start: date, end: date) -> Split:
    """Months while they fit side by side, then quarters, then years."""
    months = month_spans(start, end)
    if len(months) <= MAX_COLUMNS:
        return Split("month", tuple(months))
    units: tuple[tuple[int, Unit], ...] = ((3, "quarter"), (12, "year"))
    for size, unit in units:
        groups: dict[tuple[int, int], list[Span]] = {}
        for span in months:
            groups.setdefault((span.start.year, (span.start.month - 1) // size), []).append(span)
        if len(groups) <= MAX_COLUMNS or unit == "year":
            break
    several_years = start.year != end.year
    spans = []
    for (year, _index), members in groups.items():
        first, last = members[0].start, members[-1].end
        if unit == "year":
            label = str(year)
        else:
            label = f"{calendar.month_abbr[first.month]} to {calendar.month_abbr[last.month]}"
            label = label if first.month != last.month else calendar.month_name[first.month]
            label = f"{label} {year}" if several_years else label
        spans.append(Span(label, first, last))
    return Split(unit, tuple(spans))


NO_ENTRIES = "No entries in this period."
# One sentence for each reason the statements can't be shown to cover a period.
_UNVERIFIED: dict[Unverified, str] = {
    "review_unreadable": "Ledger can\u2019t read the review queue of this database.",
    "no_records": "one account has no statement on record, so a missing one can\u2019t be ruled out.",
    "running": "the last month isn\u2019t over, and its statements are still to come.",
    "before_first": "this period starts before the first statement of one account.",
    "dormant": "one account has had no statement for a long time, and isn\u2019t recorded as closed.",
    "irregular": "one account\u2019s statements keep no steady rhythm, so a gap can\u2019t be judged.",
    "short_history": "one account has too few statements to tell if a later one is missing.",
    "uncovered": "one account has days in this period that no statement covers.",
    "in_delivery": "one account\u2019s statement may still be on its way.",
    "next_statement": "some of these days belong on one account\u2019s next statement.",
    "month_only": (
        "one account\u2019s statements are known by month only, "
        "so the last one may end before this period does."
    ),
}


def open_reason(settlement: PeriodSettlement) -> str | None:
    """Why an amount isn't settled, in one sentence, when it can still be shown."""
    groups = settlement.waiting_groups
    if groups:
        noun, verb = ("group", "waits") if groups == 1 else ("groups", "wait")
        return f"Not settled: {groups}{NBSP}{noun} of entries {verb} for your review, and can change it."
    if settlement.unverified is None:
        return None
    if settlement.unverified == "no_entries":
        return NO_ENTRIES
    return f"Not settled: {_UNVERIFIED[settlement.unverified]}"


_NO_NAME = "one account"


def _institution(name: str) -> str:
    """Statements are filed under lower-case names. ``rbc`` reads as RBC, ``harbour`` as Harbour."""
    if not name:
        return _NO_NAME
    if not name.islower():
        return name
    return name.upper() if len(name) <= 4 else name.replace("_", " ").title()


def missing_sentence(settlement: PeriodSettlement, end: date) -> str:
    """Name the account and month Ledger holds no statement for, or count them."""
    gaps = settlement.missing
    accounts = {gap.account_slug for gap in gaps}
    names = {_institution(gap.institution) for gap in gaps}
    name = names.pop() if len(names) == 1 else ""
    if len(gaps) == 1:
        # A card's statement for the month after can hold this period's last days.
        later = gaps[0].period > f"{end:%Y-%m}"
        why = ", and it holds the end of this period" if later else ""
        return f"Ledger has no {month_name(gaps[0].period)} statement for {name}{why}. No total."
    if len(accounts) == 1:
        return f"Ledger is missing {len(gaps)} statements for {name}. No total."
    where = f" at {name}" if name and name != _NO_NAME else ""
    return (
        f"Ledger is missing statements for {len(accounts)} accounts{where} "
        "in this period. No total."
    )


def add_up(parts: Iterable[Decimal], total: Decimal) -> None:
    """Refuse to draw parts that don't make the total they stand beside.

    A refund is matched to the entries it pays back and never exceeds one, so no
    category and no month can cost less than nothing and be left out of a sum.
    """
    cent = Decimal("0.01")
    if sum(parts, Decimal(0)).quantize(cent) != total.quantize(cent):
        raise ValueError("The parts of this answer do not add up to its total.")


def _working(rows: Sequence[tuple[Decimal | None, str]]) -> str:
    return "".join(
        f"<li><span>{'' if value is None else amount(value)}</span><span>{escape(label)}</span></li>"
        for value, label in rows
    )


def _ems(text: str) -> float:
    """About how wide an amount is set, in ems: its marks take half the room of a digit."""
    return sum(0.28 if character in ",." else 0.56 for character in text)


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
    room = ""
    if answer is None:
        right = f'<div class="then level"><p class="title">{escape(says)}</p></div>'
    else:
        add_up((value for value, _label in rows if value is not None), answer)
        figure = amount(answer, symbol="$")
        room = f' style="--wide:{_ems(figure):.2f}"'
        tag = "p" if not settled else 'p class="note"'
        right = (
            (
                '<span class="is" aria-hidden="true">='
                '<span class="half"><span>=</span></span></span>'
                if settled
                else ""
            )
            + f'<p class="big">{figure}</p>'
            + f'<div class="then"><{tag}>{escape(says)}</p></div>'
        )
    state = "settled" if settled and answer is not None else "open"
    return (
        f'<section class="sum-band {state}" aria-label="{escape(label, quote=True)}"{room}>'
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


def plain_head(name: str, value: str) -> str:
    return (
        f'<div class="table-head plain"><span>{escape(name)}</span>'
        f'<span class="n">{escape(value)}</span></div>'
    )


def amounts_plain(name: str, value: str) -> str:
    return (
        f'<div class="table-foot thin"><span>{escape(name)}</span>'
        f'<span class="n">{escape(value)}</span></div>'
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
    def _open(labels: Sequence[str], texts: Sequence[str]) -> str:
        """Columns side by side while the widest amount has room, else one under another.

        The widths are pixels at the page's text size, and the classes name how much
        room the row needs. The stylesheet knows how much there is.
        """
        columns = len(labels)
        words = [word for label in labels for word in label.split()]
        widest = max(
            [_ems(text) * 18.5 for text in texts if text[-1:].isdigit()]
            + [len(word) * 7.5 for word in words]
        )
        room = columns * widest + (columns - 1) * 24
        size = " many" if columns > 4 or columns * widest + (columns - 1) * 16 > 346 else ""
        if room > 515:
            size = " many wide"
        if room > 700:
            size = " many wide widest"
        return f'<div class="cells{size}" style="--n:{columns}">'

    def _labels(self) -> list[str]:
        return [
            f"{span.label}, incomplete" if state == INCOMPLETE else span.label
            for span, state in zip(self.spans, self.states, strict=True)
        ]

    def _cells(self, texts: Sequence[str], *, strong: bool = False) -> str:
        labels = self._labels()
        if len(labels) > 1:
            labels.append(self.last)
        cells = [*texts[:-1], f"<b>{texts[-1]}</b>" if strong else texts[-1]]
        return (
            self._open(labels, texts)
            + "".join(
                f'<span class="n"><span class="h">{escape(label)}</span> {cell}</span>'
                for label, cell in zip(labels, cells, strict=True)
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
            f"{self._open(labels, ())}{cells}</div></div>"
        )

    def amounts(self, values: Sequence[Decimal], total: Decimal, *, strong: bool = False) -> str:
        texts = [
            MISSING if state == MISSING else amount(value)
            for state, value in zip(self.states, values, strict=True)
        ]
        if len(texts) > 1:
            texts.append(amount(total) if self.whole else "No total")
        return self._cells(texts, strong=strong and self.settled and self.whole)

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
    "NO_ENTRIES",
    "Months",
    "Span",
    "Split",
    "Unit",
    "add_up",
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
    "month_spans",
    "open_reason",
    "period_name",
    "period_text",
    "plain_head",
    "split_period",
]
