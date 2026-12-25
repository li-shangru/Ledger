"""Ledger Streamlit entrypoint."""

from __future__ import annotations

_UI_EXTRA_HELP = (
    "The Ledger UI requires the optional 'ui' extra (streamlit + plotly). Install it with:\n"
    "    pip install -e '.[ui]'\n"
    "(or 'uv pip install -e .[ui]'), then re-run the Streamlit app."
)

try:
    # Both streamlit and plotly (imported transitively via ledger.ui.pages) ship in the
    # 'ui' extra, so guard the whole UI import block: a missing OR partial ui install
    # then fails with actionable guidance rather than a raw ModuleNotFoundError.
    import streamlit as st

    from ledger.ui import shell
    from ledger.ui.context import build_app_context, choose_default_page
    from ledger.ui.icon import TAB_ICON
    from ledger.ui.pages import (
        accounts,
        admin_data,
        budgets_goals,
        categories,
        import_center,
        insights,
        investments,
        overview,
        plan_reconciliation,
        proposals,
        review_queue,
        rules_settings,
        transactions,
    )
except ImportError as exc:  # pragma: no cover - exercised via subprocess test
    # ImportError (not just ModuleNotFoundError, its subclass): a partial/broken ui
    # install -- a C-extension load failure, a "cannot import name X" -- raises a plain
    # ImportError, which must still surface the actionable message, not a raw traceback.
    raise SystemExit(_UI_EXTRA_HELP) from exc


def configure_page() -> None:
    st.set_page_config(
        page_title="Ledger",
        page_icon=TAB_ICON,
        layout="wide",
        initial_sidebar_state="collapsed",
    )

    shell.draw_style()


def main() -> None:
    configure_page()

    def render_data_page(renderer) -> None:
        if not ctx.stats["total_transactions"]:
            shell.say_instead(
                "No entries yet",
                "What came in, what went out and what is left will stand here.",
                "Import your first statement.",
            ).page_link(page_by_path["import-center"], label="Open Import Center")
            return
        renderer(ctx)

    def open_landing_page() -> None:
        landing = choose_default_page(
            ctx.pending_reviews, has_transactions=bool(ctx.stats["total_transactions"])
        )
        st.switch_page(page_by_path[landing])

    pages = {
        "Work": [
            st.Page(
                lambda: import_center.render(ctx),
                title="Import Center",
                icon=":material/upload_file:",
                url_path="import-center",
            ),
            st.Page(
                lambda: review_queue.render(ctx),
                title="Review Queue",
                icon=":material/rate_review:",
                url_path="review",
            ),
            st.Page(
                lambda: transactions.render(ctx),
                title="Transactions",
                icon=":material/search:",
                url_path="transactions",
            ),
        ],
        "Dashboard": [
            st.Page(
                lambda: render_data_page(overview.render),
                title="Overview",
                icon=":material/monitoring:",
                url_path="overview",
            ),
            st.Page(
                lambda: render_data_page(categories.render),
                title="Categories",
                icon=":material/category:",
                url_path="categories",
            ),
            st.Page(
                lambda: render_data_page(accounts.render),
                title="Accounts",
                icon=":material/account_balance:",
                url_path="accounts",
            ),
            st.Page(
                lambda: investments.render(ctx),
                title="Investments",
                icon=":material/candlestick_chart:",
                url_path="investments",
            ),
        ],
        "Planning": [
            st.Page(
                lambda: render_data_page(insights.render),
                title="Insights",
                icon=":material/insights:",
                url_path="insights",
            ),
            st.Page(
                lambda: render_data_page(budgets_goals.render),
                title="Budgets / Goals",
                icon=":material/savings:",
                url_path="budgets-goals",
            ),
            st.Page(
                lambda: plan_reconciliation.render(ctx),
                title="Plan versus actual",
                icon=":material/compare_arrows:",
                url_path="plan-reconciliation",
            ),
            st.Page(
                lambda: proposals.render(ctx),
                title="Proposals",
                icon=":material/fact_check:",
                url_path="proposals",
            ),
        ],
        "Settings": [
            st.Page(
                lambda: rules_settings.render(ctx),
                title="Rules / Settings",
                icon=":material/tune:",
                url_path="rules",
            ),
            st.Page(
                lambda: admin_data.render(ctx),
                title="Admin / Data",
                icon=":material/database:",
                url_path="admin-data",
            ),
        ],
    }

    page_by_path = {page.url_path: page for group in pages.values() for page in group}
    st.session_state["ledger_pages"] = page_by_path
    # Keep every named URL stable as review/import state changes. Only the hidden
    # root route redirects to the current landing page.
    pages["Work"].insert(
        0, st.Page(open_landing_page, title="Home", default=True, visibility="hidden")
    )
    selected = st.navigation(pages, position="hidden")
    # The menu and the frame come first, because the context below draws the
    # period and the database into them before the page itself runs.
    frame = shell.begin(page_by_path, selected.url_path)
    try:
        ctx = build_app_context(frame, dated=selected.url_path not in shell.UNDATED_PAGES)
        with frame.page:
            selected.run()
    finally:
        shell.end()


if __name__ == "__main__":
    main()
