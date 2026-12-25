"""The dashboard's frame: a six-word menu, the period, the page, and the local store.

The menu names what a reader looks for, and each word opens the first of its
pages. The page itself names the others, so all thirteen stay one press further
at most and none depends on a sidebar being open.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from contextvars import ContextVar
from dataclasses import dataclass
from html import escape
from typing import Any, Literal

import streamlit as st
from streamlit.delta_generator import DeltaGenerator

from ledger.ui.style import stylesheet

MENU: dict[str, tuple[str, ...]] = {
    "Overview": ("overview",),
    "Statements": ("import-center", "review"),
    "Spending": ("categories", "transactions"),
    "Accounts": ("accounts", "investments"),
    "Planning": ("insights", "budgets-goals", "plan-reconciliation", "proposals"),
    "Settings": ("rules", "admin-data"),
}
# These open with an answer, so their period stands beside the question.
ANSWER_PAGES = frozenset({"overview", "categories"})
# These list work, rules or records, and read no period.
UNDATED_PAGES = frozenset({"import-center", "review", "proposals", "rules"})
# Streamlit drops a control's value once a page doesn't draw it. The period
# belongs to the whole visit, so it is carried across the pages without one.
PERIOD_KEYS = ("period_preset", "custom_start_date", "custom_end_date")


@dataclass(frozen=True)
class Frame:
    """The places a page and the shared controls write to, in reading order."""

    head: DeltaGenerator
    choose: DeltaGenerator
    subject: DeltaGenerator
    period: DeltaGenerator
    answer: DeltaGenerator
    page: DeltaGenerator
    foot: DeltaGenerator


_FRAME: ContextVar[Frame | None] = ContextVar("ledger_frame", default=None)


def _new_frame(path: str, *, keyed: bool = True) -> Frame:
    def box(parent: Any, key: str, gap: Literal["medium"] | None = None) -> DeltaGenerator:
        return parent.container(key=key if keyed else None, gap=gap)

    if path in ANSWER_PAGES:
        head = box(st, "head")
        choose, fields, answer = _new_band(box, st)
        subject, period = box(fields, "subject"), box(fields, "period")
        page = box(st, "page")
    else:
        row = box(st, "title_row")
        head, period = box(row, "head"), box(row, "period")
        page = box(st, "page", "medium")
        choose = subject = answer = page
    return Frame(head, choose, subject, period, answer, page, box(box(st, "foot"), "foot_row"))


def _new_band(box: Callable[..., DeltaGenerator], parent: Any) -> tuple[DeltaGenerator, ...]:
    band = box(parent, "answered")
    ask = box(band, "ask")
    choose, fields = box(ask, "choose"), box(ask, "fields")
    return choose, fields, box(band, "answer")


def frame(path: str = "") -> Frame:
    """This run's frame. A page or a context built on its own gets a plain one."""
    return _FRAME.get() or _new_frame(path, keyed=False)


def say_instead(title: str, will_stand: str, next_step: str) -> DeltaGenerator:
    """Say in the band what is not there yet. Returns the place for the one action."""
    current = frame()
    choose, answer = current.choose, current.answer
    if answer is current.page:
        choose, _fields, answer = _new_band(
            lambda parent, key, gap=None: parent.container(key=key, gap=gap), current.page
        )
    choose.html(f'<h1 class="title">{escape(title)}</h1>')
    answer.html(
        f'<section class="sum-band open"><ul class="from words"><li><span></span>'
        f'<span>{escape(will_stand)}</span></li></ul><div class="far">'
        f'<div class="then level"><p>{escape(next_step)}</p></div></div></section>'
    )
    return answer.container(key="act", gap=None)


def begin(pages: Mapping[str, Any], path: str) -> Frame:
    """Draw the menu and hand out this run's frame."""
    for key in PERIOD_KEYS:
        if key in st.session_state:
            st.session_state[key] = st.session_state[key]
    menu(pages, path)
    created = _new_frame(path)
    _FRAME.set(created)
    return created


def end() -> None:
    _FRAME.set(None)


def draw_style() -> None:
    st.html(f"<style>{stylesheet()}</style>")


def section_of(path: str) -> str | None:
    return next((word for word, paths in MENU.items() if path in paths), None)


def menu(pages: Mapping[str, Any], path: str) -> None:
    """Six words, and under them the pages behind the current one when it has several."""
    here = section_of(path)
    with st.container(key="menu", gap=None):
        st.html('<p class="wordmark">Ledger</p>')
        with st.container(key="menu_words", horizontal=True, gap=None):
            for word, paths in MENU.items():
                _menu_link(pages[paths[0]], word, current=word == here, key=f"word_{paths[0]}")
        siblings = MENU[here] if here else ()
        if len(siblings) > 1:
            with st.container(key="menu_pages", horizontal=True, gap=None):
                for sibling in siblings:
                    page = pages[sibling]
                    _menu_link(page, page.title, current=sibling == path, key=f"page_{sibling}")


def _menu_link(page: Any, label: str, *, current: bool, key: str) -> None:
    with st.container(key=f"menu_{'here' if current else 'there'}_{key}", gap=None):
        st.page_link(page, label=label)


__all__ = [
    "ANSWER_PAGES",
    "MENU",
    "UNDATED_PAGES",
    "Frame",
    "begin",
    "draw_style",
    "end",
    "frame",
    "menu",
    "say_instead",
    "section_of",
]
