"""The dashboard's answer band writes exact amounts and keeps its emphasis for settled ones."""

from __future__ import annotations

import base64
import hashlib
from datetime import date
from decimal import Decimal
from itertools import pairwise
from pathlib import Path

import pytest

from ledger.reporting.settlement import MissingStatement, PeriodSettlement
from ledger.ui import answer, shell
from ledger.ui.typeface import FACES, font_faces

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
    spans = tuple(answer.split_period(date(2026, 7, 1), date(2026, 8, 31)))
    # Even a caller that wrongly calls it settled gets no total and no emphasis.
    table = answer.Months(spans, (None, "Missing"), settled=True)
    values = (D("1"), D("2"))
    html = table.row(values, D("3"), D("3")) + table.foot("Food", values, D("3"))
    assert "3.00" not in html and html.count("No total") == 2
    assert "2.00" not in html and "<b>" not in html and 'class="bar"' not in html


def test_an_incomplete_month_keeps_what_is_known_and_says_so() -> None:
    spans = tuple(answer.split_period(date(2026, 7, 1), date(2026, 8, 31)))
    table = answer.Months(spans, (None, answer.INCOMPLETE), settled=False)
    html = table.head() + table.row((D("1"), D("2")), D("3"), D("3"))
    assert "August, incomplete" in html and "2.00" in html
    assert "3.00" not in html and html.count("No total") == 1


def test_names_from_statements_are_escaped() -> None:
    spans = tuple(answer.split_period(date(2026, 9, 1), date(2026, 9, 30)))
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
    gap = MissingStatement("private-slug-1234", "harbour", "2026-08")
    sentence = answer.missing_sentence(_settlement(missing=(gap,)))
    assert sentence == "Ledger has no August 2026 statement for Harbour. No total."
    assert "private-slug" not in sentence


@pytest.mark.parametrize(
    ("start", "end", "labels"),
    [
        (date(2026, 9, 1), date(2026, 9, 30), ["September"]),
        (date(2026, 7, 1), date(2026, 9, 30), ["July", "August", "September"]),
        (date(2026, 7, 12), date(2026, 8, 31), ["July 12 to 31", "August"]),
        (date(2025, 12, 1), date(2026, 1, 9), ["December, 2025", "January 1 to 9, 2026"]),
        (date(2026, 1, 1), date(2026, 8, 31), ["Jan to Mar", "Apr to Jun", "Jul to Aug"]),
        (date(2024, 2, 1), date(2026, 2, 28), ["2024", "2025", "2026"]),
    ],
)
def test_a_period_splits_into_parts_that_fit_and_lose_no_day(start, end, labels) -> None:
    spans = answer.split_period(start, end)
    assert [span.label for span in spans] == labels
    assert spans[0].start == start and spans[-1].end == end
    assert all((b.start - a.end).days == 1 for a, b in pairwise(spans))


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
    assert "SIL Open Font License" in (REPO_ROOT / "src/ledger/ui/LICENSE-HouseSerif").read_text(
        encoding="utf-8"
    )


def test_the_stylesheet_and_theme_fetch_nothing() -> None:
    from ledger.ui.style import stylesheet

    assert "http" not in stylesheet().replace("http://www.w3.org/2000/svg", "")
    assert "@import" not in stylesheet()
    assert "http" not in (REPO_ROOT / ".streamlit/config.toml").read_text(encoding="utf-8")
