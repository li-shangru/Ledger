"""Store deferred merchant-rule intent and apply it ledger-first exactly once."""

from __future__ import annotations

import hashlib
import json
import os
import re
import sqlite3
from collections import Counter
from collections.abc import Callable, Iterable, Mapping
from contextlib import closing
from dataclasses import asdict, dataclass, replace
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from uuid import uuid4

from pydantic import ValidationError

from ledger.config.repository import (
    SQLiteConfigRepository,
    _canonicalize_category_memberships,
    _validate_configs_in_memory,
)
from ledger.config.schemas import (
    CategoriesConfig,
    CategoryRule,
    MerchantRule,
    MerchantRulesConfig,
    merchant_match_texts,
)
from ledger.core.enums import Confidence
from ledger.core.results import RunResult
from ledger.imports.pdf.readiness import live_mutation_boundary
from ledger.proposals.database import proposal_session
from ledger.proposals.planning import PlanningProposalMixin
from ledger.rules.categorization import upsert_merchant_rule
from ledger.storage.migrations import invalidate_db_caches
from ledger.storage.operations import backup_database, record_db_operation
from ledger.storage.snapshots import (
    DatabaseWriteCommittedError,
    audited_database_write_connection,
    database_write_outcome,
    recover_database_journal,
    restore_database,
)
from ledger.utils.dates import naive_utc_now
from ledger.utils.hashing import stable_id
from ledger.utils.json_io import dumps_json_column
from ledger.utils.private_files import PinnedPrivateFile, pin_existing_directory

PROPOSAL_TYPE = "merchant_rule"
PROPOSAL_STATUSES = frozenset({"pending", "applied", "rejected", "undone"})
_EVIDENCE_ID_PATTERN = re.compile(r"[0-9a-f]{40}")
_PROPOSAL_COLUMNS = (
    "proposal_id, proposal_type, status, merchant_norm, pattern, category, evidence_id, "
    "created_at, applied_at, rejected_at"
)


# The transaction columns a merchant rule can rewrite, in stored order.
_RULE_COLUMNS = (
    "merchant",
    "category",
    "exclude_from_spending",
    "merchant_confidence",
    "category_confidence",
)
type _RuleValues = tuple[str | int | None, ...]
type _RuleChange = tuple[str, _RuleValues, _RuleValues]


class StalePreviewError(ValueError):
    """The ledger or the proposal differs from the preview the operator reviewed."""


class UndoConflictError(ValueError):
    """Later work depends on the application being undone, so undoing it would lose that work."""


class ProposalRestoreError(RuntimeError):
    """A failed proposal write could not be restored from its retained backup."""

    def __init__(self, mutation_error: BaseException):
        super().__init__("Proposal apply failed and its pre-write backup could not be restored")
        self.mutation_error = mutation_error


@dataclass(frozen=True)
class Proposal:
    proposal_id: str
    proposal_type: str
    status: str
    merchant_norm: str
    pattern: str
    category: str
    evidence_id: str
    created_at: datetime
    applied_at: datetime | None
    rejected_at: datetime | None


@dataclass(frozen=True)
class _RuleApplication:
    """One proposal resolved against one ledger: the new rules and every changed row."""

    merchants: MerchantRulesConfig
    categories: CategoriesConfig
    rule_before: dict[str, Any] | None
    rule_after: dict[str, Any] | None
    seed_membership: dict[str, Any] | None
    scanned: int
    changes: list[_RuleChange]
    revision: str


@dataclass(frozen=True)
class MerchantRulePreview:
    """What applying one merchant-rule proposal would do to one ledger right now."""

    proposal_id: str
    status: str
    preview_revision: str | None
    can_apply: bool
    can_undo: bool
    recovery_required: bool
    rule_before: dict[str, Any] | None
    rule_after: dict[str, Any] | None
    transactions_updated: int
    transaction_changes: tuple[dict[str, Any], ...]
    validation_errors: tuple[str, ...]

    def to_dict(self) -> dict[str, Any]:
        return {"proposal_type": PROPOSAL_TYPE, **asdict(self)}


def _stored_datetime(value: object, *, nullable: bool = False) -> datetime | None:
    if value is None and nullable:
        return None
    if not isinstance(value, str):
        raise sqlite3.DatabaseError("Proposal store contains an invalid timestamp")
    try:
        return datetime.fromisoformat(value)
    except ValueError:
        raise sqlite3.DatabaseError("Proposal store contains an invalid timestamp") from None


def _proposal(row: sqlite3.Row) -> Proposal:
    created_at = _stored_datetime(row["created_at"])
    assert created_at is not None
    return Proposal(
        proposal_id=str(row["proposal_id"]),
        proposal_type=str(row["proposal_type"]),
        status=str(row["status"]),
        merchant_norm=str(row["merchant_norm"]),
        pattern=str(row["pattern"]),
        category=str(row["category"]),
        evidence_id=str(row["evidence_id"]),
        created_at=created_at,
        applied_at=_stored_datetime(row["applied_at"], nullable=True),
        rejected_at=_stored_datetime(row["rejected_at"], nullable=True),
    )


def _proposal_row(connection: sqlite3.Connection, proposal_id: str) -> sqlite3.Row:
    row = connection.execute(
        f"SELECT {_PROPOSAL_COLUMNS} FROM proposals WHERE proposal_id = ?",
        (proposal_id,),
    ).fetchone()
    if not isinstance(row, sqlite3.Row):
        raise KeyError("Proposal not found")
    return row


def _strict_text(value: str, *, field: str, max_length: int) -> str:
    if not isinstance(value, str) or "\x00" in value:
        raise ValueError(f"{field} is invalid")
    try:
        value.encode("utf-8")
    except UnicodeError:
        raise ValueError(f"{field} is invalid") from None
    normalized = value.strip()
    if not normalized or len(normalized) > max_length:
        raise ValueError(f"{field} is invalid")
    return normalized


def _absolute(path: Path) -> Path:
    expanded = Path(path).expanduser()
    return Path(os.path.abspath(os.fspath(expanded)))


def _failed_apply(
    *,
    status: str,
    started_at: datetime,
    errors: list[str],
    details: dict[str, Any] | None = None,
    artifacts: dict[str, Path | str] | None = None,
) -> RunResult:
    return RunResult(
        status=status,
        started_at=started_at,
        finished_at=naive_utc_now(),
        errors=errors,
        details=details or {},
        artifacts=artifacts or {},
    )


def _read_connection(ledger_db: Path) -> sqlite3.Connection:
    connection = sqlite3.connect(f"{ledger_db.resolve().as_uri()}?mode=ro", uri=True)
    connection.row_factory = sqlite3.Row
    return connection


def _proposal_audit(
    connection: sqlite3.Connection, operation: str, proposal_id: str
) -> dict[str, Any] | None:
    """Return the details of one committed proposal operation, or None."""
    row = connection.execute(
        """
        select details
        from db_operation_audit
        where operation = ?
          and status = 'success'
          and json_extract(details, '$.idempotency_key') = ?
        limit 1
        """,
        (operation, stable_id(operation, proposal_id)),
    ).fetchone()
    return None if row is None else dict(json.loads(row[0]))


def _ledger_audits(
    ledger_db: Path, proposal_id: str
) -> tuple[dict[str, Any] | None, dict[str, Any] | None]:
    """Read the committed apply and undo of one proposal, without writing."""
    with closing(_read_connection(ledger_db)) as connection:
        return (
            _proposal_audit(connection, "proposal_apply", proposal_id),
            _proposal_audit(connection, "proposal_undo", proposal_id),
        )


def _later_application_overlaps(
    connection: sqlite3.Connection, proposal_id: str, merchant_norm: str, txn_ids: set[str]
) -> bool:
    """Whether a later proposal, still applied, covers the same merchant or transactions.

    Its receipt starts from what this application wrote. Undoing this one first would
    remove the rule it relies on, or let its own undo bring this one's values back.
    """
    merchant_key = merchant_norm.strip().upper()
    undone = {
        row[0]
        for row in connection.execute(
            """
            select json_extract(details, '$.proposal_id')
            from db_operation_audit
            where operation = 'proposal_undo' and status = 'success'
            """
        )
    }
    later = connection.execute(
        """
        select json_extract(details, '$.proposal_id'),
               json_extract(details, '$.undo.rule_after.merchant_norm'),
               json_extract(details, '$.undo.rows')
        from db_operation_audit
        where operation = 'proposal_apply'
          and status = 'success'
          and id > (
              select max(id) from db_operation_audit
              where operation = 'proposal_apply'
                and status = 'success'
                and json_extract(details, '$.idempotency_key') = ?
          )
        """,
        (stable_id("proposal_apply", proposal_id),),
    )
    return any(
        later_id not in undone
        and (
            str(merchant or "").strip().upper() == merchant_key
            or any(row[0] in txn_ids for row in json.loads(rows or "[]"))
        )
        for later_id, merchant, rows in later
    )


def _find_rule(merchants: MerchantRulesConfig, merchant_norm: str) -> dict[str, Any] | None:
    """Return the stored rule for one merchant, matched the way teaching matches it."""
    key = merchant_norm.strip().upper()
    return next(
        (
            rule.model_dump(mode="json")
            for rule in merchants.rules
            if rule.merchant_norm.strip().upper() == key
        ),
        None,
    )


def _seed_membership(categories: CategoriesConfig, merchant_norm: str) -> dict[str, Any] | None:
    """Locate a merchant that a category lists without any rule owning it."""
    key = merchant_norm.strip().upper()
    for category in categories.categories:
        for position, merchant in enumerate(category.merchants):
            if merchant.strip().upper() == key:
                return {"category": category.name, "merchant": merchant, "position": position}
    return None


def _preview_revision(
    proposal: Proposal,
    merchants: MerchantRulesConfig,
    categories: CategoriesConfig,
    changes: Iterable[_RuleChange],
) -> str:
    """Bind one review to the proposal, the resulting rules, and every changed row."""
    payload = {
        "proposal": [
            proposal.proposal_id,
            proposal.merchant_norm,
            proposal.pattern,
            proposal.category,
            proposal.evidence_id,
        ],
        "merchants": merchants.model_dump(mode="json"),
        "categories": categories.model_dump(mode="json"),
        "changes": list(changes),
    }
    encoded = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(encoded.encode()).hexdigest()


def _summarize_changes(changes: Iterable[_RuleChange]) -> tuple[dict[str, Any], ...]:
    """Count the changed rows by what the operator would see change."""
    totals = Counter(
        (str(old[0] or ""), str(old[1] or ""), bool(old[2]), str(new[0]), str(new[1]), bool(new[2]))
        for _txn_id, old, new in changes
    )
    return tuple(
        {
            "before": {"merchant": key[0], "category": key[1], "exclude_from_spending": key[2]},
            "after": {"merchant": key[3], "category": key[4], "exclude_from_spending": key[5]},
            "transactions": count,
        }
        for key, count in sorted(totals.items(), key=lambda item: (-item[1], item[0]))
    )


def _replace_runtime_config_in_connection(
    connection: sqlite3.Connection,
    merchants: MerchantRulesConfig,
    categories: CategoriesConfig,
) -> None:
    """Connection-aware equivalent of ``replace_from_configs``.

    The ordinary repository owns its transaction. Proposal apply needs config,
    historical rows, and the idempotency audit to commit together, so this narrow
    helper deliberately accepts the already-open canonical writer transaction.
    """
    issues = _validate_configs_in_memory(merchants, categories)
    if issues:
        raise ValueError("Proposal runtime configuration is invalid")
    canonical_categories, _ = _canonicalize_category_memberships(merchants, categories)
    now = datetime.now(UTC).replace(microsecond=0).isoformat()

    connection.execute("delete from merchant_rule_patterns")
    connection.execute("delete from merchant_rules")
    connection.execute("delete from category_merchants")
    connection.execute("delete from category_config")
    connection.executemany(
        """
        insert into config_metadata (key, value) values (?, ?)
        on conflict(key) do update set value = excluded.value
        """,
        [
            ("merchants_version", merchants.version),
            ("categories_version", canonical_categories.version),
            ("categories_default", canonical_categories.default_category),
            ("config_imported_at", now),
        ],
    )

    for rule_order, rule in enumerate(merchants.rules):
        cursor = connection.execute(
            """
            insert into merchant_rules (
                merchant_norm, category, exclude_from_spending, sort_order
            ) values (?, ?, ?, ?)
            """,
            (
                rule.merchant_norm,
                rule.category,
                int(rule.exclude_from_spending),
                rule_order,
            ),
        )
        if cursor.lastrowid is None:  # pragma: no cover - SQLite INSERT invariant
            raise sqlite3.DatabaseError("Merchant rule insert returned no identifier")
        rule_id = int(cursor.lastrowid)
        connection.executemany(
            """
            insert into merchant_rule_patterns (rule_id, pattern, sort_order)
            values (?, ?, ?)
            """,
            [
                (rule_id, pattern, pattern_order)
                for pattern_order, pattern in enumerate(rule.patterns)
            ],
        )

    connection.executemany(
        """
        insert into category_config (name, parent, exclude_from_spending, sort_order)
        values (?, ?, ?, ?)
        """,
        [
            (
                category.name,
                category.parent,
                int(category.exclude_from_spending),
                category_order,
            )
            for category_order, category in enumerate(canonical_categories.categories)
        ],
    )
    memberships: list[tuple[str, str, int]] = []
    for category in canonical_categories.categories:
        memberships.extend(
            (category.name, merchant, merchant_order)
            for merchant_order, merchant in enumerate(category.merchants)
        )
    connection.executemany(
        """
        insert into category_merchants (category_name, merchant, sort_order)
        values (?, ?, ?)
        """,
        memberships,
    )


def _rule_changes(
    connection: sqlite3.Connection,
    merchants: MerchantRulesConfig,
    categories: CategoriesConfig,
) -> tuple[int, list[_RuleChange]]:
    """Work out every row the rules would rewrite, without writing any of them."""
    category_exclusions = {
        category.name: bool(category.exclude_from_spending) for category in categories.categories
    }
    rows = connection.execute(
        """
        select txn_id, merchant_raw, description, merchant, category,
               exclude_from_spending, merchant_confidence, category_confidence
        from transactions
        order by txn_id
        """
    ).fetchall()
    changes: list[_RuleChange] = []
    for row in rows:
        merchant, category, merchant_exclusion = merchants.find_merchant(
            *merchant_match_texts(
                str(row["merchant_raw"] or ""),
                str(row["description"] or ""),
            ),
            display_name=str(row["merchant"] or ""),
        )
        if not merchant:
            continue
        if (
            row["category_confidence"] == Confidence.MANUAL
            or row["merchant_confidence"] == Confidence.MANUAL
        ):
            continue
        exclude = bool(merchant_exclusion or category_exclusions.get(category, False))
        before = tuple(row[column] for column in _RULE_COLUMNS)
        after = (merchant, category, int(exclude), str(Confidence.RULE), str(Confidence.RULE))
        if before != after:
            changes.append((str(row["txn_id"]), before, after))
    return len(rows), changes


def _record_rule_run(
    connection: sqlite3.Connection,
    *,
    source: str,
    scanned: int,
    updated: int,
    merchants: set[str],
    categories: set[str],
) -> None:
    connection.execute(
        """
        insert into rule_application_runs (
            applied_at, source, status, merchant_profiles_changed,
            categories_changed, transactions_scanned, transactions_updated,
            analytics_refreshed, validation_issues, details
        ) values (?, ?, 'success', ?, ?, ?, ?, 0, 0, ?)
        """,
        (
            naive_utc_now().isoformat(sep=" "),
            source,
            len(merchants),
            len(categories),
            scanned,
            updated,
            dumps_json_column(
                {
                    "changed_merchants": sorted(merchants),
                    "changed_categories": sorted(categories),
                }
            ),
        ),
    )


def _apply_rules_in_connection(
    connection: sqlite3.Connection,
    scanned: int,
    changes: list[_RuleChange],
) -> dict[str, int]:
    """Write the reviewed rule changes inside the proposal transaction."""
    assignments = ", ".join(f"{column} = ?" for column in _RULE_COLUMNS)
    connection.executemany(
        f"update transactions set {assignments} where txn_id = ?",
        [(*after, txn_id) for txn_id, _before, after in changes],
    )
    merchants = {str(after[0]) for _txn_id, _before, after in changes}
    categories = {str(after[1]) for _txn_id, _before, after in changes}
    _record_rule_run(
        connection,
        source="proposal_apply",
        scanned=scanned,
        updated=len(changes),
        merchants=merchants,
        categories=categories,
    )
    return {
        "transactions_scanned": scanned,
        "transactions_updated": len(changes),
        "changed_merchants": len(merchants),
        "changed_categories": len(categories),
    }


def _undo_rules_in_connection(
    connection: sqlite3.Connection, changes: Iterable[Any]
) -> dict[str, int]:
    """Put back each row the application changed, unless it was edited since."""
    assignments = ", ".join(f"{column} = ?" for column in _RULE_COLUMNS)
    unchanged = " and ".join(f"{column} is ?" for column in _RULE_COLUMNS)
    restored = total = 0
    merchants: set[str] = set()
    categories: set[str] = set()
    for txn_id, before, after in changes:
        total += 1
        cursor = connection.execute(
            f"update transactions set {assignments} where txn_id = ? and {unchanged}",
            (*before, txn_id, *after),
        )
        if cursor.rowcount:
            restored += 1
            merchants.add(str(before[0] or ""))
            categories.add(str(before[1] or ""))
    _record_rule_run(
        connection,
        source="proposal_undo",
        scanned=total,
        updated=restored,
        merchants=merchants,
        categories=categories,
    )
    return {"transactions_restored": restored, "transactions_kept": total - restored}


def _config_before(
    merchants: MerchantRulesConfig,
    categories: CategoriesConfig,
    receipt: Mapping[str, Any],
    merchant_norm: str,
) -> tuple[MerchantRulesConfig, CategoriesConfig]:
    """Rebuild today's configuration with only this proposal's rule put back."""
    if _find_rule(merchants, merchant_norm) != receipt["rule_after"]:
        raise UndoConflictError("The merchant rule changed after this proposal was applied")
    key = merchant_norm.strip().upper()
    before = receipt["rule_before"]
    rules = [
        rule if rule.merchant_norm.strip().upper() != key else MerchantRule.model_validate(before)
        for rule in merchants.rules
        if before is not None or rule.merchant_norm.strip().upper() != key
    ]
    seed = receipt["seed_membership"]
    if before is None and seed is not None:
        restored: list[CategoryRule] = []
        for category in categories.categories:
            members = list(category.merchants)
            if category.name == seed["category"]:
                members.insert(int(seed["position"]), str(seed["merchant"]))
            restored.append(category.model_copy(update={"merchants": members}))
        categories = categories.model_copy(update={"categories": restored})
    return merchants.model_copy(update={"rules": rules}), categories


class ProposalService(PlanningProposalMixin):
    """Proposal-only operations plus the sole ledger-opening apply boundary."""

    def __init__(self, proposals_db: Path):
        self.proposals_db = Path(proposals_db)

    def file_merchant_rule(
        self,
        *,
        merchant_norm: str,
        pattern: str,
        category: str,
        evidence_id: str,
    ) -> Proposal:
        merchant_norm = _strict_text(merchant_norm, field="merchant_norm", max_length=200)
        pattern = _strict_text(pattern, field="pattern", max_length=2000)
        category = _strict_text(category, field="category", max_length=100)
        evidence_id = _strict_text(evidence_id, field="evidence_id", max_length=40)
        if not _EVIDENCE_ID_PATTERN.fullmatch(evidence_id):
            raise ValueError("evidence_id is invalid")
        # Reuse the runtime rule validator, including its invalid-regex and
        # nested-unbounded-quantifier refusal, without consulting the ledger.
        validated = MerchantRule(
            merchant_norm=merchant_norm,
            category=category,
            patterns=[pattern],
        )
        now = naive_utc_now()
        proposal_id = str(uuid4())
        proposal = Proposal(
            proposal_id=proposal_id,
            proposal_type=PROPOSAL_TYPE,
            status="pending",
            merchant_norm=validated.merchant_norm,
            pattern=validated.patterns[0],
            category=validated.category,
            evidence_id=evidence_id,
            created_at=now,
            applied_at=None,
            rejected_at=None,
        )
        with proposal_session(self.proposals_db, create=True, writable=True) as connection:
            connection.execute(
                "INSERT INTO proposals "
                "(proposal_id, proposal_type, status, merchant_norm, pattern, category, "
                "evidence_id, created_at, applied_at, rejected_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    proposal.proposal_id,
                    proposal.proposal_type,
                    proposal.status,
                    proposal.merchant_norm,
                    proposal.pattern,
                    proposal.category,
                    proposal.evidence_id,
                    proposal.created_at.isoformat(sep=" "),
                    None,
                    None,
                ),
            )
        return proposal

    def list_proposals(self, *, status: str = "pending") -> list[Proposal]:
        if status not in {*PROPOSAL_STATUSES, "all"}:
            raise ValueError("Proposal status is invalid")
        with proposal_session(self.proposals_db, create=False, writable=False) as connection:
            if status == "all":
                rows = connection.execute(
                    f"SELECT {_PROPOSAL_COLUMNS} FROM proposals ORDER BY created_at, proposal_id"
                ).fetchall()
            else:
                rows = connection.execute(
                    f"SELECT {_PROPOSAL_COLUMNS} FROM proposals WHERE status = ? "
                    "ORDER BY created_at, proposal_id",
                    (status,),
                ).fetchall()
            return [_proposal(row) for row in rows]

    def show_proposal(self, proposal_id: str) -> Proposal:
        proposal_id = _strict_text(proposal_id, field="proposal_id", max_length=36)
        with proposal_session(self.proposals_db, create=False, writable=False) as connection:
            return _proposal(_proposal_row(connection, proposal_id))

    def reject_proposal(self, proposal_id: str) -> Proposal:
        proposal_id = _strict_text(proposal_id, field="proposal_id", max_length=36)
        with proposal_session(self.proposals_db, create=False, writable=True) as connection:
            row = _proposal(_proposal_row(connection, proposal_id))
            if row.status != "pending":
                raise ValueError("Only pending proposals may be rejected")
            rejected_at = naive_utc_now()
            connection.execute(
                "UPDATE proposals SET status = 'rejected', rejected_at = ? WHERE proposal_id = ?",
                (rejected_at.isoformat(sep=" "), proposal_id),
            )
            return replace(row, status="rejected", rejected_at=rejected_at)

    def preview_proposal(self, proposal_id: str, *, ledger_db: Path) -> MerchantRulePreview:
        """Show the exact rule and transaction changes, and the revision that approves them."""
        proposal = self.show_proposal(proposal_id)
        ledger_db = _absolute(Path(ledger_db))
        applied, undone = _ledger_audits(ledger_db, proposal.proposal_id)
        if applied is not None:
            return self._applied_preview(proposal, ledger_db, applied, undone)

        error, change = self._validated_apply_config(proposal, ledger_db)
        errors = [] if error is None else [error]
        if proposal.status != "pending":
            errors.append("Only a pending proposal may be applied.")
        changes = change.changes if change is not None else []
        return MerchantRulePreview(
            proposal_id=proposal.proposal_id,
            status=proposal.status,
            preview_revision=change.revision if change is not None else None,
            can_apply=not errors,
            can_undo=False,
            recovery_required=False,
            rule_before=change.rule_before if change is not None else None,
            rule_after=change.rule_after if change is not None else None,
            transactions_updated=len(changes),
            transaction_changes=_summarize_changes(changes),
            validation_errors=tuple(errors),
        )

    def _applied_preview(
        self,
        proposal: Proposal,
        ledger_db: Path,
        applied: dict[str, Any],
        undone: dict[str, Any] | None,
    ) -> MerchantRulePreview:
        """Describe a proposal this ledger has already applied, from its own receipt."""
        receipt = applied.get("undo") or {}
        errors: list[str] = []
        if undone is None:
            if not receipt:
                errors.append(
                    "Applied by a version without undo. Restoring its pre-apply backup is the "
                    "only way back."
                )
            else:
                try:
                    self._validated_undo_config(proposal, ledger_db, receipt)
                except UndoConflictError as exc:
                    errors.append(str(exc))
                except ValueError:
                    errors.append("The stored rules are not valid")
        changes = [(row[0], tuple(row[1]), tuple(row[2])) for row in receipt.get("rows", [])]
        return MerchantRulePreview(
            proposal_id=proposal.proposal_id,
            status=proposal.status,
            preview_revision=applied.get("preview_revision") or applied["idempotency_key"],
            can_apply=False,
            can_undo=undone is None and not errors,
            recovery_required=proposal.status != ("applied" if undone is None else "undone"),
            rule_before=receipt.get("rule_before"),
            rule_after=receipt.get("rule_after"),
            transactions_updated=len(changes),
            transaction_changes=_summarize_changes(changes),
            validation_errors=tuple(errors),
        )

    def apply_proposal(
        self,
        proposal_id: str,
        *,
        ledger_db: Path,
        expected_preview_revision: str,
        backup_dir: Path | None = None,
    ) -> RunResult:
        """Commit one reviewed proposal to the ledger, then mark it applied.

        ``expected_preview_revision`` comes from :meth:`preview_proposal`. Anything that
        would change differently from that preview is refused before a write.

        The success audit and the ledger mutation share one ``BEGIN IMMEDIATE``
        transaction.  Consequently a pending row plus an existing audit key means
        the ledger commit won and only the proposal-store tail needs recovery.
        """
        started_at = naive_utc_now()
        proposal = self.show_proposal(proposal_id)
        if proposal.status == "applied":
            return RunResult(
                status="success",
                started_at=started_at,
                finished_at=naive_utc_now(),
                details={"already_applied": True, "recovered_from_audit": False},
            )
        if proposal.status != "pending":
            return _failed_apply(
                status="invalid_status",
                started_at=started_at,
                errors=["Only a pending proposal may be applied."],
            )

        ledger_db = _absolute(Path(ledger_db))
        idempotency_key = stable_id("proposal_apply", proposal.proposal_id)
        with live_mutation_boundary(ledger_db, operation="proposal_apply"):
            recover_database_journal(ledger_db, label="Proposal application recovery")
            applied, undone = _ledger_audits(ledger_db, proposal.proposal_id)
            if applied is not None:
                result = RunResult(
                    status="success",
                    started_at=started_at,
                    finished_at=naive_utc_now(),
                    details={
                        "idempotency_key": idempotency_key,
                        "proposal_id": proposal.proposal_id,
                        "recovered_from_audit": True,
                        "applied_state": "applied" if undone is None else "undone",
                    },
                )
            else:
                validation_error, change = self._validated_apply_config(proposal, ledger_db)
                if validation_error is not None:
                    return _failed_apply(
                        status="validation_failed",
                        started_at=started_at,
                        errors=[validation_error],
                    )
                assert change is not None
                if change.revision != expected_preview_revision:
                    raise StalePreviewError("Preview the proposal again before applying it")
                result = self._guarded_write(
                    ledger_db,
                    backup_dir=backup_dir,
                    reason="pre-proposal-apply",
                    idempotency_key=idempotency_key,
                    started_at=started_at,
                    write=lambda pinned, backup, backup_path: self._commit_ledger_apply(
                        proposal,
                        change,
                        ledger_db=ledger_db,
                        pinned=pinned,
                        backup=backup,
                        backup_path=backup_path,
                        idempotency_key=idempotency_key,
                        started_at=started_at,
                    ),
                )
                if not result.ok:
                    return result

        if result.details.get("applied_state") == "undone":
            self._mark_undone(proposal.proposal_id)
        else:
            self._mark_applied(proposal.proposal_id)
        return result

    def undo_proposal(
        self,
        proposal_id: str,
        *,
        ledger_db: Path,
        backup_dir: Path | None = None,
    ) -> RunResult:
        """Put back the rule and transactions one applied proposal changed.

        Later work survives: a transaction edited since keeps its edit and other rules
        are untouched. A rule edited since, or a later proposal over the same
        merchant or transactions, refuses the undo instead of losing that work.
        """
        started_at = naive_utc_now()
        proposal = self.show_proposal(proposal_id)
        ledger_db = _absolute(Path(ledger_db))
        idempotency_key = stable_id("proposal_undo", proposal.proposal_id)
        with live_mutation_boundary(ledger_db, operation="proposal_undo"):
            recover_database_journal(ledger_db, label="Proposal undo recovery")
            applied, undone = _ledger_audits(ledger_db, proposal.proposal_id)
            if undone is not None:
                result = RunResult(
                    status="success",
                    started_at=started_at,
                    finished_at=naive_utc_now(),
                    details={
                        "idempotency_key": idempotency_key,
                        "proposal_id": proposal.proposal_id,
                        "recovered_from_audit": True,
                    },
                )
            elif applied is None:
                return _failed_apply(
                    status="not_applied",
                    started_at=started_at,
                    errors=["This ledger has no record of applying the proposal."],
                )
            elif "undo" not in applied:
                return _failed_apply(
                    status="undo_unavailable",
                    started_at=started_at,
                    errors=["The proposal was applied before undo receipts were kept."],
                )
            else:
                receipt = dict(applied["undo"])
                merchants, categories = self._validated_undo_config(proposal, ledger_db, receipt)
                result = self._guarded_write(
                    ledger_db,
                    backup_dir=backup_dir,
                    reason="pre-proposal-undo",
                    idempotency_key=idempotency_key,
                    started_at=started_at,
                    write=lambda pinned, backup, backup_path: self._commit_ledger_undo(
                        proposal,
                        receipt,
                        ledger_db=ledger_db,
                        pinned=pinned,
                        merchants=merchants,
                        categories=categories,
                        backup=backup,
                        backup_path=backup_path,
                        idempotency_key=idempotency_key,
                        started_at=started_at,
                    ),
                )
                if not result.ok:
                    return result

        self._mark_undone(proposal.proposal_id)
        return result

    def _guarded_write(
        self,
        ledger_db: Path,
        *,
        backup_dir: Path | None,
        reason: str,
        idempotency_key: str,
        started_at: datetime,
        write: Callable[[PinnedPrivateFile, RunResult, Path], RunResult],
    ) -> RunResult:
        """Back up the pinned ledger, run one write, and restore the backup if it fails."""
        backup: RunResult | None = None
        backup_path: Path | None = None
        try:
            with (
                database_write_outcome() as outcome,
                pin_existing_directory(ledger_db.parent) as parent,
            ):
                parent.require_owner_only()
                with parent.pin_private_file(
                    ledger_db.name,
                    mutable=True,
                ) as pinned:
                    backup = backup_database(
                        ledger_db,
                        backup_dir=backup_dir,
                        reason=reason,
                        pinned_source=pinned,
                        record=False,
                    )
                    artifact = backup.artifacts.get("backup")
                    if not backup.ok or artifact is None:
                        return _failed_apply(
                            status="backup_failed",
                            started_at=started_at,
                            errors=["Pre-write proposal backup failed; no changes were made."],
                        )
                    backup_path = Path(artifact)
                    result = write(pinned, backup, backup_path)
                    # Mark the irreversible boundary immediately after
                    # the canonical writer returns, before either pin
                    # performs its own exit validation.
                    outcome.mark_committed()
                    invalidate_db_caches()
                    pinned.validate()
                    return result
        except DatabaseWriteCommittedError:
            return _failed_apply(
                status="committed_unconfirmed",
                started_at=started_at,
                errors=[
                    "The ledger commit may have succeeded; the proposal keeps its status "
                    "and its retained audit key makes retry safe."
                ],
                details={"committed": True, "idempotency_key": idempotency_key},
                artifacts=dict(backup.artifacts) if backup is not None else {},
            )
        except StalePreviewError:
            # Another writer changed the ledger after the backup. This write rolled
            # back, so restoring the backup would erase that other change.
            raise
        except BaseException as mutation_error:
            if backup_path is not None:
                try:
                    restore_database(backup_path, ledger_db)
                    invalidate_db_caches()
                except BaseException as restore_error:
                    raise ProposalRestoreError(mutation_error) from restore_error
            raise

    def _validated_apply_config(
        self,
        proposal: Proposal,
        ledger_db: Path,
    ) -> tuple[str | None, _RuleApplication | None]:
        """Validate every stored value against the live config and work out its effect."""
        try:
            if proposal.proposal_type != PROPOSAL_TYPE:
                raise ValueError("Proposal type is invalid")
            merchant_norm = _strict_text(
                proposal.merchant_norm,
                field="merchant_norm",
                max_length=200,
            )
            pattern = _strict_text(proposal.pattern, field="pattern", max_length=2000)
            category = _strict_text(proposal.category, field="category", max_length=100)
            evidence_id = _strict_text(
                proposal.evidence_id,
                field="evidence_id",
                max_length=40,
            )
            if not _EVIDENCE_ID_PATTERN.fullmatch(evidence_id):
                raise ValueError("evidence_id is invalid")
            # Revalidate regex/ReDoS posture in case the isolated DB was edited
            # outside the supported filing surface.
            MerchantRule(
                merchant_norm=merchant_norm,
                category=category,
                patterns=[pattern],
            )

            repo = SQLiteConfigRepository(ledger_db, prepare_schema=False)
            merchants = repo.load_merchant_rules()
            categories = repo.load_taxonomy()
            category_names = {item.name for item in categories.categories}
            if category not in category_names:
                raise ValueError("Proposal category is not defined by live runtime config")
            if category in categories.referenced_parent_names():
                raise ValueError("Proposal category is a parent; choose a leaf category")
            updated = upsert_merchant_rule(
                merchants,
                merchant_norm,
                pattern,
                category,
                category_exclusions={
                    item.name: bool(item.exclude_from_spending) for item in categories.categories
                },
            )
            issues = _validate_configs_in_memory(updated, categories)
            if issues:
                raise ValueError("Proposal would make runtime config invalid")
            with closing(_read_connection(ledger_db)) as connection:
                scanned, changes = _rule_changes(connection, updated, categories)
            return None, _RuleApplication(
                merchants=updated,
                categories=categories,
                rule_before=_find_rule(merchants, merchant_norm),
                rule_after=_find_rule(updated, merchant_norm),
                seed_membership=_seed_membership(categories, merchant_norm),
                scanned=scanned,
                changes=changes,
                revision=_preview_revision(proposal, updated, categories, changes),
            )
        except ValidationError:
            return "Proposal values are no longer valid", None
        except OSError, sqlite3.Error:
            return "The ledger's rules could not be read", None
        except ValueError as exc:
            return str(exc), None

    def _validated_undo_config(
        self,
        proposal: Proposal,
        ledger_db: Path,
        receipt: Mapping[str, Any],
    ) -> tuple[MerchantRulesConfig, CategoriesConfig]:
        """Rebuild the live config without this proposal, or refuse a later edit."""
        repo = SQLiteConfigRepository(ledger_db, prepare_schema=False)
        merchants, categories = _config_before(
            repo.load_merchant_rules(),
            repo.load_taxonomy(),
            receipt,
            proposal.merchant_norm,
        )
        names = {category.name for category in categories.categories}
        returning = {str(before[1] or "") for _txn_id, before, _after in receipt["rows"]}
        if (returning & set(receipt.get("categories", ()))) - names:
            raise UndoConflictError("A category these transactions had was renamed or removed")
        with closing(_read_connection(ledger_db)) as connection:
            if _later_application_overlaps(
                connection,
                proposal.proposal_id,
                proposal.merchant_norm,
                {str(row[0]) for row in receipt["rows"]},
            ):
                raise UndoConflictError("A later proposal builds on this one; undo that one first")
        if _validate_configs_in_memory(merchants, categories):
            raise UndoConflictError("The category this rule used before no longer accepts it")
        return merchants, categories

    def _commit_ledger_apply(
        self,
        proposal: Proposal,
        change: _RuleApplication,
        *,
        ledger_db: Path,
        pinned: PinnedPrivateFile,
        backup: RunResult,
        backup_path: Path,
        idempotency_key: str,
        started_at: datetime,
    ) -> RunResult:
        result: RunResult | None = None
        with audited_database_write_connection(
            pinned,
            label="Proposal application target",
        ) as connection:
            if _proposal_audit(connection, "proposal_apply", proposal.proposal_id) is not None:
                result = RunResult(
                    status="success",
                    started_at=started_at,
                    finished_at=naive_utc_now(),
                    details={
                        "idempotency_key": idempotency_key,
                        "proposal_id": proposal.proposal_id,
                        "recovered_from_audit": True,
                    },
                )
            else:
                scanned, changes = _rule_changes(connection, change.merchants, change.categories)
                if changes != change.changes:
                    raise StalePreviewError("Preview the proposal again before applying it")
                _replace_runtime_config_in_connection(
                    connection, change.merchants, change.categories
                )
                counts = _apply_rules_in_connection(connection, scanned, changes)
                result = RunResult(
                    status="success",
                    started_at=started_at,
                    finished_at=naive_utc_now(),
                    counts=counts,
                    artifacts={"backup": backup_path},
                    details={
                        "idempotency_key": idempotency_key,
                        "proposal_id": proposal.proposal_id,
                        "proposal_type": proposal.proposal_type,
                        "evidence_id": proposal.evidence_id,
                        "recovered_from_audit": False,
                    },
                )
                record_db_operation(
                    ledger_db,
                    operation="backup",
                    result=backup,
                    artifact_path=backup_path,
                    connection=connection,
                )
                record_db_operation(
                    ledger_db,
                    operation="proposal_apply",
                    result=result,
                    artifact_path=backup_path,
                    # Everything undo needs, committed with the change it reverses.
                    details={
                        "preview_revision": change.revision,
                        "undo": {
                            "rule_before": change.rule_before,
                            "rule_after": change.rule_after,
                            "seed_membership": change.seed_membership,
                            "categories": [item.name for item in change.categories.categories],
                            "rows": changes,
                        },
                    },
                    connection=connection,
                )
        assert result is not None
        return result

    def _commit_ledger_undo(
        self,
        proposal: Proposal,
        receipt: Mapping[str, Any],
        *,
        ledger_db: Path,
        pinned: PinnedPrivateFile,
        merchants: MerchantRulesConfig,
        categories: CategoriesConfig,
        backup: RunResult,
        backup_path: Path,
        idempotency_key: str,
        started_at: datetime,
    ) -> RunResult:
        with audited_database_write_connection(
            pinned,
            label="Proposal undo target",
        ) as connection:
            _replace_runtime_config_in_connection(connection, merchants, categories)
            counts = _undo_rules_in_connection(connection, receipt["rows"])
            result = RunResult(
                status="success",
                started_at=started_at,
                finished_at=naive_utc_now(),
                counts=counts,
                artifacts={"backup": backup_path},
                details={
                    "idempotency_key": idempotency_key,
                    "proposal_id": proposal.proposal_id,
                    "proposal_type": proposal.proposal_type,
                    "recovered_from_audit": False,
                },
            )
            for operation, outcome in (("backup", backup), ("proposal_undo", result)):
                record_db_operation(
                    ledger_db,
                    operation=operation,
                    result=outcome,
                    artifact_path=backup_path,
                    connection=connection,
                )
        return result

    def _mark_undone(self, proposal_id: str) -> Proposal:
        """Record a committed undo, whatever state an interruption left behind."""
        with proposal_session(self.proposals_db, create=False, writable=True) as connection:
            row = _proposal(_proposal_row(connection, proposal_id))
            connection.execute(
                "UPDATE proposals SET status = 'undone' WHERE proposal_id = ?",
                (proposal_id,),
            )
            return replace(row, status="undone")

    def _mark_applied(self, proposal_id: str) -> Proposal:
        """Commit the proposal-store tail only after the ledger commit is durable."""
        with proposal_session(self.proposals_db, create=False, writable=True) as connection:
            row = _proposal(_proposal_row(connection, proposal_id))
            if row.status == "applied":
                return row
            if row.status != "pending":
                raise ValueError("Only a pending proposal may be marked applied")
            applied_at = naive_utc_now()
            connection.execute(
                "UPDATE proposals SET status = 'applied', applied_at = ? WHERE proposal_id = ?",
                (applied_at.isoformat(sep=" "), proposal_id),
            )
            return replace(row, status="applied", applied_at=applied_at)


__all__ = [
    "PROPOSAL_STATUSES",
    "PROPOSAL_TYPE",
    "MerchantRulePreview",
    "Proposal",
    "ProposalRestoreError",
    "ProposalService",
    "StalePreviewError",
    "UndoConflictError",
]
