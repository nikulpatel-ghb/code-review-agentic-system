from io import BytesIO

from openpyxl import load_workbook

from code_review_agent.models import AgentRun, Finding, ReviewState
from code_review_agent.repository import classify_entry, validate_repository_url
from code_review_agent.runtime import ReviewRuntime
from code_review_agent.agents import AGENTS, NVulnerabilityFinder
from code_review_agent.reporting import create_excel_report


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


def test_typescript_and_json_are_reviewable():
    assert classify_entry({"path": "src/App.tsx", "type": "blob", "size": 10})["eligible"] is True
    assert classify_entry({"path": "package.json", "type": "blob", "size": 10})["eligible"] is True


def test_common_repository_files_are_in_scope_without_decoding_binary_assets():
    for path in ("README.md", ".gitignore", ".github/workflows/ci.yml", "pyproject.toml", "src/main.java", "scripts/build.sh"):
        assert classify_entry({"path": path, "type": "blob", "size": 10})["eligible"] is True
    image = classify_entry({"path": "docs/screenshot.png", "type": "blob", "size": 10})
    assert image["eligible"] is False
    assert image["reason"] == "binary-asset-inventory-only"


def test_empty_supported_scope_stops_instead_of_completing():
    class EmptyRepo:
        def tree(self, commit_sha):
            return {"tree": [{"path": "manual.pdf", "type": "blob", "size": 10}], "truncated": False}

    state = ReviewState(repository="https://github.com/a/b")
    runtime = ReviewRuntime(use_memory=False)
    runtime._inventory(state, {"repo": EmptyRepo()})
    assert state.status == "stopped"
    assert state.approval == "stopped"


def test_agent_names_use_n_prefix():
    assert [agent.__class__.__name__ for agent in AGENTS] == [
        "NBugFinder",
        "NVulnerabilityFinder",
        "NMissedTestFinder",
        "NOutputValidator",
        "NOrchestrator",
    ]
    assert [agent.name for agent in AGENTS] == [
        "N-BUG FINDER",
        "N-VULNERABILITY FINDER",
        "N-MISSED TEST FINDER",
        "N-OUTPUT VALIDATOR",
        "N-ORCHESTRATOR",
    ]


def test_runtime_records_agent_level_contributions():
    class ReviewRepo:
        def tree(self, commit_sha):
            return {"tree": [{"path": "src/example.py", "type": "blob", "size": 40}], "truncated": False}

        def read_file(self, commit_sha, path, max_bytes):
            return "try:\n    work()\nexcept:\n    pass\n"

    state = ReviewState(repository="https://github.com/a/b", commit_sha="sha")
    runtime = ReviewRuntime(use_memory=False)
    repo = ReviewRepo()
    runtime._inventory(state, {"repo": repo})
    runtime._review(state, {"repo": repo})

    assert [run.agent_name for run in state.agent_runs] == [agent.name for agent in AGENTS]
    bug_run = state.agent_runs[0]
    assert bug_run.status == "completed"
    assert bug_run.candidate_finding_ids
    assert bug_run.accepted_finding_ids == bug_run.candidate_finding_ids
    assert bug_run.verified_finding_ids == bug_run.candidate_finding_ids
    assert all(finding.agent_name == "N-BUG FINDER" for finding in state.verified_findings)
    validator_run = state.agent_runs[3]
    assert validator_run.input_finding_ids == bug_run.candidate_finding_ids
    assert validator_run.accepted_finding_ids == bug_run.candidate_finding_ids


def test_vulnerability_agent_catches_shell_execution_and_credentials():
    state = ReviewState(repository="https://github.com/a/b", commit_sha="sha")
    files = {"src/example.py": "import os\npassword = 'hard-coded-secret-value'\nos.system(user_input)\n"}
    findings = NVulnerabilityFinder().review(state, files)
    assert len(findings) == 2
    assert any("credential" in finding.title.lower() for finding in findings)
    assert any("shell" in finding.evidence.lower() for finding in findings)


def test_excel_report_contains_summary_and_findings_sheets():
    state = ReviewState(repository="https://github.com/a/b", commit_sha="sha")
    finding = Finding(
        category="bug",
        title="Example problem",
        repository="a/b",
        commit_sha="sha",
        path="src/example.py",
        start_line=2,
        end_line=2,
        evidence="Evidence",
        trigger="Trigger",
        impact="Impact",
        recommendation="Recommendation",
        suggested_test="Suggested test",
        agent_name="N-BUG FINDER",
    )
    state.files_read = ["src/example.py"]
    state.candidate_findings = [finding]
    state.verified_findings = [finding]
    state.agent_runs = [AgentRun(
        agent_name="N-BUG FINDER",
        status="completed",
        input_files=["src/example.py"],
        candidate_finding_ids=[finding.id],
        accepted_finding_ids=[finding.id],
        verified_finding_ids=[finding.id],
    )]
    workbook = load_workbook(BytesIO(create_excel_report(state)))
    assert workbook.sheetnames == ["File Summary", "Findings"]
    assert workbook["File Summary"].max_row == 2
    assert workbook["Findings"].max_row == 2

