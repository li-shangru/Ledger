from __future__ import annotations

import json
from datetime import date, timedelta
from pathlib import Path
from types import SimpleNamespace

import pytest

from ledger.maintenance import dependency_audit
from ledger.maintenance.dependency_audit import (
    LOCAL_DERIVATIVE_VERSIONS,
    UPSTREAM_PARENT_VERSIONS,
    DependencyAuditError,
    public_audit_versions,
    validate_audit_payload,
)
from ledger.maintenance.lock_check import LOCK_PATH, _read_lock_pins


def _clean_payload(versions=None):
    return {
        "dependencies": [
            {"name": name, "version": version, "vulns": []}
            for name, version in (versions or public_audit_versions()).items()
        ],
        "fixes": [],
    }


def test_public_audit_covers_every_core_lock_pin_and_reviewed_upstream_parent():
    locked = _read_lock_pins(LOCK_PATH)
    versions = public_audit_versions()
    assert versions == {**locked, **UPSTREAM_PARENT_VERSIONS}
    assert {name: locked[name] for name in LOCAL_DERIVATIVE_VERSIONS} == LOCAL_DERIVATIVE_VERSIONS
    assert versions["streamlit"] == locked["streamlit"]
    validate_audit_payload(_clean_payload(), expected_skips=frozenset(), expected_versions=versions)


@pytest.mark.parametrize(
    "failure",
    ["missing", "extra", "version", "skip", "vulnerability", "duplicate", "duplicate-skip"],
)
def test_public_audit_requires_exact_complete_clean_evidence(failure):
    versions = {"safe-child": "1.0", "streamlit": "1.66.1"}
    payload = _clean_payload(versions)
    rows = payload["dependencies"]
    if failure == "missing":
        rows.pop()
    elif failure == "extra":
        rows.append({"name": "unexpected", "version": "1.0", "vulns": []})
    elif failure == "version":
        rows[0]["version"] = "2.0"
    elif failure == "skip":
        rows[1] = {"name": "streamlit", "skip_reason": "synthetic failure"}
    elif failure == "vulnerability":
        rows[1]["vulns"] = [{"id": "SYNTHETIC-STREAMLIT"}]
    elif failure == "duplicate":
        rows.append(dict(rows[0]))
    elif failure == "duplicate-skip":
        rows.append({"name": "safe-child", "skip_reason": "synthetic failure"})
    with pytest.raises(DependencyAuditError):
        validate_audit_payload(payload, expected_skips=frozenset(), expected_versions=versions)


def _pillow_finding(version="13.0.0", **changes):
    finding = {
        "id": "CVE-2026-137940",
        "fix_versions": [],
        "aliases": ["GHSA-rr9w-vmjp-9cg9"],
        **changes,
    }
    return {
        "dependencies": [
            {"name": "safe-child", "version": "1.0", "vulns": []},
            {"name": "Pillow", "version": version, "vulns": [finding]},
        ]
    }


def test_only_the_reviewed_finding_passes_and_only_until_a_fix_exists(monkeypatch):
    monkeypatch.setattr(dependency_audit, "_today", lambda: date(2026, 12, 23))
    validate_audit_payload(_pillow_finding(), expected_skips=frozenset())

    another = _pillow_finding()
    another["dependencies"][1]["vulns"].append({"id": "CVE-0000-0001", "fix_versions": []})
    elsewhere = _pillow_finding()
    elsewhere["dependencies"][1]["name"] = "other"
    without_fix_evidence = _pillow_finding()
    del without_fix_evidence["dependencies"][1]["vulns"][0]["fix_versions"]
    for payload in (
        _pillow_finding(fix_versions=["13.0.1"]),
        _pillow_finding(id="CVE-0000-0001"),
        _pillow_finding(version="13.0.1"),
        _pillow_finding(aliases=["GHSA-rr9w-vmjp-9cg9", "PYSEC-0000-1"]),
        _pillow_finding(aliases=[]),
        another,
        elsewhere,
        without_fix_evidence,
    ):
        with pytest.raises(DependencyAuditError):
            validate_audit_payload(payload, expected_skips=frozenset())


def test_a_reviewed_finding_stops_passing_after_its_last_day(monkeypatch):
    (finding,) = dependency_audit.UNFIXED_FINDINGS
    monkeypatch.setattr(dependency_audit, "_today", lambda: finding.accepted_until)
    validate_audit_payload(_pillow_finding(), expected_skips=frozenset())

    monkeypatch.setattr(
        dependency_audit, "_today", lambda: finding.accepted_until + timedelta(days=1)
    )
    with pytest.raises(DependencyAuditError):
        validate_audit_payload(_pillow_finding(), expected_skips=frozenset())


def test_every_reviewed_finding_names_a_version_this_lock_still_uses():
    """Catch an exception that outlives the version it was reviewed for."""
    locked = _read_lock_pins(LOCK_PATH)
    for finding in dependency_audit.UNFIXED_FINDINGS:
        assert locked[finding.name] == finding.version


@pytest.mark.parametrize(
    ("returncode", "stdout", "accepted"),
    [
        (0, json.dumps(_clean_payload({"safe-child": "1.0"})), True),
        (1, json.dumps(_pillow_finding()), True),
        (1, json.dumps(_clean_payload({"safe-child": "1.0"})), False),
        (1, "", False),
        (2, json.dumps(_pillow_finding()), False),
    ],
)
def test_a_failed_collection_never_reads_as_a_reviewed_finding(
    monkeypatch, returncode, stdout, accepted
):
    monkeypatch.setattr(
        dependency_audit.subprocess,
        "run",
        lambda *_args, **_kwargs: SimpleNamespace(returncode=returncode, stdout=stdout),
    )
    if accepted:
        assert dependency_audit._run_pip_audit([]) == json.loads(stdout)
    else:
        with pytest.raises(DependencyAuditError):
            dependency_audit._run_pip_audit([])


@pytest.mark.parametrize("target", [LOCK_PATH, dependency_audit.UPSTREAM_REQUIREMENTS])
def test_changed_derivative_lock_or_parent_file_requires_explicit_review(monkeypatch, target):
    actual = dependency_audit._read_lock_pins

    def changed(path):
        values = actual(path)
        if path == target:
            values["playwright"] = "0.0"
        return values

    monkeypatch.setattr(dependency_audit, "_read_lock_pins", changed)
    with pytest.raises(DependencyAuditError):
        public_audit_versions()


def test_network_audit_uses_only_public_lock_input_and_never_installed_inventory(monkeypatch):
    import importlib.metadata

    expected = public_audit_versions()
    observed = []
    monkeypatch.setattr(
        importlib.metadata, "distributions", lambda **_: pytest.fail("Installed names enumerated")
    )

    def audit(arguments):
        assert "--local" not in arguments
        assert {"--no-deps", "--disable-pip", "--strict"} <= set(arguments)
        path = Path(arguments[arguments.index("--requirement") + 1])
        pins = _read_lock_pins(path)
        assert pins == expected
        assert path.stat().st_mode & 0o777 == 0o600
        assert "ledger" not in pins
        assert all("+ledger" not in version for version in pins.values())
        observed.append(path)
        return _clean_payload(pins)

    monkeypatch.setattr(dependency_audit, "_run_pip_audit", audit)
    assert dependency_audit.main() == 0
    assert len(observed) == 1
    assert not observed[0].exists()
