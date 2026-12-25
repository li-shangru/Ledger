"""The dashboard's answer band writes exact amounts and keeps its emphasis for settled ones."""

from __future__ import annotations

import base64
import hashlib
from datetime import date
from decimal import Decimal
from itertools import pairwise
from pathlib import Path
from typing import get_args

import pytest

from ledger.reporting.settlement import MissingStatement, PeriodSettlement, Unverified
from ledger.ui import answer, rows, shell
from ledger.ui.typeface import FACES, font_faces
from ledger.utils.dates import month_end

D = Decimal
REPO_ROOT = Path(__file__).resolve().parents[1]
ROWS = [(D("4891.85"), "Adjusted income"), (D("-2394.25"), "True cost")]


def _settlement(**changes) -> PeriodSettlement:
    values = {
        "waiting_groups": 0,
        "missing": (),
        "unverified": None,
    }
    return PeriodSettlement(**(values | changes))


@pytest.mark.parametrize(
    ("value", "text"),
    [
        ("0", "0.00"),
        ("1234.5", "1,234.50"),
        ("-0.004", "0.00"),
        ("-1204882.17", "\u22121,204,882.17"),
    ],
)
def test_amounts_are_exact_to_the_cent(value: str, text: str) -> None:
    assert answer.amount(D(value)) == text


def test_a_negative_answer_puts_its_sign_before_the_currency() -> None:
    assert answer.amount(D("-12"), symbol="$") == "\u2212$12.00"


def test_only_a_settled_answer_gets_the_black_and_the_equals_sign() -> None:
    settled = answer.band(ROWS, answer=D("2497.60"), says="Net.", settled=True, label="September")
    waiting = answer.band(ROWS, answer=D("2497.60"), says="Net.", settled=False, label="September")
    assert 'class="sum-band settled"' in settled and 'class="is"' in settled
    assert 'class="sum-band open"' in waiting and 'class="is"' not in waiting
    assert "$2,497.60" in settled and "$2,497.60" in waiting


def test_a_missing_statement_leaves_no_total_anywhere() -> None:
    html = answer.band(ROWS, answer=None, says="No total.", settled=False, label="x")
    assert "$" not in html and 'class="big"' not in html
    spans = answer.split_period(date(2026, 7, 1), date(2026, 8, 31)).spans
    # Even a caller that wrongly calls it settled gets no total and no emphasis.
    table = answer.Months(spans, (None, "Missing"), settled=True)
    values = (D("1"), D("2"))
    html = table.row(values, D("3"), D("3")) + table.foot("Food", values, D("3"))
    assert "3.00" not in html and html.count("No total") == 2
    assert "2.00" not in html and "<b>" not in html and 'class="bar"' not in html


def test_an_incomplete_month_keeps_what_is_known_and_says_so() -> None:
    spans = answer.split_period(date(2026, 7, 1), date(2026, 8, 31)).spans
    table = answer.Months(spans, (None, answer.INCOMPLETE), settled=False)
    html = table.head() + table.row((D("1"), D("2")), D("3"), D("3"))
    assert "August, incomplete" in html and "2.00" in html
    assert "3.00" not in html and html.count("No total") == 1


def test_names_from_statements_are_escaped() -> None:
    spans = answer.split_period(date(2026, 9, 1), date(2026, 9, 30)).spans
    html = answer.Months(spans, (None,), settled=True).foot("<img src=x>", (D("1"),), D("1"))
    html += answer.amounts_total("<img src=y>", D("1"), settled=False)
    html += answer.band([(D("1"), "<i>")], answer=D("1"), says="<u>", settled=True, label='"><s>')
    for tag in ("<img", "<i>", "<u>", "<s>"):
        assert tag not in html


def test_the_reason_names_what_is_open_and_missing_names_the_account_and_month() -> None:
    assert answer.open_reason(_settlement()) is None
    assert "3\u00a0groups of entries wait" in str(answer.open_reason(_settlement(waiting_groups=3)))
    assert "1\u00a0group of entries waits" in str(answer.open_reason(_settlement(waiting_groups=1)))
    assert "no statement on record" in str(answer.open_reason(_settlement(unverified="no_records")))
    sentence = _missing(("private-slug-1234", "harbour", "2026-08"))
    assert sentence == "Ledger has no August 2026 statement for Harbour. No total."
    assert "private-slug" not in sentence


def _missing(*gaps: tuple[str, str, str], end: date = date(2026, 9, 30)) -> str:
    found = tuple(MissingStatement(*gap, date(2026, 8, 1), date(2026, 8, 31)) for gap in gaps)
    return answer.missing_sentence(_settlement(missing=found), end)


@pytest.mark.parametrize(
    ("gaps", "sentence"),
    [
        (
            [("card-1", "harbour", "2026-07"), ("card-1", "harbour", "2026-08")],
            "Ledger is missing 2 statements for Harbour. No total.",
        ),
        (
            [("card-1", "harbour", "2026-08"), ("card-2", "harbour", "2026-08")],
            "Ledger is missing statements for 2 accounts at Harbour in this period. No total.",
        ),
        (
            [("card-1", "harbour", "2026-08"), ("c", "rbc", "2026-08"), ("d", "rbc", "2026-07")],
            "Ledger is missing statements for 3 accounts in this period. No total.",
        ),
        ([("c", "", "2026-08")], "Ledger has no August 2026 statement for one account. No total."),
        (
            [("c", "", "2026-08"), ("d", "", "2026-08")],
            "Ledger is missing statements for 2 accounts in this period. No total.",
        ),
        (
            [("card-1", "harbour", "2026-10")],
            "Ledger has no October 2026 statement for Harbour, "
            "and it holds the end of this period. No total.",
        ),
    ],
)
def test_the_missing_sentence_counts_accounts_not_institutions(gaps, sentence) -> None:
    assert _missing(*gaps) == sentence


def test_every_doubt_has_one_plain_sentence_of_its_own() -> None:
    sentences = [
        str(answer.open_reason(_settlement(unverified=reason))) for reason in get_args(Unverified)
    ]
    assert len(set(sentences)) == len(sentences)
    for sentence in sentences:
        assert sentence.endswith(".") and "\u2014" not in sentence
        assert sentence == answer.NO_ENTRIES or sentence.startswith("Not settled: ")
    # A group that waits can be settled now, so it is named before any doubt.
    both = _settlement(waiting_groups=1, unverified="dormant")
    assert "waits for your review" in str(answer.open_reason(both))


@pytest.mark.parametrize(
    ("start", "end", "unit", "labels"),
    [
        (date(2026, 9, 1), date(2026, 9, 30), "month", ["September"]),
        (date(2026, 7, 1), date(2026, 9, 30), "month", ["July", "August", "September"]),
        (date(2026, 7, 12), date(2026, 8, 31), "month", ["July 12 to 31", "August"]),
        (date(2025, 12, 1), date(2026, 1, 9), "month", ["December 2025", "January 1 to 9, 2026"]),
        (
            date(2026, 1, 1),
            date(2026, 8, 31),
            "quarter",
            ["Jan to Mar", "Apr to Jun", "Jul to Aug"],
        ),
        (date(2024, 2, 1), date(2026, 2, 28), "year", ["2024", "2025", "2026"]),
        (date(2024, 2, 1), date(2024, 2, 29), "month", ["February"]),
    ],
)
def test_a_period_splits_into_parts_that_fit_and_lose_no_day(start, end, unit, labels) -> None:
    split = answer.split_period(start, end)
    assert split.unit == unit
    spans = split.spans
    assert [span.label for span in spans] == labels
    assert spans[0].start == start and spans[-1].end == end
    assert all((b.start - a.end).days == 1 for a, b in pairwise(spans))


@pytest.mark.parametrize(
    ("start", "end", "text"),
    [
        (date(2026, 9, 1), date(2026, 9, 30), "September 2026"),
        (date(2024, 2, 1), date(2024, 2, 29), "February 2024"),
        (date(2026, 7, 1), date(2026, 9, 30), "July to September 2026"),
        (date(2025, 12, 1), date(2026, 1, 31), "December 2025 to January 2026"),
        (date(2026, 9, 1), date(2026, 9, 28), "September\u00a01 to\u00a028, 2026"),
    ],
)
def test_a_relative_choice_is_put_in_words(start: date, end: date, text: str) -> None:
    assert answer.period_text(start, end) == text


def test_working_that_does_not_make_its_answer_is_refused() -> None:
    with pytest.raises(ValueError, match="do not add up"):
        answer.band(ROWS, answer=D("2497.61"), says="Net.", settled=True, label="September")
    answer.add_up([D("0.10"), D("0.20")], D("0.3"))


def _sizes(columns: int, amount: str) -> str:
    spans = answer.split_period(date(2026, 1, 1), month_end(date(2026, columns - 1, 1))).spans
    values = [D(amount)] * len(spans)
    row = answer.Months(spans, (None,) * len(spans), settled=False).row(values, D(amount), D(1))
    return row.split('class="cells', 1)[1].split('"', 1)[0]


def test_a_table_gives_up_its_columns_by_the_width_of_its_amounts() -> None:
    assert _sizes(4, "1226.62") == ""
    assert _sizes(4, "1250000.75") == " many"
    assert _sizes(6, "1226.62") == " many wide"
    assert _sizes(7, "1250000.75") == " many wide widest"


def test_the_figure_carries_its_own_width() -> None:
    short = answer.band([], answer=D(0), says="", settled=True, label="x")
    long = answer.band(
        [(D("-1250000.75"), "x")], answer=D("-1250000.75"), says="", settled=True, label="x"
    )
    widths = [float(html.split("--wide:", 1)[1].split('"', 1)[0]) for html in (short, long)]
    assert widths[0] < 5 < widths[1]


def test_light_text_stands_only_where_its_black_is_painted() -> None:
    """The figure is ink unless the one rule that paints the black names another color."""
    from ledger.ui.style import stylesheet

    sheet = stylesheet()
    painted = sheet.index("--on:var(--far-ink)")
    rule = sheet[sheet.rindex("}", 0, painted) + 1 : sheet.index("}", painted)]
    assert ".st-key-answered:has(.settled){" in rule
    assert "--behind:var(--far)" in rule and "var(--behind) var(--edge)" in rule
    assert ".settled .big{color:var(--on,var(--ink))}" in sheet
    elsewhere = sheet[: painted - 200] + sheet[sheet.index("}", painted) :]
    for color in ("color:var(--far-ink)", "color:var(--far-soft)", "background:var(--far)"):
        assert color not in elsewhere


@pytest.mark.parametrize(
    ("name", "label"),
    [
        ("*Gifts* $5 to $10", r"\*Gifts\* \$5 to \$10"),
        ("[Home](https://example.com)", r"\[Home\]\(https\:\/\/example\.com\)"),
        (":red[Loud] :material/home:", r"\:red\[Loud\] \:material\/home\:"),
        ("1. Rent\n# Big", r"1\. Rent \# Big"),
        ("Fun & <b>Games</b>", r"Fun \& \<b\>Games\<\/b\>"),
        ("in -> out :streamlit:", "in \\-\u2060\\> out \\:\u2060streamlit\\:"),
        ("\u98df\u7269 caf\u00e9", "\u98df\u7269 caf\u00e9"),
    ],
)
def test_a_name_from_the_ledger_is_never_read_as_markdown(name: str, label: str) -> None:
    assert rows.as_text(name) == label


def test_the_menu_holds_every_page_behind_six_words() -> None:
    source = (REPO_ROOT / "streamlit_app.py").read_text(encoding="utf-8")
    paths = [path for group in shell.MENU.values() for path in group]
    assert len(shell.MENU) == 6
    assert len(paths) == len(set(paths)) == 13
    for path in paths:
        assert f'url_path="{path}"' in source


def test_the_typeface_is_the_released_one_and_loads_nothing() -> None:
    assert {(face.family, face.weight) for face in FACES} == {
        (family, weight) for family in ("House Text", "House Display") for weight in (400, 600)
    }
    for face in FACES:
        content = base64.b64decode(face.woff2, validate=True)
        assert content.startswith(b"wOF2")
        assert hashlib.sha256(content).hexdigest() == face.sha256
    assert "http" not in font_faces()
    notices = REPO_ROOT / "docs/third-party-notices.md"
    linked = "../src/ledger/ui/LICENSE-HouseSerif"
    assert f"({linked})" in notices.read_text(encoding="utf-8")
    assert (notices.parent / linked).resolve() == REPO_ROOT / "src/ledger/ui/LICENSE-HouseSerif"
    assert "SIL Open Font License" in (REPO_ROOT / "src/ledger/ui/LICENSE-HouseSerif").read_text(
        encoding="utf-8"
    )


def test_long_keys_of_a_data_tree_wrap_instead_of_leaving_a_phone() -> None:
    from ledger.ui.style import stylesheet

    assert '[data-testid="stJson"]{overflow-wrap:anywhere}' in stylesheet()


def test_the_stylesheet_and_theme_fetch_nothing() -> None:
    from ledger.ui.style import stylesheet

    assert "http" not in stylesheet().replace("http://www.w3.org/2000/svg", "")
    assert "@import" not in stylesheet()
    assert "http" not in (REPO_ROOT / ".streamlit/config.toml").read_text(encoding="utf-8")
