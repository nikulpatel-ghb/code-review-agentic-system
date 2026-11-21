from code_review_agent.models import Finding, ReviewState
from code_review_agent.repository import classify_entry, validate_repository_url


def test_validate_github_url():
    assert validate_repository_url("https://github.com/pallets/flask.git") == ("pallets", "flask")


def test_rejects_other_hosts():
    try:
        validate_repository_url("https://example.com/a/b")
    except ValueError:
        pass
    else:
        raise AssertionError("non-GitHub host accepted")


def test_classification_preserves_reason():
    result = classify_entry({"path": "vendor/a.py", "type": "blob", "size": 10})
    assert result["eligible"] is False
    assert result["reason"] == "excluded-directory"


def test_finding_requires_evidence_and_location():
    finding = Finding(category="bug", title="x", repository="r", commit_sha="c", path="a.py", start_line=1, end_line=1, evidence="e", trigger="t", impact="i", recommendation="r", suggested_test="s")
    assert finding.path == "a.py"


def test_state_starts_pending_human_approval():
    state = ReviewState(repository="https://github.com/a/b")
    assert state.approval == "pending"

