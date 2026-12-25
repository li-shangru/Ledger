"""Category and merchant analysis page."""

from __future__ import annotations

from collections.abc import Callable, Iterable, Sequence
from datetime import date
from decimal import Decimal
from pathlib import Path

import pandas as pd
import streamlit as st

from ledger.finance_policy import is_spend_row
from ledger.planning import BudgetService
from ledger.query import LedgerQueryService
from ledger.reporting import ReportSnapshotService
from ledger.reporting.settlement import PeriodSettlement, period_settlement
from ledger.ui import answer, rows, shell
from ledger.ui.cache import cache_database_read
from ledger.ui.components import (
    CURRENCY_FORMAT,
    bar_chart,
    build_hierarchical_spending,
    period_status_strip,
    render_drift_table,
    render_transaction_table,
)
from ledger.ui.context import AppContext
from ledger.ui.navigation import take_brief_context


def positive_true_cost_spending(
    category_details: dict[str, dict[str, Decimal]],
) -> dict[str, Decimal]:
    """Return the per-category true-cost spend, keeping only net-positive categories.

    Matches get_true_cost_by_category (query/exports.py): a fully-offset or net-credit
    category (true_cost <= 0) is not spending and must not appear in the spend picker.
    """
    return {
        category: values["true_cost"]
        for category, values in category_details.items()
        if values["true_cost"] > 0
    }


def _spend_universe_expenses(transactions) -> list:
    """Keep only expense rows that belong to the canonical spend universe.

    The True Cost KPI numerator derives from ``true_cost_by_category`` (the full
    spend universe), so the breakdown/Avg/Top-Merchants that share the KPI row
    must divide and sum over the SAME universe. Otherwise a non-CAD or
    ``exclude_from_spending`` merchant miscategorized into the selected category
    would appear in Top Merchants with a dollar value and inflate the Avg
    denominator while contributing $0 to the True Cost shown directly above.

    Uses ``is_spend_row`` (the in-memory mirror of the SQL spend universe) so
    the page reconciles with the aggregate layer -- mirroring ``_spending_by_dow``.
    """
    return [
        txn
        for txn in transactions
        if txn.amount_signed < 0
        and is_spend_row(
            amount_signed=txn.amount_signed,
            cashflow_type=txn.cashflow_type,
            include_in_cashflow=txn.include_in_cashflow,
            exclude_from_spending=txn.exclude_from_spending,
            currency=txn.currency,
        )
    ]


def _category_members(category: str, ctx: AppContext, known: Iterable[str]) -> list[str]:
    """The categories Overview adds up under this name, the parent's own entries included."""
    parent_of = ctx.category_config.get_category_with_parent
    return sorted(name for name in known if (parent_of(name) or name) == category) or [category]


@cache_database_read
def _cached_details(
    db_path_str: str, start_date: date, end_date: date
) -> dict[str, dict[str, Decimal]]:
    """True cost, gross and offsets by category for one part of the period."""
    return LedgerQueryService(Path(db_path_str)).get_true_cost_category_details(
        start_date, end_date
    )


def _spending_by_dow(transactions) -> pd.DataFrame:
    day_names = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"]
    totals = {day: Decimal("0") for day in day_names}
    for txn in transactions:
        # Match the canonical spend universe (finance_policy.is_spend_row) so the chart
        # never disagrees with the True Cost totals on the same page: expense-side,
        # in cashflow, not excluded from spending, and CAD-only (non-CAD rows are
        # un-FX-converted and must not be summed at par).
        if is_spend_row(
            amount_signed=txn.amount_signed,
            cashflow_type=txn.cashflow_type,
            include_in_cashflow=txn.include_in_cashflow,
            exclude_from_spending=txn.exclude_from_spending,
            currency=txn.currency,
        ):
            totals[day_names[txn.posting_date.weekday()]] += abs(txn.amount_signed)
    return pd.DataFrame(
        {"Day": list(totals.keys()), "Amount": [float(value) for value in totals.values()]}
    )


_ENTRIES = "Entries"
_BY_MONTH = "Month by month"
# Every entry of one name in one period. A cut list would add up to less than its total.
_ALL_ENTRIES = 1_000_000
_STATE = "categories_more"


def _month_states(
    spans: Sequence[answer.Span], amounts: list[Decimal], settlement: PeriodSettlement
) -> tuple[str | None, ...]:
    """A word for each part of the period with a statement missing, or None."""
    states: list[str | None] = []
    for span, amount in zip(spans, amounts, strict=True):
        if not any(gap.start <= span.end and gap.end >= span.start for gap in settlement.missing):
            states.append(None)
        else:
            states.append(answer.INCOMPLETE if amount else answer.MISSING)
    return tuple(states)


def _working(
    spans: Sequence[answer.Span], amounts: list[Decimal], states: tuple[str | None, ...]
) -> list[tuple[Decimal | None, str]]:
    """What the answer is made of: the parts of its period."""
    return [
        (
            None if state == answer.MISSING else amount,
            f"{span.label}: a statement is missing" if state else span.label,
        )
        for span, amount, state in zip(spans, amounts, states, strict=True)
    ]


def _render_band(
    ctx: AppContext,
    frame: shell.Frame,
    settlement: PeriodSettlement,
    *,
    working: list[tuple[Decimal | None, str]],
    total: Decimal,
    name: str,
    counts: str,
) -> None:
    dates = answer.dates(ctx.start_date, ctx.end_date)
    if settlement.missing:
        says = answer.missing_sentence(settlement, ctx.end_date)
    else:
        so_far = "" if settlement.settled else " so far"
        says = f"{name}{so_far}, {dates}. {counts}"
        reason = answer.open_reason(settlement)
        says = f"{says} {reason}" if reason else says
    frame.answer.html(
        answer.band(
            working,
            answer=None if settlement.missing else total,
            says=says,
            settled=settlement.settled,
            label=f"{name}, {dates}",
        )
    )
    if not settlement.settled:
        rows.settling_action(frame.answer, settlement)


def _entries_opener(frame: shell.Frame, settlement: PeriodSettlement, count: int) -> None:
    """The entries behind the answer stand beside it when nothing else needs doing."""
    if settlement.settled and count:
        place = frame.answer.container(key="act", gap=None)
        noun = "entry" if count == 1 else f"{count:,}{answer.NBSP}entries"
        place.button(
            f"Show the {noun}",
            type="tertiary",
            key="show_entries",
            on_click=rows.toggle,
            args=(_STATE, _ENTRIES),
        )


def _settlement(ctx: AppContext) -> PeriodSettlement:
    return period_settlement(ctx.db_path, ctx.start_date, ctx.end_date, review_db=ctx.review_db)


def _select_category(category: str) -> None:
    st.session_state["selected_category"] = category


def _render_months(
    split: answer.Split,
    states: tuple[str | None, ...],
    settlement: PeriodSettlement,
    members: list[tuple[str, list[Decimal], Decimal]],
    total: tuple[str, list[Decimal], Decimal],
) -> None:
    several = len(split.spans) > 1
    months = answer.Months(split.spans, states, settlement.settled)
    largest = max((whole for _name, _values, whole in members), default=Decimal(0))
    if members:
        for index, value in enumerate(total[1]):
            answer.add_up((values[index] for _name, values, _whole in members), value)
        answer.add_up((whole for _name, _values, whole in members), total[2])
    with st.container(key="months", gap=None):
        st.html(f"<h2>By {split.unit if several else 'category'}</h2>")
        if members and months.whole:
            counted = f"{months.last.lower()} {split.unit}s" if several else "the period"
            counted = counted if months.last != "Total" else "the period"
            st.html(f'<p class="note">Bars show the total of {counted}, from 0.</p>')
        with st.container(key="near_months", gap=None):
            st.html(months.head())
            for index, (name, values, whole) in enumerate(members):
                with st.container(key=f"months_{index}", gap=None):
                    if name == total[0]:
                        # The parent's own entries. The page already shows this category.
                        rows.sentences(st, f"{name}, not sorted further")
                    else:
                        st.button(
                            rows.as_text(name),
                            type="tertiary",
                            key=f"member_{index}",
                            on_click=_select_category,
                            args=(name,),
                        )
                    st.html(months.row(values, whole, largest))
            st.html(months.foot(*total))


def _render_every_month(
    ctx: AppContext,
    settlement: PeriodSettlement,
    name: str,
    value_name: str,
    cost: Callable[[answer.Span], Decimal],
    total: Decimal,
) -> None:
    """Each calendar month of the period on a line of its own, however many there are."""
    spans = answer.month_spans(ctx.start_date, ctx.end_date)
    amounts = [cost(span) for span in spans]
    states = _month_states(spans, amounts, settlement)
    if not any(states):
        answer.add_up(amounts, total)
    lines = [answer.plain_head("Month", value_name)]
    for span, amount, state in zip(spans, amounts, states, strict=True):
        label = f"{span.label}, incomplete" if state == answer.INCOMPLETE else span.label
        text = answer.MISSING if state == answer.MISSING else answer.amount(amount)
        lines.append(answer.amounts_plain(label, text))
    lines.append(
        answer.amounts_total(
            name, None if settlement.missing else total, settled=settlement.settled
        )
    )
    st.html("".join(lines))


def _render_entries(transactions: list, counted: list) -> None:
    """The entries behind the answer, then what is filed here and isn't among them."""
    render_table(counted)
    taken = {id(txn) for txn in counted}
    others = [txn for txn in transactions if id(txn) not in taken]
    if others:
        some = "1 more entry is" if len(others) == 1 else f"{len(others):,} more entries are"
        rows.sentences(
            st,
            f"{some} filed here and not among those above: money that came in, "
            "another currency, or an entry left out of spending.",
        )
        render_table(others)


def _render_merchant_table(merchants: dict[str, Decimal]) -> None:
    if not merchants:
        st.caption("No merchants found.")
        return
    st.dataframe(
        pd.DataFrame(
            [
                {"Merchant": name, "Amount": float(amount)}
                for name, amount in sorted(
                    merchants.items(), key=lambda item: item[1], reverse=True
                )
            ]
        ),
        width="stretch",
        hide_index=True,
        column_config={"Amount": st.column_config.NumberColumn("Amount", format=CURRENCY_FORMAT)},
    )


def _render_budget(ctx: AppContext, selected: str) -> None:
    budget_rows = {
        row["category"]: row
        for row in BudgetService(ctx.db_path, prepare_schema=False).budget_variance(
            ctx.start_date, ctx.end_date
        )
    }
    budget = budget_rows.get(selected)
    if budget is None:
        rows.sentences(st, f"No budget is set for {selected} in this period.")
        return
    rows.sentences(
        st,
        f"Budget {answer.amount(budget['budget'], symbol='$')}; "
        f"remaining {answer.amount(budget['variance'], symbol='$')}; status {budget['status']}.",
    )
    st.caption("Actual uses gross ledger.aggregate spending, not the true-cost amount above.")


def _render_changes(ctx: AppContext) -> None:
    drift = _snapshot(ctx).get("payload", {}).get("category_drift", [])
    if drift:
        render_drift_table(drift)
    else:
        st.caption("No category changed against the period before.")


def _snapshot(ctx: AppContext) -> dict:
    return (
        ReportSnapshotService(ctx.db_path).snapshot_for_period(
            ctx.start_date, ctx.end_date, source="streamlit_categories", persist=False
        )
        or {}
    )


def _render_how(ctx: AppContext) -> None:
    rows.sentences(
        st,
        "Each category\u2019s true cost is what was spent on it in the period, less the refunds and "
        "repayments matched to those entries. The average is the amount in the answer divided by "
        "its number of entries. Merchants and days leave refunds out: they add up what was spent.",
    )
    period_status_strip(
        start_date=ctx.start_date,
        end_date=ctx.end_date,
        row_count=_entries_in_period(ctx),
        snapshot=_snapshot(ctx),
        source="Snapshot + live queries",
    )


def _entries_in_period(ctx: AppContext) -> int:
    return int(
        ctx.service.compute_true_cost_kpis(ctx.start_date, ctx.end_date)["transaction_count"]
    )


def _render_rows(
    ctx: AppContext,
    name: str,
    count: int | None,
    sections: dict[str, Callable[[], None]],
    *,
    counted_as: str = rows.COUNTED_COST,
    paid_back: str | None = None,
) -> None:
    """What is counted, what else there is, and the facts. The same for both views."""
    with st.container(key="section_rows", gap=None):
        counted = rows.row(st, "counted", "What is counted")
        rows.sentences(counted, counted_as, rows.COUNTED_CURRENCY)
        rows.opener(counted, _STATE, rows.HOW)
        rows.openers(rows.row(st, "more", f"More on {name}"), _STATE, list(sections))
    rows.opened_section(st, _STATE, sections | {rows.HOW: lambda: _render_how(ctx)})
    entries = f"{_entries_in_period(ctx):,} in the period"
    if count is not None:
        entries = f"{entries}, {count:,} for {name}"
    facts = [("Entries", entries), ("Data through", answer.day(ctx.latest))]
    if paid_back is not None:
        facts.append(("Refunded or paid back", paid_back))
    with st.container(key="section_facts", gap=None):
        st.html(answer.facts(*facts))


_CHANGES = "Changes since the period before"


def _render_nothing(
    ctx: AppContext, frame: shell.Frame, settlement: PeriodSettlement, says: str
) -> None:
    """No spending to answer with. What the period can still be asked stays in reach."""
    if settlement.missing:
        says = answer.missing_sentence(settlement, ctx.end_date)
    elif settlement.unverified == "no_entries":
        says = answer.NO_ENTRIES
    frame.answer.html(answer.band([], answer=None, says=says, settled=False, label="Categories"))
    if settlement.missing:
        rows.settling_action(frame.answer, settlement)
    _render_rows(ctx, "this period", None, {_CHANGES: lambda: _render_changes(ctx)})


def _counts(entries: int, others: int, other: str, average: Decimal) -> str:
    if not entries:
        return "No entries."
    noun = "entry" if entries == 1 else "entries"
    others_noun = (
        other if others == 1 else {"merchant": "merchants", "category": "categories"}[other]
    )
    joined = "from" if other == "merchant" else "in"
    average_text = answer.amount(average, symbol="$")
    return (
        f"{entries:,}{answer.NBSP}{noun} {joined} {others:,}{answer.NBSP}{others_noun}, "
        f"about {average_text} an entry."
    )


def _render_category(ctx: AppContext, subject: str | None = None) -> None:
    frame = shell.frame("categories")
    settlement = _settlement(ctx)
    # Derive the per-category spend from the details rather than issuing a second
    # true-cost aggregation over the same period (get_true_cost_by_category recomputes
    # what category_details already carries under "true_cost").
    category_details = ctx.service.get_true_cost_category_details(ctx.start_date, ctx.end_date)
    # Only surface categories with net-positive true cost as spend options (a
    # fully-offset or net-credit category is not spending); see
    # positive_true_cost_spending.
    spending = positive_true_cost_spending(category_details)
    hierarchy = build_hierarchical_spending(spending, ctx.category_config)
    totals = hierarchy["parent_totals"] or spending
    # Brief observations name individual categories, including children and a
    # category whose prior spending has fallen to zero in this window.
    choices = dict(spending) | totals
    known = set(category_details) | {rule.name for rule in ctx.category_config.categories}
    if subject is not None and subject not in known:
        st.info("The category in this brief is no longer available in this database.")
        return
    for category in (subject, st.session_state.get("selected_category")):
        if category in known:
            choices.setdefault(category, Decimal("0"))
    options = sorted(choices, key=lambda key: choices[key], reverse=True)
    if not options or settlement.unverified == "no_entries":
        _render_nothing(ctx, frame, settlement, "No category spending found for this period.")
        return

    if subject in options:
        st.session_state["selected_category"] = subject
    selected = frame.subject.selectbox("Category", options=options, key="selected_category")
    members = _category_members(selected, ctx, known)
    transactions = ctx.service.get_transactions(
        start_date=ctx.start_date, end_date=ctx.end_date, categories=members, limit=_ALL_ENTRIES
    )
    expense_transactions = _spend_universe_expenses(transactions)

    def cost(details: dict[str, dict[str, Decimal]], member: str) -> Decimal:
        return details.get(member, {}).get("true_cost", Decimal("0"))

    def cost_in(span: answer.Span) -> Decimal:
        details = _cached_details(str(ctx.db_path), span.start, span.end)
        return sum((cost(details, member) for member in members), Decimal("0"))

    total = sum((cost(category_details, member) for member in members), Decimal("0"))
    paid_back = sum(
        (category_details.get(member, {}).get("offsets", Decimal("0")) for member in members),
        Decimal("0"),
    )
    count = len(expense_transactions)
    average = total / count if count else Decimal("0")
    merchants: dict[str, Decimal] = {}
    for txn in expense_transactions:
        merchant = txn.merchant or "Unknown"
        merchants[merchant] = merchants.get(merchant, Decimal("0")) + abs(txn.amount_signed)

    split = answer.split_period(ctx.start_date, ctx.end_date)
    by_span = [_cached_details(str(ctx.db_path), span.start, span.end) for span in split.spans]
    amounts = [cost_in(span) for span in split.spans]
    states = _month_states(split.spans, amounts, settlement)
    _render_band(
        ctx,
        frame,
        settlement,
        working=_working(split.spans, amounts, states),
        total=total,
        name=f"True cost of {selected}",
        counts=_counts(count, len(merchants), "merchant", average),
    )
    _entries_opener(frame, settlement, count)

    table = [
        (member, [cost(details, member) for details in by_span], cost(category_details, member))
        for member in members
        if len(members) > 1 and any(cost(details, member) for details in by_span)
    ]
    table.sort(key=lambda item: item[2], reverse=True)
    _render_months(split, states, settlement, table, (selected, amounts, total))

    def render_days() -> None:
        dow = _spending_by_dow(expense_transactions)
        st.plotly_chart(bar_chart(dow["Day"].tolist(), dow["Amount"].tolist()), width="stretch")

    _render_rows(
        ctx,
        selected,
        count,
        {
            _ENTRIES: lambda: _render_entries(transactions, expense_transactions),
            _BY_MONTH: lambda: _render_every_month(
                ctx, settlement, selected, "True cost", cost_in, total
            ),
            "Merchants": lambda: _render_merchant_table(merchants),
            "Days of the week": render_days,
            "Budget": lambda: _render_budget(ctx, selected),
            _CHANGES: lambda: _render_changes(ctx),
        },
        paid_back="No total" if settlement.missing else answer.amount(paid_back),
    )


def render_table(transactions: list) -> None:
    """As tall as its rows, up to a height that scrolls."""
    height = min(500, 37 * (len(transactions) + 1) + 3)
    render_transaction_table(transactions, detailed=False, height=height)


def _merchant_spending(transactions: list) -> tuple[list, Decimal, dict[str, Decimal]]:
    """One merchant's canonical spend: its entries, their sum, and that sum by category."""
    expenses = _spend_universe_expenses(transactions)
    by_category: dict[str, Decimal] = {}
    for txn in expenses:
        category = txn.category or "Uncategorized"
        by_category[category] = by_category.get(category, Decimal("0")) + abs(txn.amount_signed)
    return expenses, sum(by_category.values(), Decimal("0")), by_category


def _render_merchant(ctx: AppContext, subject: str | None = None) -> None:
    frame = shell.frame("categories")
    settlement = _settlement(ctx)
    merchant_spending = ctx.service.get_spending_by_merchant(
        ctx.start_date, ctx.end_date, top_n=200
    )
    options = list(merchant_spending.keys()) or ctx.service.get_merchants()
    requested = [subject, st.session_state.get("selected_merchant")]
    missing = {merchant for merchant in requested if merchant and merchant not in options}
    available = set(ctx.service.get_merchants()) if missing else set(options)
    if subject is not None and subject not in available:
        st.info("The merchant in this brief is no longer available in this database.")
        return
    options.extend(sorted(missing & available))
    if not options or settlement.unverified == "no_entries":
        _render_nothing(ctx, frame, settlement, "No merchants found.")
        return

    if subject in options:
        st.session_state["selected_merchant"] = subject
    selected = frame.subject.selectbox("Merchant", options=options, key="selected_merchant")
    txns = ctx.service.get_merchant_transactions(
        selected, ctx.start_date, ctx.end_date, limit=_ALL_ENTRIES
    )
    expenses, total, category_totals = _merchant_spending(txns)
    average = total / len(expenses) if expenses else Decimal("0")

    split = answer.split_period(ctx.start_date, ctx.end_date)
    trend = {
        row["period"]: Decimal(row["amount"])
        for row in ctx.service.get_merchant_spending_trend(selected, ctx.start_date, ctx.end_date)
    }

    def spent_in(span: answer.Span) -> Decimal:
        return sum((trend.get(month, Decimal("0")) for month in span.months()), Decimal("0"))

    amounts = [spent_in(span) for span in split.spans]
    states = _month_states(split.spans, amounts, settlement)
    _render_band(
        ctx,
        frame,
        settlement,
        working=_working(split.spans, amounts, states),
        total=total,
        name=f"Spent at {selected}",
        counts=_counts(len(expenses), len(category_totals), "category", average),
    )
    _entries_opener(frame, settlement, len(expenses))

    with st.container(key="section_mix", gap=None):
        st.html("<h2>By category</h2>")
        with st.container(key="near_where", gap=None):
            mix = sorted(category_totals.items(), key=lambda item: item[1], reverse=True)
            st.html(answer.amounts_head("Category", "Spent"))
            for index, (category, amount) in enumerate(mix):
                with st.container(key=f"amount_{index}", gap=None):
                    rows.sentences(st, category)
                    st.html(answer.bar_and_amount(amount, mix[0][1]))
            shown_total = None if settlement.missing else total
            st.html(answer.amounts_total(selected, shown_total, settled=settlement.settled))

    _render_rows(
        ctx,
        selected,
        len(expenses),
        {
            _ENTRIES: lambda: _render_entries(txns, expenses),
            _BY_MONTH: lambda: _render_every_month(
                ctx, settlement, selected, "Spent", spent_in, total
            ),
            _CHANGES: lambda: _render_changes(ctx),
        },
        counted_as="This is what you spent there, before any refund or repayment.",
    )


def render(ctx: AppContext) -> None:
    frame = shell.frame("categories")
    frame.head.html('<h1 class="hide">Categories</h1>')
    navigation = take_brief_context("categories")
    if navigation and navigation.subject_kind in {"category", "merchant"}:
        st.session_state["categories_analysis"] = navigation.subject_kind.title()
        # Whoever follows evidence here came for the entries, so they are open.
        st.session_state[_STATE] = _ENTRIES
    mode = frame.choose.segmented_control(
        "Show",
        ["Category", "Merchant"],
        default="Category",
        key="categories_analysis",
        label_visibility="collapsed",
        required=True,
    )
    subject = navigation.subject if navigation else None
    kind = navigation.subject_kind if navigation else None
    if mode == "Category":
        _render_category(ctx, subject if kind == "category" else None)
    else:
        _render_merchant(ctx, subject if kind == "merchant" else None)
