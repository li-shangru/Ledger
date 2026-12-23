"""Ledger-first, crash-recoverable application of deferred proposals."""

from __future__ import annotations

import json
import sqlite3
import subprocess
import sys
from contextlib import closing
from pathlib import Path

import pytest
from test_review_teach import RAW_TEXT, _insert_txn, _merchant_rules, _seed_config, _staged_run
from test_statement_coverage import _patch_repair_dependencies, _repair_options

from ledger.config.repository import SQLiteConfigRepository
from ledger.config.schemas import (
    CategoriesConfig,
    CategoryRule,
    MerchantRule,
    MerchantRulesConfig,
)
from ledger.core.results import RunResult
from ledger.imports.pdf.readiness import (
    LiveMutationDuringOpenImportRefused,
    _selected_table_fingerprint,
)
from ledger.proposals import (
    ProposalRestoreError,
    ProposalService,
    StalePreviewError,
    UndoConflictError,
)
from ledger.repair.statements import StatementRepairService
from ledger.storage.database import init_database
from ledger.utils.dates import naive_utc_now
from ledger.utils.hashing import stable_id

_MUTATED_TABLES = {
    "transactions",
    "merchant_rules",
    "merchant_rule_patterns",
    "category_config",
    "category_merchants",
}


def _setup(tmp_path: Path) -> tuple[Path, Path, ProposalService, str]:
    data_dir = tmp_path / "data"
    data_dir.mkdir(mode=0o700)
    ledger_db = data_dir / "ledger.db"
    proposals_db = data_dir / "proposals.db"
    init_database(ledger_db)
    _seed_config(ledger_db)
    _insert_txn(ledger_db, "txn-proposal")
    service = ProposalService(proposals_db)
    proposal = service.file_merchant_rule(
        merchant_norm="DEMO FERN",
        pattern="MEALCO",
        category="Dining",
        evidence_id="d" * 40,
    )
    return ledger_db, proposals_db, service, proposal.proposal_id


def _apply(
    service: ProposalService,
    proposal_id: str,
    ledger_db: Path,
    *,
    backup_dir: Path | None = None,
) -> RunResult:
    """Apply exactly what a fresh preview shows, as an operator does."""
    preview = service.preview_proposal(proposal_id, ledger_db=ledger_db)
    return service.apply_proposal(
        proposal_id,
        ledger_db=ledger_db,
        expected_preview_revision=preview.preview_revision or "",
        backup_dir=backup_dir,
    )


def _audit_rows(db_path: Path, operation: str) -> list[sqlite3.Row]:
    with closing(sqlite3.connect(db_path)) as connection:
        connection.row_factory = sqlite3.Row
        return connection.execute(
            "select * from db_operation_audit where operation = ? order by id",
            (operation,),
        ).fetchall()


def _transaction(db_path: Path) -> sqlite3.Row:
    with closing(sqlite3.connect(db_path)) as connection:
        connection.row_factory = sqlite3.Row
        return connection.execute(
            "select * from transactions where txn_id = 'txn-proposal'"
        ).fetchone()


def test_apply_backs_up_then_commits_rule_transaction_and_stable_audit(
    tmp_path: Path,
) -> None:
    ledger_db, _proposals_db, service, proposal_id = _setup(tmp_path)
    backup_dir = tmp_path / "backups"

    result = _apply(service, proposal_id, ledger_db, backup_dir=backup_dir)

    assert result.ok, result.errors
    assert service.show_proposal(proposal_id).status == "applied"
    assert _merchant_rules(ledger_db)["DEMO FERN"] == (
        "Dining",
        ["MEALCO"],
        False,
    )
    row = _transaction(ledger_db)
    assert (
        row["merchant"],
        row["category"],
        row["merchant_confidence"],
        row["category_confidence"],
    ) == ("DEMO FERN", "Dining", "rule", "rule")

    [audit] = _audit_rows(ledger_db, "proposal_apply")
    details = json.loads(audit["details"])
    assert details["proposal_id"] == proposal_id
    assert details["idempotency_key"] == stable_id("proposal_apply", proposal_id)
    assert details["evidence_id"] == "d" * 40
    [backup_audit] = _audit_rows(ledger_db, "backup")
    backup_path = Path(backup_audit["artifact_path"])
    assert backup_path.parent == backup_dir
    assert backup_path.exists()
    assert "DEMO FERN" not in _merchant_rules(backup_path)
    assert _transaction(backup_path)["category"] == "Other"


def test_apply_preserves_existing_merchant_spend_semantics(tmp_path: Path) -> None:
    ledger_db, _proposals_db, service, proposal_id = _setup(tmp_path)
    SQLiteConfigRepository(ledger_db).replace_from_configs(
        MerchantRulesConfig(
            version="test",
            rules=[
                MerchantRule(
                    merchant_norm="DEMO FERN",
                    category="Investing",
                    patterns=["DEMO FERN"],
                    exclude_from_spending=True,
                )
            ],
        ),
        CategoriesConfig(
            version="test",
            default_category="Other",
            categories=[
                CategoryRule(name="Other"),
                CategoryRule(name="Dining"),
                CategoryRule(name="Investing", exclude_from_spending=True),
            ],
        ),
    )

    result = _apply(service, proposal_id, ledger_db)

    assert result.ok, result.errors
    assert _merchant_rules(ledger_db)["DEMO FERN"] == (
        "Dining",
        ["DEMO FERN", "MEALCO"],
        True,
    )
    assert bool(_transaction(ledger_db)["exclude_from_spending"]) is True


def test_apply_revalidates_live_config_and_refuses_drift_before_backup(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    ledger_db, _proposals_db, service, proposal_id = _setup(tmp_path)
    SQLiteConfigRepository(ledger_db).replace_from_configs(
        MerchantRulesConfig(
            version="changed",
            rules=[
                MerchantRule(
                    merchant_norm="PLACEHOLDER",
                    category="Other",
                    patterns=["ZZZ_MATCHES_NOTHING"],
                )
            ],
        ),
        CategoriesConfig(
            version="changed",
            default_category="Other",
            categories=[CategoryRule(name="Other")],
        ),
    )
    before = _selected_table_fingerprint(ledger_db, _MUTATED_TABLES)
    backup_called = False

    def fail_if_called(*_args, **_kwargs):
        nonlocal backup_called
        backup_called = True
        raise AssertionError("backup must not run for an invalid live target")

    monkeypatch.setattr("ledger.proposals.service.backup_database", fail_if_called)

    result = _apply(service, proposal_id, ledger_db)

    assert result.status == "validation_failed"
    assert not result.ok
    assert not backup_called
    assert _selected_table_fingerprint(ledger_db, _MUTATED_TABLES) == before
    assert not _audit_rows(ledger_db, "proposal_apply")
    assert service.show_proposal(proposal_id).status == "pending"


def test_backup_failure_aborts_before_any_ledger_write(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    ledger_db, _proposals_db, service, proposal_id = _setup(tmp_path)
    before = _selected_table_fingerprint(ledger_db, _MUTATED_TABLES)
    now = naive_utc_now()
    monkeypatch.setattr(
        "ledger.proposals.service.backup_database",
        lambda *_args, **_kwargs: RunResult(
            status="failed",
            started_at=now,
            finished_at=now,
            errors=["synthetic backup refusal"],
        ),
    )

    result = _apply(service, proposal_id, ledger_db)

    assert result.status == "backup_failed"
    assert _selected_table_fingerprint(ledger_db, _MUTATED_TABLES) == before
    assert not _audit_rows(ledger_db, "proposal_apply")
    assert service.show_proposal(proposal_id).status == "pending"


def test_failed_ledger_mutation_restores_backup_and_keeps_proposal_pending(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    ledger_db, _proposals_db, service, proposal_id = _setup(tmp_path)
    before = _selected_table_fingerprint(ledger_db, _MUTATED_TABLES)
    restored: list[tuple[Path, Path]] = []
    from ledger.proposals import service as proposal_service

    real_restore = proposal_service.restore_database

    def restore(snapshot: Path, target: Path) -> Path:
        restored.append((snapshot, target))
        return real_restore(snapshot, target)

    def break_after_config(*_args, **_kwargs):
        raise RuntimeError("synthetic rule-application failure")

    monkeypatch.setattr(proposal_service, "restore_database", restore)
    monkeypatch.setattr(proposal_service, "_apply_rules_in_connection", break_after_config)

    with pytest.raises(RuntimeError, match="synthetic rule-application failure"):
        _apply(service, proposal_id, ledger_db)

    assert len(restored) == 1
    assert restored[0][0].exists()
    assert restored[0][1] == ledger_db
    assert _selected_table_fingerprint(ledger_db, _MUTATED_TABLES) == before
    assert service.show_proposal(proposal_id).status == "pending"


def test_restore_failure_is_surfaced_without_claiming_rollback(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    ledger_db, _proposals_db, service, proposal_id = _setup(tmp_path)
    from ledger.proposals import service as proposal_service

    monkeypatch.setattr(
        proposal_service,
        "_apply_rules_in_connection",
        lambda *_args, **_kwargs: (_ for _ in ()).throw(RuntimeError("mutation failed")),
    )
    monkeypatch.setattr(
        proposal_service,
        "restore_database",
        lambda *_args, **_kwargs: (_ for _ in ()).throw(OSError("restore failed")),
    )

    with pytest.raises(ProposalRestoreError) as error:
        _apply(service, proposal_id, ledger_db)

    assert isinstance(error.value.__cause__, OSError)
    assert service.show_proposal(proposal_id).status == "pending"


def test_crash_after_ledger_commit_recovers_once_by_audit_key(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    ledger_db, proposals_db, service, proposal_id = _setup(tmp_path)
    real_mark = service._mark_applied
    monkeypatch.setattr(
        service,
        "_mark_applied",
        lambda _proposal_id: (_ for _ in ()).throw(RuntimeError("synthetic mark crash")),
    )

    with pytest.raises(RuntimeError, match="synthetic mark crash"):
        _apply(service, proposal_id, ledger_db)

    assert service.show_proposal(proposal_id).status == "pending"
    assert len(_audit_rows(ledger_db, "proposal_apply")) == 1
    committed_tables = _selected_table_fingerprint(ledger_db, _MUTATED_TABLES)
    committed_backups = len(_audit_rows(ledger_db, "backup"))

    monkeypatch.setattr(service, "_mark_applied", real_mark)
    retry = _apply(ProposalService(proposals_db), proposal_id, ledger_db)

    assert retry.ok
    assert retry.details["recovered_from_audit"] is True
    assert ProposalService(proposals_db).show_proposal(proposal_id).status == "applied"
    assert _selected_table_fingerprint(ledger_db, _MUTATED_TABLES) == committed_tables
    assert len(_audit_rows(ledger_db, "proposal_apply")) == 1
    assert len(_audit_rows(ledger_db, "backup")) == committed_backups


def test_manual_transaction_override_is_never_rewritten_by_apply(tmp_path: Path) -> None:
    ledger_db, _proposals_db, service, proposal_id = _setup(tmp_path)
    with closing(sqlite3.connect(ledger_db)) as connection, connection:
        connection.execute(
            """
            update transactions
            set merchant = 'OWNER CHOICE', category = 'Other',
                merchant_confidence = 'manual', category_confidence = 'manual'
            where txn_id = 'txn-proposal'
            """
        )

    result = _apply(service, proposal_id, ledger_db)

    assert result.ok
    row = _transaction(ledger_db)
    assert (row["merchant"], row["category"]) == ("OWNER CHOICE", "Other")
    assert RAW_TEXT in row["description"]


def test_apply_refuses_an_open_import_before_backup(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _runs_dir, _run_dir, _staging_db, ledger_db = _staged_run(tmp_path)
    service = ProposalService(ledger_db.parent / "proposals.db")
    proposal = service.file_merchant_rule(
        merchant_norm="DEMO FERN",
        pattern="MEALCO",
        category="Dining",
        evidence_id="c" * 40,
    )
    backup_called = False

    def fail_if_called(*_args, **_kwargs):
        nonlocal backup_called
        backup_called = True
        raise AssertionError("backup must follow the open-import refusal")

    monkeypatch.setattr("ledger.proposals.service.backup_database", fail_if_called)

    with pytest.raises(LiveMutationDuringOpenImportRefused):
        _apply(service, proposal.proposal_id, ledger_db)

    assert not backup_called
    assert service.show_proposal(proposal.proposal_id).status == "pending"
    assert not _audit_rows(ledger_db, "proposal_apply")


def test_statement_repair_carries_proposal_apply_audit_forward(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    pdf_dir = tmp_path / "pdfs"
    pdf_dir.mkdir()
    (pdf_dir / "dummy.pdf").write_bytes(b"%PDF-1.4 synthetic")
    ledger_db = tmp_path / "ledger.db"
    init_database(ledger_db)
    audit_key = stable_id("proposal_apply", "synthetic-proposal")
    with closing(sqlite3.connect(ledger_db)) as connection, connection:
        connection.execute(
            """
            insert into db_operation_audit (
                id, operation, status, started_at, finished_at, db_path,
                artifact_path, counts, warnings, errors, details
            ) values (4242, 'proposal_apply', 'success', ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                "2026-08-12 10:00:00",
                "2026-08-12 10:00:01",
                str(ledger_db),
                str(tmp_path / "backups" / "pre-proposal.db"),
                json.dumps({"transactions_updated": 1}),
                "[]",
                "[]",
                json.dumps({"idempotency_key": audit_key}),
            ),
        )
    _patch_repair_dependencies(monkeypatch)

    result = StatementRepairService().run(_repair_options(tmp_path, pdf_dir, dry_run=False))

    assert result.status == "success", result.summary
    with closing(sqlite3.connect(ledger_db)) as connection:
        connection.row_factory = sqlite3.Row
        carried = connection.execute("select * from db_operation_audit where id = 4242").fetchone()
    assert carried is not None
    assert carried["operation"] == "proposal_apply"
    assert json.loads(carried["details"])["idempotency_key"] == audit_key


def _teach(ledger_db: Path, *, category: str, patterns: list[str]) -> None:
    """Edit the DEMO FERN rule the way an operator edits it after an application."""
    repo = SQLiteConfigRepository(ledger_db)
    merchants = repo.load_merchant_rules()
    rules = [rule for rule in merchants.rules if rule.merchant_norm != "DEMO FERN"]
    rules.append(MerchantRule(merchant_norm="DEMO FERN", category=category, patterns=patterns))
    repo.replace_from_configs(
        MerchantRulesConfig(version="edited", rules=rules), repo.load_taxonomy()
    )


def test_preview_shows_the_exact_change_and_writes_nothing(tmp_path: Path) -> None:
    ledger_db, _proposals_db, service, proposal_id = _setup(tmp_path)
    before = ledger_db.read_bytes()

    preview = service.preview_proposal(proposal_id, ledger_db=ledger_db)

    assert preview.can_apply and not preview.can_undo and not preview.recovery_required
    assert preview.rule_before is None
    assert preview.rule_after == {
        "merchant_norm": "DEMO FERN",
        "category": "Dining",
        "patterns": ["MEALCO"],
        "exclude_from_spending": False,
    }
    assert preview.transactions_updated == 1
    [change] = preview.transaction_changes
    assert change["before"]["category"] == "Other"
    assert change["after"]["category"] == "Dining"
    assert ledger_db.read_bytes() == before
    assert service.show_proposal(proposal_id).status == "pending"
    again = service.preview_proposal(proposal_id, ledger_db=ledger_db)
    assert again.preview_revision == preview.preview_revision


@pytest.mark.parametrize("drift", ["transaction", "rule"])
def test_apply_refuses_anything_but_the_reviewed_preview(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, drift: str
) -> None:
    ledger_db, _proposals_db, service, proposal_id = _setup(tmp_path)
    reviewed = service.preview_proposal(proposal_id, ledger_db=ledger_db).preview_revision
    assert reviewed is not None
    if drift == "transaction":
        _insert_txn(ledger_db, "txn-arrived-after-review")
    else:
        _teach(ledger_db, category="Other", patterns=["ZZZ_MATCHES_NOTHING"])
    before = _selected_table_fingerprint(ledger_db, _MUTATED_TABLES)
    monkeypatch.setattr(
        "ledger.proposals.service.backup_database",
        lambda *_args, **_kwargs: pytest.fail("a stale preview must be refused before the backup"),
    )

    with pytest.raises(StalePreviewError):
        service.apply_proposal(proposal_id, ledger_db=ledger_db, expected_preview_revision=reviewed)

    assert _selected_table_fingerprint(ledger_db, _MUTATED_TABLES) == before
    assert service.show_proposal(proposal_id).status == "pending"


def test_change_racing_the_backup_is_refused_and_never_erased(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A write that lands between review and commit survives the refusal."""
    ledger_db, _proposals_db, service, proposal_id = _setup(tmp_path)
    from ledger.proposals import service as proposal_service

    real_backup = proposal_service.backup_database

    def backup_then_race(*args, **kwargs):
        result = real_backup(*args, **kwargs)
        with closing(sqlite3.connect(ledger_db)) as connection, connection:
            connection.execute(
                "update transactions set category = 'Dining', category_confidence = 'manual'"
            )
        return result

    monkeypatch.setattr(proposal_service, "backup_database", backup_then_race)

    with pytest.raises(StalePreviewError):
        _apply(service, proposal_id, ledger_db)

    row = _transaction(ledger_db)
    assert (row["category"], row["category_confidence"]) == ("Dining", "manual")
    assert "DEMO FERN" not in _merchant_rules(ledger_db)


def test_undo_restores_the_exact_rules_and_transactions(tmp_path: Path) -> None:
    ledger_db, _proposals_db, service, proposal_id = _setup(tmp_path)
    rules = _merchant_rules(ledger_db)
    row = dict(_transaction(ledger_db))
    categories = SQLiteConfigRepository(ledger_db).load_categories()
    assert _apply(service, proposal_id, ledger_db).ok
    assert dict(_transaction(ledger_db)) != row
    assert service.preview_proposal(proposal_id, ledger_db=ledger_db).can_undo

    result = service.undo_proposal(proposal_id, ledger_db=ledger_db)

    assert result.ok, result.errors
    assert result.counts == {"transactions_restored": 1, "transactions_kept": 0}
    assert _merchant_rules(ledger_db) == rules
    assert dict(_transaction(ledger_db)) == row
    assert SQLiteConfigRepository(ledger_db).load_categories() == categories
    assert service.show_proposal(proposal_id).status == "undone"
    assert len(_audit_rows(ledger_db, "proposal_undo")) == 1
    assert len(_audit_rows(ledger_db, "backup")) == 2

    replay = service.undo_proposal(proposal_id, ledger_db=ledger_db)
    assert replay.ok and replay.details["recovered_from_audit"] is True
    assert len(_audit_rows(ledger_db, "proposal_undo")) == 1
    reapplied = service.apply_proposal(
        proposal_id, ledger_db=ledger_db, expected_preview_revision="0" * 64
    )
    assert reapplied.status == "invalid_status"


def test_undo_puts_back_an_edited_rule_and_a_category_listing(tmp_path: Path) -> None:
    """An existing rule returns as it was; an unruled merchant returns to its category."""
    ledger_db, _proposals_db, service, first = _setup(tmp_path)
    repo = SQLiteConfigRepository(ledger_db)
    taxonomy = repo.load_taxonomy()
    listed = [
        category.model_copy(update={"merchants": ["ALPHA", "DEMO FERN", "OMEGA"]})
        if category.name == "Other"
        else category
        for category in taxonomy.categories
    ]
    repo.replace_from_configs(
        repo.load_merchant_rules(), taxonomy.model_copy(update={"categories": listed})
    )
    before = repo.load_categories()

    assert _apply(service, first, ledger_db).ok
    rule_after_first = _merchant_rules(ledger_db)["DEMO FERN"]
    second = service.file_merchant_rule(
        merchant_norm="demo fern", pattern="FERNERY", category="Other", evidence_id="e" * 40
    ).proposal_id
    assert _apply(service, second, ledger_db).ok
    assert _merchant_rules(ledger_db)["DEMO FERN"] == ("Other", ["MEALCO", "FERNERY"], False)

    with pytest.raises(UndoConflictError):
        service.undo_proposal(first, ledger_db=ledger_db)
    assert service.undo_proposal(second, ledger_db=ledger_db).ok
    assert _merchant_rules(ledger_db)["DEMO FERN"] == rule_after_first
    assert _transaction(ledger_db)["category"] == "Dining"
    assert service.undo_proposal(first, ledger_db=ledger_db).ok
    assert repo.load_categories() == before


def test_undo_keeps_a_transaction_the_operator_edited_since(tmp_path: Path) -> None:
    ledger_db, _proposals_db, service, proposal_id = _setup(tmp_path)
    assert _apply(service, proposal_id, ledger_db).ok
    with closing(sqlite3.connect(ledger_db)) as connection, connection:
        connection.execute(
            "update transactions set merchant = 'OWNER CHOICE', merchant_confidence = 'manual'"
        )
    _insert_txn(ledger_db, "txn-imported-later")

    result = service.undo_proposal(proposal_id, ledger_db=ledger_db)

    assert result.counts == {"transactions_restored": 0, "transactions_kept": 1}
    assert _transaction(ledger_db)["merchant"] == "OWNER CHOICE"
    assert "DEMO FERN" not in _merchant_rules(ledger_db)
    with closing(sqlite3.connect(ledger_db)) as connection:
        assert connection.execute("select count(*) from transactions").fetchone() == (2,)


def test_undo_refuses_to_lose_a_later_rule_edit(tmp_path: Path) -> None:
    ledger_db, _proposals_db, service, proposal_id = _setup(tmp_path)
    assert _apply(service, proposal_id, ledger_db).ok
    _teach(ledger_db, category="Dining", patterns=["MEALCO", "OPERATOR ADDED"])
    before = _selected_table_fingerprint(ledger_db, _MUTATED_TABLES)

    preview = service.preview_proposal(proposal_id, ledger_db=ledger_db)
    assert not preview.can_undo and preview.validation_errors
    with pytest.raises(UndoConflictError):
        service.undo_proposal(proposal_id, ledger_db=ledger_db)

    assert _selected_table_fingerprint(ledger_db, _MUTATED_TABLES) == before
    assert service.show_proposal(proposal_id).status == "applied"


def test_undo_refuses_while_a_later_proposal_builds_on_the_same_transactions(
    tmp_path: Path,
) -> None:
    """Catch two undos in the wrong order bringing back the first proposal's values."""
    ledger_db, _proposals_db, service, first = _setup(tmp_path)
    original = dict(_transaction(ledger_db))
    assert _apply(service, first, ledger_db).ok
    # An earlier rule for another merchant takes over the same transaction.
    second = service.file_merchant_rule(
        merchant_norm="PLACEHOLDER", pattern="TESTVILLE", category="Other", evidence_id="e" * 40
    ).proposal_id
    assert _apply(service, second, ledger_db).ok
    assert _transaction(ledger_db)["merchant"] == "PLACEHOLDER"
    before = _selected_table_fingerprint(ledger_db, _MUTATED_TABLES)

    assert not service.preview_proposal(first, ledger_db=ledger_db).can_undo
    with pytest.raises(UndoConflictError):
        service.undo_proposal(first, ledger_db=ledger_db)
    assert _selected_table_fingerprint(ledger_db, _MUTATED_TABLES) == before

    assert service.undo_proposal(second, ledger_db=ledger_db).ok
    assert service.undo_proposal(first, ledger_db=ledger_db).ok
    assert dict(_transaction(ledger_db)) == original


def test_undo_refuses_while_the_same_rule_was_applied_again_later(tmp_path: Path) -> None:
    """Catch a duplicate proposal left applied, and stuck, after its rule was removed."""
    ledger_db, _proposals_db, service, first = _setup(tmp_path)
    original = _merchant_rules(ledger_db)
    assert _apply(service, first, ledger_db).ok
    _insert_txn(ledger_db, "txn-imported-later")
    second = service.file_merchant_rule(
        merchant_norm="demo fern", pattern="MEALCO", category="Dining", evidence_id="e" * 40
    ).proposal_id
    assert _apply(service, second, ledger_db).ok

    with pytest.raises(UndoConflictError):
        service.undo_proposal(first, ledger_db=ledger_db)

    assert service.undo_proposal(second, ledger_db=ledger_db).ok
    assert service.undo_proposal(first, ledger_db=ledger_db).ok
    assert _merchant_rules(ledger_db) == original


_KILLED_WRITER = """
import json, os, sys
from pathlib import Path
import ledger.proposals.service as implementation

request = json.load(sys.stdin)
name = request["killed_in"]
original = getattr(implementation, name)

def killed(connection, *args):
    connection.execute("PRAGMA cache_size=1")
    connection.execute("PRAGMA cache_spill=ON")
    original(connection, *args)
    connection.execute("create table synthetic_spill as select zeroblob(400000) as filler")
    os._exit(73)

setattr(implementation, name, killed)
service = implementation.ProposalService(Path(request["store"]))
getattr(service, request["method"])(
    request["proposal_id"], ledger_db=Path(request["db"]), **request["arguments"]
)
raise RuntimeError("The crash boundary was not reached")
"""


@pytest.mark.parametrize("operation", ["apply", "undo"])
def test_retry_recovers_a_killed_merchant_rule_write(tmp_path: Path, operation: str) -> None:
    ledger_db, proposals_db, service, proposal_id = _setup(tmp_path)
    original = dict(_transaction(ledger_db))
    preview = service.preview_proposal(proposal_id, ledger_db=ledger_db)
    arguments = {}
    if operation == "apply":
        arguments = {"expected_preview_revision": preview.preview_revision}
    else:
        assert _apply(service, proposal_id, ledger_db).ok
    process = subprocess.run(
        [sys.executable, "-c", _KILLED_WRITER],
        input=json.dumps(
            {
                "db": str(ledger_db),
                "store": str(proposals_db),
                "proposal_id": proposal_id,
                "method": f"{operation}_proposal",
                "arguments": arguments,
                "killed_in": "_apply_rules_in_connection"
                if operation == "apply"
                else "_undo_rules_in_connection",
            }
        ),
        text=True,
        capture_output=True,
        timeout=60,
        check=False,
    )
    assert process.returncode == 73, process.stderr
    assert Path(f"{ledger_db}-journal").stat().st_size > 512

    result = getattr(service, f"{operation}_proposal")(
        proposal_id, ledger_db=ledger_db, **arguments
    )

    assert result.ok, result.errors
    assert not Path(f"{ledger_db}-journal").exists()
    assert service.show_proposal(proposal_id).status == (
        "applied" if operation == "apply" else "undone"
    )
    if operation == "apply":
        assert _transaction(ledger_db)["category"] == "Dining"
    else:
        assert dict(_transaction(ledger_db)) == original


def test_undo_refuses_to_bring_back_a_category_that_is_gone(tmp_path: Path) -> None:
    ledger_db, _proposals_db, service, proposal_id = _setup(tmp_path)
    with closing(sqlite3.connect(ledger_db)) as connection, connection:
        connection.execute("update transactions set category = 'Other'")
    assert _apply(service, proposal_id, ledger_db).ok
    with closing(sqlite3.connect(ledger_db)) as connection, connection:
        connection.execute("update category_config set name = 'Renamed' where name = 'Other'")
    with pytest.raises(UndoConflictError):
        service.undo_proposal(proposal_id, ledger_db=ledger_db)
    assert _transaction(ledger_db)["category"] == "Dining"


def test_interrupted_undo_finishes_without_repeating_the_write(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    ledger_db, proposals_db, service, proposal_id = _setup(tmp_path)
    assert _apply(service, proposal_id, ledger_db).ok
    monkeypatch.setattr(
        service,
        "_mark_undone",
        lambda _proposal_id: (_ for _ in ()).throw(RuntimeError("synthetic mark crash")),
    )
    with pytest.raises(RuntimeError, match="synthetic mark crash"):
        service.undo_proposal(proposal_id, ledger_db=ledger_db)
    assert service.show_proposal(proposal_id).status == "applied"
    committed = _selected_table_fingerprint(ledger_db, _MUTATED_TABLES)

    fresh = ProposalService(proposals_db)
    assert fresh.preview_proposal(proposal_id, ledger_db=ledger_db).recovery_required
    assert fresh.undo_proposal(proposal_id, ledger_db=ledger_db).ok

    assert fresh.show_proposal(proposal_id).status == "undone"
    assert _selected_table_fingerprint(ledger_db, _MUTATED_TABLES) == committed
    assert len(_audit_rows(ledger_db, "proposal_undo")) == 1


def test_failed_undo_rolls_back_and_keeps_the_application(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    ledger_db, _proposals_db, service, proposal_id = _setup(tmp_path)
    assert _apply(service, proposal_id, ledger_db).ok
    before = _selected_table_fingerprint(ledger_db, _MUTATED_TABLES)
    monkeypatch.setattr(
        "ledger.proposals.service._undo_rules_in_connection",
        lambda *_args, **_kwargs: (_ for _ in ()).throw(RuntimeError("synthetic undo failure")),
    )

    with pytest.raises(RuntimeError, match="synthetic undo failure"):
        service.undo_proposal(proposal_id, ledger_db=ledger_db)

    assert _selected_table_fingerprint(ledger_db, _MUTATED_TABLES) == before
    assert not _audit_rows(ledger_db, "proposal_undo")
    assert service.show_proposal(proposal_id).status == "applied"


def test_undo_is_refused_for_older_applications_other_ledgers_and_open_imports(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    ledger_db, _proposals_db, service, proposal_id = _setup(tmp_path)
    assert service.undo_proposal(proposal_id, ledger_db=ledger_db).status == "not_applied"
    assert _apply(service, proposal_id, ledger_db).ok

    def refuse(*_args, **_kwargs):
        raise LiveMutationDuringOpenImportRefused("synthetic open import")

    with monkeypatch.context() as patched:
        patched.setattr("ledger.proposals.service.live_mutation_boundary", refuse)
        with pytest.raises(LiveMutationDuringOpenImportRefused):
            service.undo_proposal(proposal_id, ledger_db=ledger_db)

    with closing(sqlite3.connect(ledger_db)) as connection, connection:
        connection.execute(
            "update db_operation_audit set details = json_remove(details, '$.undo') "
            "where operation = 'proposal_apply'"
        )
    assert service.undo_proposal(proposal_id, ledger_db=ledger_db).status == "undo_unavailable"
    assert not service.preview_proposal(proposal_id, ledger_db=ledger_db).can_undo
    assert _transaction(ledger_db)["category"] == "Dining"
