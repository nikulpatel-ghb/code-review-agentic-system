from itertools import product
from unittest.mock import patch

import pytest

from code_review_agent.integrations import (HostedReviewMemory, IntegrationOptions, ProposedFinding,
    ProposedFindings, source_chunks, validate_options)
from code_review_agent.models import Budget
from code_review_agent.runtime import ReviewRuntime


class FixtureRepository:
    def resolve_snapshot(self):
        return {"repository": "fixture/repo", "branch": "main", "commit_sha": "a" * 40}

    def tree(self, sha):
        return {"tree": [{"path": "sample.py", "type": "blob", "size": 40}], "truncated": False}

    def read_file(self, sha, path, max_bytes):
        assert sha == "a" * 40
        return "def collect(items=[]):\n    return items\n"


class FakeModel:
    def __init__(self, fail=False, invalid=False):
        self.calls = 0
        self.fail, self.invalid = fail, invalid

    def with_structured_output(self, schema, **kwargs):
        from langchain_core.runnables import RunnableLambda
        def invoke(prompt):
            self.calls += 1
            if self.fail:
                raise RuntimeError("private-api-key must never reach the report")
            return {"parsed": ProposedFindings(findings=[ProposedFinding(
                path="not-provided.py" if self.invalid else "sample.py", start_line=1, end_line=1,
                severity="medium", confidence="medium", title="Model candidate", evidence="Mutable default",
                trigger="Default mutated", impact="Cross-call state", assumptions=[],
                recommendation="Use None", suggested_test="Call twice")]),
                "parsing_error": None, "raw": None}
        return RunnableLambda(invoke)


class FakeMemory:
    def __init__(self):
        self.reads, self.writes = 0, 0

    def retrieve(self, state):
        self.reads += 1
        return ["Prefer concrete regression tests"]

    def remember(self, state):
        self.writes += 1
        assert state.memory_feedback == "Prefer short reports"


@pytest.fixture
def configuration(monkeypatch):
    monkeypatch.setenv("REVIEW_MODEL_PROVIDER", "openai-compatible")
    monkeypatch.setenv("REVIEW_MODEL_NAME", "fixture-model")
    monkeypatch.setenv("REVIEW_MODEL_API_KEY", "not-a-real-key")
    monkeypatch.setenv("REVIEW_MODEL_BASE_URL", "https://example.invalid/v1")
    monkeypatch.setenv("MEM0_API_KEY", "not-a-real-memory-key")
    monkeypatch.setenv("REVIEW_USER_ID", "reviewer-one")


@pytest.mark.parametrize("chain,graph,memory", list(product((False, True), repeat=3)))
def test_all_switch_combinations(configuration, tmp_path, chain, graph, memory):
    model, store = FakeModel(), FakeMemory()
    options = IntegrationOptions(langchain=chain, langgraph=graph, mem0=memory)
    runtime = ReviewRuntime(integrations=options, checkpoint_path=tmp_path / "reviews.sqlite")
    with patch("code_review_agent.runtime.GitHubRepository", return_value=FixtureRepository()) as repo, \
         patch("code_review_agent.runtime.create_model", return_value=model) as make_model, \
         patch("code_review_agent.runtime.HostedReviewMemory", return_value=store) as make_memory:
        state = runtime.run("https://github.com/fixture/repo", memory_feedback="Prefer short reports")
        assert state.status == "awaiting_human" and state.approval == "pending"
        assert state.integrations == options.model_dump()
        assert model.calls == (3 if chain else 0)
        assert store.reads == (1 if memory else 0)
        assert store.writes == 0
        assert make_model.call_count == int(chain)
        assert make_memory.call_count == int(memory)
        if graph:
            assert "langgraph" in state.integrations_used
        # A decision must not rerun the repository stages or specialists.
        reads = repo.call_count
        state = runtime.decide(state, True)
        assert state.status == "complete" and state.approval == "approved"
        assert repo.call_count == reads
        assert model.calls == (3 if chain else 0)
        assert store.writes == int(memory)
        again = runtime.decide(state, True)
        assert again.approval == "approved" and store.writes == int(memory)
        assert state.report["integrations"] == options.model_dump()


def test_all_integrations_slow_model_finishes_partial_without_late_updates(configuration, tmp_path, monkeypatch):
    from threading import Event
    from time import perf_counter
    from langchain_core.runnables import RunnableLambda
    import code_review_agent.integrations as integration_module
    release, finished = Event(), Event()
    class SlowModel:
        def with_structured_output(self, *args, **kwargs):
            def invoke(prompt):
                release.wait(2)
                finished.set()
                return {"parsed": ProposedFindings(findings=[]), "raw": None, "parsing_error": None}
            return RunnableLambda(invoke)
    monkeypatch.setattr(integration_module, "MODEL_REQUEST_SECONDS", .05)
    runtime = ReviewRuntime(integrations=IntegrationOptions(langchain=True, langgraph=True, mem0=True),
                            checkpoint_path=tmp_path / "timeout.sqlite")
    snapshots = []
    started = perf_counter()
    try:
        with patch("code_review_agent.runtime.GitHubRepository", return_value=FixtureRepository()), \
             patch("code_review_agent.runtime.create_model", return_value=SlowModel()), \
             patch("code_review_agent.runtime.HostedReviewMemory", return_value=FakeMemory()):
            state = runtime.run("https://github.com/fixture/repo", on_progress=snapshots.append)
        assert perf_counter() - started < 2
        assert state.status == "partial" and state.model_calls == 1
        bug = next(r for r in state.agent_runs if r.agent_name == "N-BUG FINDER")
        assert bug.status == "failed" and "TimeoutError" in bug.error
        assert not any(s.status == "running" for s in bug.steps)
        assert any(s['agent_runs'] and any(r['status']=='running' for r in s['agent_runs']) for s in snapshots)
        before = state.model_dump()
        release.set()
        assert finished.wait(1)
        assert state.model_dump() == before
        restored = runtime.load_review(state.review_id)
        assert restored.status == "partial"
    finally:
        release.set()


def test_live_timer_uses_server_elapsed_without_mutating_worker_state(monkeypatch):
    from code_review_agent.dashboard import normalize_state
    monkeypatch.setattr("code_review_agent.dashboard.time", lambda: 105.0)
    raw = {"agent_runs": [{"agent_name": "N-BUG FINDER", "status": "running",
                          "steps": [{"label": "Model review", "status": "running", "started_at": 100.0}]}]}
    rendered = normalize_state(raw)
    assert rendered['agent_runs'][1]['steps'][0]['live_elapsed_ms'] == 5000
    assert 'live_elapsed_ms' not in raw['agent_runs'][0]['steps'][0]


def test_graph_restart_restore_and_rejection(configuration, tmp_path):
    db = tmp_path / "review.sqlite"
    with patch("code_review_agent.runtime.GitHubRepository", return_value=FixtureRepository()):
        state = ReviewRuntime(integrations=IntegrationOptions(langgraph=True), checkpoint_path=db).run("https://github.com/fixture/repo")
    fresh = ReviewRuntime(checkpoint_path=db)
    with patch("code_review_agent.runtime.GitHubRepository", side_effect=AssertionError("no refetch")):
        restored = fresh.load_review(state.review_id)
        assert restored.source_contents == state.source_contents
        result = fresh.resume(state.review_id, False)
        assert result.approval == "dismissed"
        replay = fresh.resume(state.review_id, True)
        assert replay.approval == "dismissed"


@pytest.mark.parametrize("invalid", [False, True])
def test_model_failure_is_partial_no_static_fallback_or_secret(configuration, tmp_path, invalid):
    model = FakeModel(fail=not invalid, invalid=invalid)
    with patch("code_review_agent.runtime.GitHubRepository", return_value=FixtureRepository()), \
         patch("code_review_agent.runtime.create_model", return_value=model):
        state = ReviewRuntime(integrations=IntegrationOptions(langchain=True)).run("https://github.com/fixture/repo")
    assert state.status == "partial" and not state.coverage_complete
    assert not state.verified_findings
    assert len(state.tool_failures) == 3
    assert "private-api-key" not in state.model_dump_json()


def test_model_call_budget_is_global(configuration):
    model = FakeModel()
    with patch("code_review_agent.runtime.GitHubRepository", return_value=FixtureRepository()), \
         patch("code_review_agent.runtime.create_model", return_value=model):
        state = ReviewRuntime(integrations=IntegrationOptions(langchain=True)).run(
            "https://github.com/fixture/repo", budget=Budget(max_agent_calls=1))
    assert model.calls == state.model_calls == 1
    assert state.status == "partial"


def test_chunking_preserves_lines_and_does_not_truncate():
    chunks = list(source_chunks({"a.py": "abc\ndef\nghi\n", "notes.md": "ignored"}, max_chars=14))
    assert [(first, last) for _, first, last, _ in chunks] == [(1, 2), (3, 3)]
    assert "".join(chunk for _, _, _, chunk in chunks) == "1: abc\n2: def\n3: ghi\n"
    with pytest.raises(ValueError):
        list(source_chunks({"a.py": "x" * 100}, max_chars=14))


def test_missing_credentials_block_before_repository_access(monkeypatch):
    # Explicitly empty beats dotenv without reading a developer's local secrets.
    monkeypatch.setenv("REVIEW_MODEL_NAME", "")
    with patch("code_review_agent.integrations.availability", return_value={"langchain": True}), \
         patch("code_review_agent.runtime.GitHubRepository", side_effect=AssertionError("not reached")):
        with pytest.raises(ValueError, match="REVIEW_MODEL_NAME"):
            ReviewRuntime(integrations=IntegrationOptions(langchain=True)).run("https://github.com/fixture/repo")
    with pytest.raises(ValueError):
        IntegrationOptions(langchain="true")


def test_hosted_memory_scopes_and_only_saves_explicit_feedback(configuration):
    from code_review_agent.models import ReviewState
    with patch("mem0.MemoryClient") as client:
        client.return_value.search.return_value = {"results": [{"memory": "Keep reports brief"}]}
        store = HostedReviewMemory()
        state = ReviewState(repository="org/repo", commit_sha="b" * 40)
        assert store.retrieve(state) == ["Keep reports brief"]
        store.remember(state)
        client.return_value.add.assert_not_called()
        state.memory_feedback = "Prefer concrete tests"
        store.remember(state)
        args, kwargs = client.return_value.add.call_args
        assert args == ([{"role": "user", "content": "Prefer concrete tests"}],)
        assert kwargs["user_id"] == "reviewer-one"
        assert kwargs["metadata"]["commit_sha"] == "b" * 40
        client.return_value.add.return_value = {"results": [{"status": "PENDING"}]}
        assert store.remember(state) is False
        assert store.scope("org/repo") != store.scope("org/other")


def test_langfuse_uses_responses_gateway_and_its_own_key(monkeypatch):
    import json
    import httpx
    from code_review_agent.integrations import create_model
    monkeypatch.setenv("REVIEW_MODEL_PROVIDER", "langfuse")
    monkeypatch.setenv("REVIEW_MODEL_NAME", "my-connection:my-model")
    monkeypatch.setenv("LANGFUSE_GATEWAY_KEY", "fake-gateway-key")
    monkeypatch.setenv("OPENAI_API_KEY", "must-not-be-used")
    monkeypatch.delenv("REVIEW_MODEL_BASE_URL", raising=False)
    monkeypatch.delenv("REVIEW_MODEL_WIRE_API", raising=False)
    requests = []
    def handler(request):
        requests.append(request)
        assert str(request.url) == "https://gateway.us.cloud.langfuse.com/openai/v1/responses"
        assert request.headers["authorization"] == "Bearer fake-gateway-key"
        body = json.loads(request.content)
        assert body["model"] == "my-connection:my-model"
        assert body["store"] is False
        assert body["text"]["format"]["type"] == "json_schema"
        return httpx.Response(200, json={"id": "resp_fixture", "object": "response", "created_at": 0,
            "model": "my-connection:my-model", "status": "completed", "error": None,
            "output": [{"id": "msg_fixture", "type": "message", "role": "assistant", "status": "completed",
                "content": [{"type": "output_text", "text": '{"findings":[]}', "annotations": []}]}],
            "usage": {"input_tokens": 10, "output_tokens": 5, "total_tokens": 15}})
    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        model = create_model(http_client=client)
        result = model.with_structured_output(ProposedFindings, method="json_schema", include_raw=True).invoke("Return an empty findings JSON list.")
        assert result["parsed"].findings == []
        assert len(requests) == 1


def test_langfuse_missing_gateway_key_cannot_use_other_provider_key(monkeypatch):
    monkeypatch.setenv("REVIEW_MODEL_PROVIDER", "langfuse")
    monkeypatch.setenv("REVIEW_MODEL_NAME", "connection:model")
    monkeypatch.setenv("OPENAI_API_KEY", "unrelated-provider-key")
    monkeypatch.delenv("LANGFUSE_GATEWAY_KEY", raising=False)
    with pytest.raises(ValueError, match="LANGFUSE_GATEWAY_KEY"):
        validate_options(IntegrationOptions(langchain=True))


def test_memory_outage_is_visible_and_does_not_destroy_review(configuration):
    store = FakeMemory()
    store.retrieve = lambda state: (_ for _ in ()).throw(RuntimeError("private-memory-key"))
    with patch("code_review_agent.runtime.GitHubRepository", return_value=FixtureRepository()), \
         patch("code_review_agent.runtime.HostedReviewMemory", return_value=store):
        state = ReviewRuntime(integrations=IntegrationOptions(mem0=True)).run("https://github.com/fixture/repo")
    assert state.status == "partial"
    assert state.verified_findings and state.tool_failures[0]["stage"] == "memory.search"
    assert "private-memory-key" not in state.model_dump_json()


def test_graph_stopped_scope_and_partial_approval(configuration, tmp_path):
    options = IntegrationOptions(langgraph=True)
    with patch("code_review_agent.runtime.GitHubRepository", return_value=FixtureRepository()):
        runtime = ReviewRuntime(integrations=options, checkpoint_path=tmp_path / "review.sqlite")
        partial = runtime.run("https://github.com/fixture/repo", budget=Budget(max_files=0))
        assert partial.status == "partial" and partial.approval == "pending"
        approved = runtime.decide(partial, True)
        assert approved.status == "partial" and approved.approval == "approved"
        with patch.object(FixtureRepository, "tree", return_value={"tree": []}):
            stopped = runtime.run("https://github.com/fixture/repo")
        assert stopped.status == stopped.approval == "stopped"
        assert runtime.load_review(stopped.review_id).approval == "stopped"


def test_credit_exhaustion_stops_other_specialists_and_keeps_safe_error(configuration):
    import httpx
    from openai import RateLimitError
    from langchain_core.runnables import RunnableLambda
    class ExhaustedModel:
        def with_structured_output(self, *args, **kwargs):
            def invoke(prompt):
                response = httpx.Response(429, request=httpx.Request("POST", "https://example.invalid/responses"))
                raise RateLimitError("do not disclose private-api-key", response=response,
                    body={"code": "credit_balance_exhausted", "type": "insufficient_quota"})
            return RunnableLambda(invoke)
    with patch("code_review_agent.runtime.GitHubRepository", return_value=FixtureRepository()), \
         patch("code_review_agent.runtime.create_model", return_value=ExhaustedModel()):
        state = ReviewRuntime(integrations=IntegrationOptions(langchain=True)).run("https://github.com/fixture/repo")
    assert state.model_calls == 1 and state.status == "partial"
    assert "HTTP 429" in state.tool_failures[0]["error"]
    assert "credit_balance_exhausted" in state.tool_failures[0]["error"]
    assert "private-api-key" not in state.model_dump_json()
