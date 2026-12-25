"""Rows, inline links and sections that open on request, shared by the redrawn pages."""

from __future__ import annotations

import re
from collections.abc import Callable, Mapping
from html import escape
from typing import Any

import streamlit as st
from streamlit.delta_generator import DeltaGenerator

from ledger.reporting.settlement import PeriodSettlement
from ledger.ui import answer
from ledger.ui.navigation import BriefContext, register_brief_link

COUNTED_COST = "True cost is what you spent, less what was refunded or paid back to you."
COUNTED_CURRENCY = "Canadian dollars only. Transfers between your accounts aren\u2019t counted."
HOW = "How each amount is worked out"


# Every ASCII punctuation mark can carry meaning in the Markdown of a Streamlit label:
# emphasis, links, math between dollar signs, and :color[text] or :material/icon:.
_MARKS = re.compile(r"([!-/:-@\[-`{-~])")
# Streamlit also turns typed arrows and :streamlit: into signs after the escapes are
# gone. A word joiner, which shows nothing, keeps the pair apart.
_TYPED_SIGNS = re.compile(r"(?<=[-<>~])(?=[-=>])|(?<=:)(?=streamlit:)")


def as_text(value: str) -> str:
    """A name from the ledger, for a Streamlit label that would read it as Markdown."""
    parted = _TYPED_SIGNS.sub("\u2060", " ".join(value.split()))
    return _MARKS.sub(r"\\\1", parted)


def sentences(place: Any, *texts: str) -> None:
    for text in texts:
        place.html(f"<p>{escape(text)}</p>")


def row(place: Any, key: str, label: str) -> DeltaGenerator:
    """One hairline, the name on the left. Returns the right side."""
    outer = place.container(key=f"row_{key}", gap=None)
    outer.html(f"<h2>{escape(label)}</h2>")
    return outer.container(key=f"said_{key}", gap=None)


def link_to(place: Any, path: str, label: str, context: BriefContext | None = None) -> bool:
    """Link to another page when the dashboard's shell is running. The context stays
    in the session; only its one-shot token reaches the address. ``label`` is plain text."""
    page = st.session_state.get("ledger_pages", {}).get(path)
    if page is None:
        return False
    place.page_link(
        page, label=as_text(label), query_params=register_brief_link(context) if context else None
    )
    return True


# Doubts that another statement, or an older one, could end today.
_MORE_STATEMENTS = frozenset(
    {
        "no_records",
        "before_first",
        "dormant",
        "irregular",
        "short_history",
        "uncovered",
        "month_only",
    }
)


def settling_action(place: Any, settlement: PeriodSettlement) -> None:
    """The one step that would settle an open answer, if the dashboard has one."""
    action = place.container(key="act", gap=None)
    groups = settlement.waiting_groups
    if settlement.missing:
        link_to(action, "import-center", "Import a statement")
    elif groups:
        link_to(action, "review", f"Review the {groups} groups" if groups > 1 else "Review it")
    elif settlement.unverified in _MORE_STATEMENTS:
        link_to(action, "import-center", "Add statements")


def settled_words(settlement: PeriodSettlement, what: str) -> str:
    """``what`` names the amount and its dates; the rest says how far to trust it."""
    reason = answer.open_reason(settlement)
    if reason is None:
        return f"{what}. No gap found in your statements, and nothing waits for your review."
    return f"{what}. {reason}"


def toggle(state: str, name: str) -> None:
    st.session_state[state] = None if st.session_state.get(state) == name else name


def opener(place: Any, state: str, name: str) -> None:
    """Words that open a section, and close it again."""
    place.button(name, type="tertiary", key=f"{state}_{name}", on_click=toggle, args=(state, name))


def openers(place: Any, state: str, names: list[str]) -> None:
    links = place.container(key=f"links_{state}", horizontal=True, gap=None)
    for name in names:
        opener(links, state, name)


def opened_section(place: Any, state: str, sections: Mapping[str, Callable[[], None]]) -> None:
    """Draw only the section that is open, so a closed one costs no query."""
    name = st.session_state.get(state)
    if not isinstance(name, str) or name not in sections:
        return
    with place.container(key="section_opened", gap=None):
        st.html(f"<h2>{escape(name)}</h2>")
        sections[name]()


__all__ = [
    "as_text",
    "COUNTED_COST",
    "COUNTED_CURRENCY",
    "HOW",
    "link_to",
    "opened_section",
    "opener",
    "openers",
    "row",
    "sentences",
    "settled_words",
    "settling_action",
    "toggle",
]
