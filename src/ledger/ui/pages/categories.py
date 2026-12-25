"""Category and merchant analysis page."""

from __future__ import annotations

from collections.abc import Callable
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
    format_currency,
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


def _category_members(category: str, ctx: AppContext, hierarchy: dict) -> list[str]:
    children = hierarchy["hierarchy"].get(category, [])
    if children:
        return children
    return [category]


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
_STATE = "categories_more"


def _month_states(
    spans: list[answer.Span], amounts: list[Decimal], settlement: PeriodSettlement
) -> tuple[str | None, ...]:
    """A word for each part of the period with a statement missing, or None."""
    gaps = {gap.period for gap in settlement.missing}
    states: list[str | None] = []
    for span, amount in zip(spans, amounts, strict=True):
        if not span.months() & gaps:
            states.append(None)
        else:
            states.append(answer.INCOMPLETE if amount else answer.MISSING)
    return tuple(states)


def _working(
    spans: list[answer.Span], amounts: list[Decimal], states: tuple[str | None, ...], total: Decimal
) -> list[tuple[Decimal | None, str]]:
    """What the answer is made of: its months, and what ties them to the total."""
    shown: list[tuple[Decimal | None, str]] = [
        (
            None if state == answer.MISSING else amount,
            f"{span.label}: a statement is missing" if state else span.label,
        )
        for span, amount, state in zip(spans, amounts, states, strict=True)
    ]
    # A month's cost never goes below zero, so a refund larger than its month only
    # shows in the whole period.
    rest = total - sum(amounts, Decimal(0))
    if rest and not any(states):
        shown.append((rest, "Paid back beyond a month\u2019s cost"))
    return shown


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
        says = answer.missing_sentence(settlement)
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


def _select_category(category: str) -> None:
    st.session_state["selected_category"] = category


def _render_months(
    spans: list[answer.Span],
    states: tuple[str | None, ...],
    settlement: PeriodSettlement,
    members: list[tuple[str, list[Decimal], Decimal]],
    total: tuple[str, list[Decimal], Decimal],
) -> None:
    months = answer.Months(tuple(spans), states, settlement.settled)
    largest = max((whole for _name, _values, whole in members), default=Decimal(0))
    with st.container(key="months", gap=None):
        st.html("<h2>By month</h2>" if len(spans) > 1 else "<h2>By category</h2>")
        if members and months.whole:
            basis = f"{months.last.lower()} months" if len(spans) > 1 else "the period"
            basis = basis if len(spans) <= 6 else "the period"
            st.html(f'<p class="note">Bars show the total of {basis}, from 0.</p>')
        with st.container(key="near_months", gap=None):
            st.html(months.head())
            for index, (name, values, whole) in enumerate(members):
                with st.container(key=f"months_{index}", gap=None):
                    st.button(
                        name,
                        type="tertiary",
                        key=f"member_{index}",
                        on_click=_select_category,
                        args=(name,),
                    )
                    st.html(months.row(values, whole, largest))
            st.html(months.foot(*total))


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
        st.caption(f"No budget is set for {selected} in this period.")
        return
    rows.sentences(
        st,
        f"Budget {format_currency(budget['budget'])}; "
        f"remaining {format_currency(budget['variance'])}; status {budget['status']}.",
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
        "repayments matched to those entries. A category that got back more than it cost counts "
        "as 0. Merchants, days and the average leave refunds out: they add up what was spent.",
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
    with st.container(key="section_facts", gap=None):
        st.html(
            answer.facts(
                ("Entries", entries),
                ("Data through", answer.day(ctx.latest)),
            )
        )


_CHANGES = "Changes since the period before"


def _render_nothing(ctx: AppContext, frame: shell.Frame, says: str) -> None:
    """No spending to answer with. What the period can still be asked stays in reach."""
    frame.answer.html(answer.band([], answer=None, says=says, settled=False, label="Categories"))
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
    if not options:
        _render_nothing(ctx, frame, "No category spending found for this period.")
        return

    if subject in options:
        st.session_state["selected_category"] = subject
    selected = frame.subject.selectbox("Category", options=options, key="selected_category")
    members = _category_members(selected, ctx, hierarchy)
    transactions = ctx.service.get_transactions(
        start_date=ctx.start_date, end_date=ctx.end_date, categories=members, limit=5000
    )
    expense_transactions = _spend_universe_expenses(transactions)

    def cost(details: dict[str, dict[str, Decimal]], member: str) -> Decimal:
        return details.get(member, {}).get("true_cost", Decimal("0"))

    total = sum((cost(category_details, member) for member in members), Decimal("0"))
    count = len(expense_transactions)
    average = total / count if count else Decimal("0")
    merchants: dict[str, Decimal] = {}
    for txn in expense_transactions:
        merchant = txn.merchant or "Unknown"
        merchants[merchant] = merchants.get(merchant, Decimal("0")) + abs(txn.amount_signed)

    spans = answer.split_period(ctx.start_date, ctx.end_date)
    by_span = [_cached_details(str(ctx.db_path), span.start, span.end) for span in spans]
    amounts = [
        sum((cost(details, member) for member in members), Decimal("0")) for details in by_span
    ]
    settlement = period_settlement(
        ctx.db_path, ctx.start_date, ctx.end_date, review_db=ctx.review_db
    )
    states = _month_states(spans, amounts, settlement)
    _render_band(
        ctx,
        frame,
        settlement,
        working=_working(spans, amounts, states, total),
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
    _render_months(spans, states, settlement, table, (selected, amounts, total))

    def render_days() -> None:
        dow = _spending_by_dow(expense_transactions)
        st.plotly_chart(bar_chart(dow["Day"].tolist(), dow["Amount"].tolist()), width="stretch")

    _render_rows(
        ctx,
        selected,
        count,
        {
            _ENTRIES: lambda: render_table(transactions, height=500),
            "Merchants": lambda: _render_merchant_table(merchants),
            "Days of the week": render_days,
            "Budget": lambda: _render_budget(ctx, selected),
            _CHANGES: lambda: _render_changes(ctx),
        },
    )


def render_table(transactions: list, *, height: int) -> None:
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
    if not options:
        _render_nothing(ctx, frame, "No merchants found.")
        return

    if subject in options:
        st.session_state["selected_merchant"] = subject
    selected = frame.subject.selectbox("Merchant", options=options, key="selected_merchant")
    txns = ctx.service.get_merchant_transactions(selected, ctx.start_date, ctx.end_date, limit=5000)
    expenses, total, category_totals = _merchant_spending(txns)
    average = total / len(expenses) if expenses else Decimal("0")

    spans = answer.split_period(ctx.start_date, ctx.end_date)
    trend = {
        row["period"]: Decimal(row["amount"])
        for row in ctx.service.get_merchant_spending_trend(selected, ctx.start_date, ctx.end_date)
    }
    amounts = [
        sum((trend.get(month, Decimal("0")) for month in span.months()), Decimal("0"))
        for span in spans
    ]
    settlement = period_settlement(
        ctx.db_path, ctx.start_date, ctx.end_date, review_db=ctx.review_db
    )
    states = _month_states(spans, amounts, settlement)
    _render_band(
        ctx,
        frame,
        settlement,
        working=_working(spans, amounts, states, total),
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
            _ENTRIES: lambda: render_table(txns, height=560),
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
