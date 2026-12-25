"""Overview and Categories, rendered from a made-up ledger: their figures must agree."""

from __future__ import annotations

import html
import re
from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest
from streamlit.testing.v1 import AppTest
from test_dashboard_shell import _go, _html, _open
from test_financial_brief import _insert_transaction
from test_period_settlement import _cover, _months

from ledger.adjustments import AdjustmentDetectionService
from ledger.config.repository import seed_config_database
from ledger.reporting import settlement
from ledger.storage.migrations import ensure_schema
from ledger.ui.pages.overview import _savings_rate

CONFIGS = Path(__file__).resolve().parents[1] / "configs"
ACCOUNT = "synthetic-chequing-1234"
HOSTILE = "*Gifts* $5 to $10 [Home](https://example.com)"
NAMES = ("Groceries", "Dining")


@pytest.fixture
def db(tmp_path: Path, monkeypatch) -> Path:
    """An empty ledger with a parent category, its two children and a hostile name."""
    path = tmp_path / "ledger.db"
    path.parent.chmod(0o700)
    ensure_schema(path)
    taxonomy = tmp_path / "categories.toml"
    lines = ['version = "test"', 'default_category = "Other"']
    seeds = re.findall(r'category = "([^"]+)"', (CONFIGS / "merchants.toml").read_text())
    plain = {"Food", "Housing", "Cycling", "Employment Income", "Other", HOSTILE, *seeds}
    for name in [*sorted(plain - set(NAMES)), *NAMES]:
        parent = 'parent = "Food"\n' if name in NAMES else ""
        lines.append(
            f'[[category]]\ncategory_norm = "{name}"\n{parent}'
            "merchants = []\nexclude_from_spend_metrics = false"
        )
    taxonomy.write_text("\n".join(lines), encoding="utf-8")
    seed_config_database(path, CONFIGS / "merchants.toml", taxonomy)
    path.chmod(0o600)
    monkeypatch.setenv("LEDGER_DB", str(path))
    monkeypatch.setattr(settlement, "gap_evaluation_date", lambda: date(2026, 12, 20))
    return path


def _spend(db: Path, *entries: tuple[date, str, str, str]) -> None:
    for index, (on, amount, merchant, category) in enumerate(entries):
        kind = "PURCHASE" if amount.startswith("-") else "REFUND"
        _insert_transaction(db, f"{index} {kind}", on, amount, merchant, category)


def _food(db: Path) -> None:
    _cover(db, ACCOUNT, *_months(4, 9), closes=0)
    _spend(
        db,
        (date(2026, 9, 1), "3000.00", "STUDIO", "Employment Income"),
        (date(2026, 9, 3), "-100.00", "FOOD DIRECT", "Food"),
        (date(2026, 9, 4), "-50.00", "NOODLE", "Dining"),
        (date(2026, 9, 30), "-30.00", "MARKET", "Groceries"),
    )


def _text(at: AppTest) -> str:
    """What the page says, one part of a tag on each line."""
    return html.unescape(re.sub(r"(\s*<[^>]+>\s*)+", "\n", _html(at)))


def _custom(at: AppTest, start: date, end: date) -> AppTest:
    at.session_state["period_preset"] = "Custom Range"
    at.session_state["custom_start_date"] = start
    at.session_state["custom_end_date"] = end
    at.run()
    assert not at.exception
    return at


def _answer(at: AppTest) -> str:
    found = re.search(r'class="big">([^<]+)<', _html(at))
    return found.group(1) if found else ""


def test_a_parent_counts_its_own_entries_on_both_pages(db: Path) -> None:
    _food(db)
    at = _open("overview")
    assert "180.00" in _text(at) and "sum-band settled" in _html(at)
    _go(at, "categories")
    at.selectbox(key="selected_category").select("Food").run()
    assert _answer(at) == "$180.00" and "sum-band settled" in _html(at)
    text = _text(at)
    assert "Food, not sorted further\n100.00" in re.sub(r"\nSeptember\n", "\n", text)
    assert "3\u00a0entries from 3\u00a0merchants, about $60.00 an entry." in text
    members = [button.label for button in at.button if str(button.key).startswith("member_")]
    assert members == ["Dining", "Groceries"]
    at.button(key="show_entries").click().run()
    assert [len(frame.value) for frame in at.dataframe] == [3]


def test_a_child_stands_for_itself(db: Path) -> None:
    _food(db)
    at = _go(_open("overview"), "categories")
    at.selectbox(key="selected_category").select("Dining").run()
    assert _answer(at) == "$50.00" and "not sorted further" not in _text(at)


def test_a_refund_is_shown_and_the_average_follows_the_answer(db: Path) -> None:
    _cover(db, ACCOUNT, *_months(4, 9), closes=0)
    _spend(
        db,
        (date(2026, 9, 3), "-100.00", "FOOD DIRECT", "Food"),
        (date(2026, 9, 4), "-50.00", "NOODLE", "Dining"),
        (date(2026, 9, 9), "20.00", "NOODLE", "Dining"),
    )
    AdjustmentDetectionService(db).detect(execute=True)
    at = _go(_open("overview"), "categories")
    at.selectbox(key="selected_category").select("Food").run()
    text = _text(at)
    assert _answer(at) == "$130.00"
    assert "2\u00a0entries from 2\u00a0merchants, about $65.00 an entry." in text
    assert "Refunded or paid back\n20.00" in text
    at.button(key="show_entries").click().run()
    # As many rows as the words promise. The refund stands apart from them.
    assert at.button(key="show_entries").label == "Show the 2\u00a0entries"
    assert [len(frame.value) for frame in at.dataframe] == [2, 1]
    assert "1 more entry is filed here and not among those above" in _text(at)


@pytest.mark.parametrize("page", ["overview", "categories"])
def test_a_refund_of_everything_never_leaves_a_remainder(db: Path, page: str) -> None:
    """Refunds are matched to the entries they pay back and stop at each one's amount."""
    _cover(db, ACCOUNT, *_months(4, 9), closes=0)
    _spend(
        db,
        (date(2026, 8, 30), "-40.00", "NOODLE", "Dining"),
        (date(2026, 9, 4), "-50.00", "MARKET", "Groceries"),
        (date(2026, 9, 9), "40.00", "NOODLE", "Dining"),
        (date(2026, 9, 10), "70.00", "MARKET", "Groceries"),
        (date(2026, 9, 11), "-12.34", "RENTALS", "Housing"),
    )
    AdjustmentDetectionService(db).detect(execute=True)
    at = _go(_open("overview"), page)
    for preset in ("This Month", "All Time"):
        at.selectbox(key="period_preset").select(preset).run()
        assert not at.exception
        assert "Paid back beyond" not in _text(at) and "paid back more" not in _text(at)


def test_long_periods_say_what_their_parts_are_and_keep_every_month(db: Path) -> None:
    _cover(db, ACCOUNT, *_months(1, 9), closes=0)
    _spend(
        db,
        *((date(2026, m, 5), f"-{m}0.00", "MARKET", "Groceries") for m in range(1, 10)),
    )
    at = _custom(_go(_open("overview"), "categories"), date(2026, 1, 1), date(2026, 9, 30))
    text = _text(at)
    assert "By quarter" in text and "By month" not in text
    assert "Bars show the total of all three quarters, from 0." not in text  # no parts to compare
    at.selectbox(key="selected_category").select("Food").run()
    assert "Bars show the total of all three quarters, from 0." in _text(at)
    at.button(key="categories_more_Month by month").click().run()
    opened = _text(at).split("\nMonth\nTrue cost\n", 1)[1]
    months = re.findall(r"^([A-Z][a-z]+)\n(\d+\.00)$", opened, re.MULTILINE)
    assert [name for name, _amount in months][:9] == [
        "January",
        "February",
        "March",
        "April",
        "May",
        "June",
        "July",
        "August",
        "September",
    ]
    assert sum(Decimal(amount) for _name, amount in months[:9]) == Decimal("450.00")
    assert _answer(at) == "$450.00"


def test_a_merchant_over_several_months_adds_up_to_its_answer(db: Path) -> None:
    _cover(db, ACCOUNT, *_months(4, 9), closes=0)
    _spend(
        db,
        (date(2026, 7, 5), "-10.10", "MARKET", "Groceries"),
        (date(2026, 8, 5), "-20.20", "MARKET", "Groceries"),
        (date(2026, 8, 6), "-0.05", "MARKET", "Housing"),
        (date(2026, 9, 5), "-1030.30", "MARKET", "Groceries"),
        (date(2026, 9, 6), "-5.00", "NOODLE", "Dining"),
    )
    at = _go(_open("overview"), "categories")
    _custom(at, date(2026, 7, 1), date(2026, 9, 30))
    at.session_state["categories_analysis"] = "Merchant"
    at.run()
    at.selectbox(key="selected_merchant").select("MARKET").run()
    assert not at.exception
    band = next(str(e.proto.body) for e in at.get("html") if "sum-band" in str(e.proto.body))
    assert "sum-band settled" in band
    working = re.findall(r"<li><span>([^<]+)</span><span>([^<]+)</span></li>", band)
    assert [name for _amount, name in working] == ["July", "August", "September"]
    parts = sum(Decimal(amount.replace(",", "")) for amount, _name in working)
    assert parts == Decimal("1060.65") and _answer(at) == "$1,060.65"
    text = _text(at)
    assert "4\u00a0entries in 2\u00a0categories" in text and "<b>1,060.65</b>" in _html(at)
    at.button(key="categories_more_Month by month").click().run()
    assert "July\n10.10\nAugust\n20.25\nSeptember\n1,030.30\nMARKET\n1,060.65" in _text(at)


def test_names_are_text_wherever_they_become_a_label(db: Path) -> None:
    _cover(db, ACCOUNT, *_months(4, 9), closes=0)
    _spend(
        db,
        (date(2026, 8, 3), "-1.00", "SHOP", "Housing"),
        (date(2026, 9, 3), "-100.00", "SHOP", HOSTILE),
    )
    at = _open("overview")
    escaped = r"\*Gifts\* \$5 to \$10 \[Home\]\(https\:\/\/example\.com\)"
    labels = [link.proto.label for link in at.get("page_link")]
    assert escaped in labels and HOSTILE not in labels
    _go(at, "categories")
    at.session_state["selected_category"] = HOSTILE
    _custom(at, date(2026, 8, 1), date(2026, 8, 31))
    at.button(key="categories_more_Budget").click().run()
    assert f"No budget is set for {HOSTILE} in this period." in _text(at)
    assert not [caption for caption in at.caption if "*Gifts*" in str(caption.value)]


# --- what changed most ------------------------------------------------------


def _rent(db: Path, *, last: date = date(2026, 9, 30)) -> None:
    """Rent on the 1st of each month, and one new thing in September."""
    _spend(
        db,
        *((date(2026, month, 1), "-1350.00", "RENTALS", "Housing") for month in (7, 8, 9)),
        (date(2026, 9, 20), "-105.80", "SPOKES", "Cycling"),
        (last, "-1.00", "MARKET", "Groceries"),
    )


def test_rent_on_the_first_is_no_change_after_a_longer_month(db: Path) -> None:
    _cover(db, ACCOUNT, *_months(4, 9), closes=0)
    _rent(db)
    text = _text(_open("overview"))
    assert "Cycling cost $105.80 more than in August." in text
    assert "Housing cost" not in text


def test_a_month_cut_short_only_by_its_last_entry_is_whole(db: Path) -> None:
    _cover(db, ACCOUNT, *_months(4, 9), closes=0)
    _rent(db, last=date(2026, 9, 28))
    text = _text(_open("overview"))
    assert "September\u00a01 to\u00a028, 2026" in text
    assert "Cycling cost $105.80 more than in August." in text


def test_the_month_before_can_be_in_the_year_before(db: Path) -> None:
    _cover(db, ACCOUNT, *_months(9, 12, 2025), *_months(1, 1), closes=0)
    _spend(
        db,
        (date(2025, 12, 31), "-80.00", "SPOKES", "Cycling"),
        (date(2026, 1, 2), "-20.00", "MARKET", "Groceries"),
        (date(2026, 1, 31), "-10.00", "MARKET", "Groceries"),
    )
    assert "Cycling cost $80.00 less than in December 2025." in _text(_open("overview"))


def test_no_comparison_that_statements_can_not_bear(db: Path) -> None:
    _cover(db, ACCOUNT, *_months(8, 9), closes=0)
    _rent(db)
    at = _open("overview")
    assert "more than in August" in _text(at)
    ten_days = _custom(at, date(2026, 9, 1), date(2026, 9, 20))
    assert "What changed most" not in _text(ten_days)
    assert "What changed most" not in _text(_custom(at, date(2026, 8, 1), date(2026, 9, 30)))
    # Nothing shows that July was whole.
    assert "What changed most" not in _text(_custom(at, date(2026, 8, 1), date(2026, 8, 31)))


# --- open, missing and empty ------------------------------------------------


def test_a_missing_statement_marks_what_is_left_as_incomplete(db: Path) -> None:
    _cover(db, ACCOUNT, *_months(4, 7), "2026-09", closes=0)
    _spend(
        db,
        (date(2026, 7, 5), "-10.00", "MARKET", "Groceries"),
        (date(2026, 9, 5), "-30.00", "MARKET", "Groceries"),
    )
    at = _custom(_open("overview"), date(2026, 7, 1), date(2026, 9, 30))
    text = _text(at)
    assert "Adjusted income, incomplete" in text and "True cost, incomplete" in text
    assert "A statement is missing, so these amounts are incomplete." in text
    assert "Total\nNo total" in text and "Savings rate\nNo total" in text
    _go(at, "categories")
    at.selectbox(key="selected_category").select("Food").run()
    at.button(key="categories_more_Month by month").click().run()
    text = _text(at)
    assert "July\n10.00\nAugust\nMissing\nSeptember\n30.00\nFood\nNo total" in text
    assert "40.00" not in text


def test_a_period_without_entries_says_so_and_settles_nothing(db: Path) -> None:
    _food(db)
    at = _open("overview")
    for start, end in (
        (date(2020, 1, 1), date(2020, 12, 31)),
        (date(2026, 9, 6), date(2026, 9, 20)),
    ):
        for page in ("overview", "categories"):
            _custom(_go(at, page), start, end)
            assert "No entries in this period." in _text(at)
            assert "sum-band settled" not in _html(at) and "$0.00" not in _text(at)
            assert "No gap found" not in _text(at)


def test_a_doubt_keeps_the_amount_and_gives_its_reason(db: Path) -> None:
    _food(db)
    _cover(db, "old-card", *_months(1, 4), closes=0)
    at = _open("overview")
    assert _answer(at) == "$2,820.00"
    assert "sum-band settled" not in _html(at) and "<b>" not in _html(at)
    assert "isn\u2019t recorded as closed." in _text(at)


def test_the_period_field_names_the_month_it_stands_for(db: Path) -> None:
    _food(db)
    at = _open("overview")
    assert at.selectbox(key="period_preset").value == "This Month"
    assert "\nSeptember 2026\n" in _text(at)
    # Every other page says it under its title, so there it isn't said twice.
    assert _text(_go(at, "transactions")).count("\nSeptember 2026\n") == 1
    _custom(_go(at, "overview"), date(2026, 9, 1), date(2026, 9, 30))
    assert "\nSeptember 2026\n" not in _text(at)


@pytest.mark.parametrize(
    ("income", "net", "text"),
    [
        ("0", "-20", "No income"),
        ("4891.85", "2497.60", "51.1%"),
        ("0.10", "-1250000", "\u22121,250,000,000.0%"),
        ("1000", "-0.1", "0.0%"),
    ],
)
def test_the_savings_rate_needs_an_income(income: str, net: str, text: str) -> None:
    assert _savings_rate(Decimal(income), Decimal(net)) == text
