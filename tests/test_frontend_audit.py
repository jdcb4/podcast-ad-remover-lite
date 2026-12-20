import pytest

from scripts.audit_frontend import ADVISORY, Lockfile, Report, audit_failures


def fixture() -> tuple[Report, Lockfile]:
    return (
        {
            "auditReportVersion": 2,
            "vulnerabilities": {
                "braces": {
                    "severity": "high",
                    "nodes": ["node_modules/braces"],
                    "via": [{"url": ADVISORY}],
                },
                "tailwindcss": {
                    "severity": "high",
                    "nodes": ["node_modules/tailwindcss"],
                    "via": ["braces"],
                },
            },
        },
        {
            "packages": {
                "node_modules/braces": {"dev": True},
                "node_modules/tailwindcss": {"dev": True},
            }
        },
    )


def test_only_approved_dev_advisory_is_excepted() -> None:
    report, lock = fixture()
    assert audit_failures(report, lock) == []
    lock["packages"]["node_modules/braces"]["dev"] = False
    assert set(audit_failures(report, lock)) == {"braces", "tailwindcss"}


def test_additional_advisory_is_not_hidden_by_transitive_exception() -> None:
    report, lock = fixture()
    report["vulnerabilities"]["braces"]["via"].append({"url": "https://example.test/new"})
    assert set(audit_failures(report, lock)) == {"braces", "tailwindcss"}


def test_failed_audit_and_unknown_dependency_fail_closed() -> None:
    with pytest.raises(ValueError, match="Invalid or failed npm audit response"):
        audit_failures({"error": {}}, {})
    report, lock = fixture()
    report["vulnerabilities"]["tailwindcss"]["via"] = ["unknown"]
    assert audit_failures(report, lock) == ["tailwindcss"]


def test_invalid_audit_inputs_cannot_qualify_for_an_exception() -> None:
    report, lock = fixture()
    with pytest.raises(ValueError, match="Invalid or failed"):
        audit_failures({**report, "error": {}}, lock)
    malformed = {"packages": {"node_modules/braces": {"dev": "true"}}}
    with pytest.raises(ValueError, match="lockfile"):
        audit_failures(report, malformed)
    del lock["packages"]["node_modules/braces"]
    assert set(audit_failures(report, lock)) == {"braces", "tailwindcss"}
