import io
import tarfile
from unittest.mock import patch

import pytest

from code_review_agent.agents import NBugFinder, NMissedTestFinder, NVulnerabilityFinder
from code_review_agent.models import Budget, ReviewState
from code_review_agent.repository import GitHubRepository, RateLimitError
from code_review_agent.runtime import ReviewRuntime


class Repo:
    def resolve_snapshot(self):
        return {"repository": "a/b", "branch": "main", "commit_sha": "a" * 40}

    def tree(self, sha):
        return {"tree": [{"path": f"{name}.py", "type": "blob", "size": 4} for name in "abc"]}

    def read_file(self, sha, path, max_bytes):
        return "x=1\n"


def test_total_budget_retains_original_source_and_accounts_for_skips():
    state = ReviewState(repository="r", budget=Budget(max_total_bytes=5))
    runtime = ReviewRuntime(use_memory=False)
    runtime._inventory(state, {"repo": Repo()})
    runtime._review(state, {"repo": Repo()})
    assert state.bytes_read == 4
    assert state.source_files == {"a.py": "x=1\n"}
    assert len(state.files_skipped) == 2
    assert not state.coverage_complete


def test_file_batch_and_agent_budgets():
    state = ReviewState(repository="r", budget=Budget(max_batches=0, max_agent_calls=0))
    runtime = ReviewRuntime(use_memory=False)
    runtime._inventory(state, {"repo": Repo()})
    runtime._review(state, {"repo": Repo()})
    assert not state.files_read and not state.agent_runs
    assert len(state.files_skipped) == 3
    with pytest.raises(ValueError):
        Budget(max_files=-1)


def test_unrelated_tests_do_not_suppress_other_modules():
    state = ReviewState(repository="r", inventory=[{"path": "tests/test_a.py"}])
    findings = NMissedTestFinder().review(state, {"a.py": "def a(): pass", "b.py": "def b(): pass"})
    assert [f.path for f in findings] == ["b.py"]
    assert findings[0].assumptions


def test_security_ast_ignores_comments_strings_and_safe_loader():
    source = '# os.system(user)\ntext = "eval(user)"\nimport yaml\nyaml.load(data, Loader=yaml.SafeLoader)\n'
    assert not NVulnerabilityFinder().review(ReviewState(repository="r"), {"a.py": source})


def test_security_aliases_multiline_calls_and_assumptions():
    source = "import subprocess as sp\nsp.run(\n command,\n shell=True,\n)\n"
    findings = NVulnerabilityFinder().review(ReviewState(repository="r"), {"a.py": source})
    assert len(findings) == 1 and findings[0].start_line == 2
    assert findings[0].assumptions


def test_bug_rules_and_reraising_handler():
    source = "def f(items=[]):\n return 1 / 0\ntry:\n work()\nexcept:\n raise\n"
    findings = NBugFinder().review(ReviewState(repository="r"), {"a.py": source})
    assert len(findings) == 2
    assert not NBugFinder().review(ReviewState(repository="r"), {"a.md": source})


def test_callbacks_copy_events_and_record_real_durations():
    state = ReviewState(repository="r")
    events = []
    def callback(event):
        events.append(event.copy())
        event["name"] = "mutated"
    state._progress_callback = callback
    snapshots = []
    def on_progress(snapshot):
        snapshots.append(snapshot)
        snapshot["source_files"].clear()
    state._on_progress = on_progress
    runtime = ReviewRuntime(use_memory=False)
    runtime._inventory(state, {"repo": Repo()})
    runtime._review(state, {"repo": Repo()})
    assert events and all(e["name"] != "mutated" for e in state.events)
    assert all(e["duration_ms"] >= 0 for e in events if "duration_ms" in e)
    assert any(e["name"] == "verification.completed" for e in events)
    assert snapshots and state.source_files
    assert all(run.steps[0].status == "completed" for run in state.agent_runs)
    assert all(run.steps[0].started_at > 0 for run in state.agent_runs)


def test_rate_limit_archive_is_pinned_and_never_extracts():
    repo = GitHubRepository("https://github.com/a/b")
    repo._fallback = True
    sha = "a" * 40
    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode="w:gz") as archive:
        for path in ("root/a.py", "root/../../escape.py"):
            member = tarfile.TarInfo(path)
            member.size = 4
            archive.addfile(member, io.BytesIO(b"x=1\n"))
    with patch("code_review_agent.repository.urlopen", return_value=io.BytesIO(buffer.getvalue())) as download:
        assert repo.read_file(sha, "a.py") == "x=1\n"
        assert [e["path"] for e in repo.tree(sha)["tree"]] == ["a.py"]
        assert sha in download.call_args.args[0].full_url
        assert download.call_count == 1


def test_assumptions_remain_uncertain():
    state = ReviewState(repository="r")
    files = {"a.py": "eval(user)"}
    state.candidate_findings = NVulnerabilityFinder().review(state, files)
    assert ReviewRuntime(use_memory=False).verify(state, files)[0].verdict == "uncertain"


def test_public_progress_typed_detached_and_real_control_steps():
    snapshots = []
    def progress(state):
        assert isinstance(state, ReviewState)
        snapshots.append(state)
        state.source_contents.clear()
    with patch("code_review_agent.runtime.GitHubRepository", return_value=Repo()):
        state = ReviewRuntime().run("https://github.com/a/b", progress=progress)
    assert [r.agent_name for r in state.agent_runs] == ["N-BUG FINDER", "N-VULNERABILITY FINDER", "N-MISSED TEST FINDER", "N-OUTPUT VALIDATOR", "N-ORCHESTRATOR"]
    assert state.source_contents == state.source_files and len(state.source_contents) == 3
    assert [s.label for s in state.agent_runs[-1].steps] == ["Pin snapshot", "Inventory", "Read sources", "Dispatch specialists", "Collect findings"]
    assert [s.label for s in state.agent_runs[-2].steps] == ["Validate findings", "Verify evidence", "Build report"]
    assert all(s.duration_ms >= 0 and s.status == "completed" for r in state.agent_runs for s in r.steps)
    assert snapshots[-1].report
    assert all(len(run.steps) == 3 for run in state.agent_runs[:3])
    assert all("a.py" in run.steps[0].label for run in state.agent_runs[:3])
    assert state.scope_notes


def test_missing_test_scan_has_no_hidden_function_or_finding_cap():
    files = {f"module{i}.py": "\n".join(f"def f{j}(): pass" for j in range(8)) for i in range(4)}
    findings = NMissedTestFinder().review(ReviewState(repository="r"), files)
    assert len(findings) == 32


def test_same_basename_in_unrelated_package_is_not_associated():
    state = ReviewState(repository="r", inventory=[{"path": "tests/alpha/test_utils.py"}])
    files = {"src/alpha/utils.py": "def alpha(): pass", "src/beta/utils.py": "def beta(): pass"}
    findings = NMissedTestFinder().review(state, files)
    assert [finding.path for finding in findings] == ["src/beta/utils.py"]
