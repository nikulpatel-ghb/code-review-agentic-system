from __future__ import annotations

import os
import sqlite3
import importlib.util
from datetime import datetime
from contextlib import closing
from pathlib import Path
from time import perf_counter, time
from typing import Any, TypedDict

try:
    from langgraph.graph import END, START, StateGraph
    graph_factory: Any = StateGraph
    LANGGRAPH_AVAILABLE = True
except ImportError:  # deterministic fallback keeps the app usable while dependencies are unavailable
    END, START = "__end__", "__start__"
    graph_factory = None
    LANGGRAPH_AVAILABLE = False

try:
    from langchain_core.runnables import RunnableLambda
    LANGCHAIN_AVAILABLE = True
except ImportError:
    LANGCHAIN_AVAILABLE = False

MEM0_AVAILABLE = importlib.util.find_spec("mem0") is not None

from .agents import AGENTS, NOutputValidator
from .models import AgentRun, AgentStep, Budget, Finding, ReviewState
from .repository import GitHubRepository, classify_entry
from .integrations import (HostedReviewMemory, IntegrationOptions, ModelSpecialist, ModelReviewError,
                             create_model, load_environment, validate_options, MODEL_REVIEW_SECONDS)


# Eager type objects avoid postponed TypedDict annotations resolving against a
# replaced module namespace when Streamlit reloads source between UI actions.
GraphState = TypedDict("GraphState", {"review": dict[str, Any]})


class ReviewRuntime:
    """Central integration point for tools, LangChain, LangGraph, and Mem0."""

    def __init__(self, token: str | None = None, use_memory: bool = False, *,
                 integrations: IntegrationOptions | None = None, checkpoint_path: str | Path | None = None) -> None:
        load_environment()
        self.token = token or os.getenv("GITHUB_TOKEN")
        self.options = integrations or IntegrationOptions(mem0=use_memory)
        self.memory: HostedReviewMemory | None = None
        self.model: Any = None
        self.checkpoint_path = Path(checkpoint_path or Path(__file__).resolve().parents[2] / ".review-state" / "reviews.sqlite")
        self._callbacks: dict[str, Any] = {}
        self._repository_client = None

    def build_graph(self, checkpointer=None):
        """Compile real backend stages; state contains serializable review data only."""
        if not LANGGRAPH_AVAILABLE:
            raise ValueError("LangGraph dependencies are unavailable.")
        graph = graph_factory(GraphState)
        for stage in ("intake", "inventory", "review", "prepare", "human_approval", "finalize"):
            graph.add_node(stage, lambda data, stage=stage: self._graph_stage(stage, data))
        graph.add_edge(START, "intake")
        graph.add_edge("intake", "inventory")
        graph.add_edge("inventory", "review")
        graph.add_edge("review", "prepare")
        graph.add_edge("prepare", "human_approval")
        graph.add_edge("human_approval", "finalize")
        graph.add_edge("finalize", END)
        return graph.compile(checkpointer=checkpointer)

    def _restore(self, data: dict[str, Any]) -> ReviewState:
        state = ReviewState.model_validate(data)
        state._started = perf_counter() - max(0, time() - datetime.fromisoformat(state.created_at).timestamp())
        state._track_steps = True
        for name, callback in self._callbacks.items():
            setattr(state, name, callback)
        return state

    def _graph_stage(self, stage: str, data: GraphState) -> GraphState:
        state = self._restore(data["review"])
        if stage == "intake":
            state.event("intake.started")
            context = self._init(state)
            self._repository_client = context["repo"]
            state.event("intake.completed")
        elif stage in {"inventory", "review"} and state.status != "stopped":
            repo = self._repository_client or GitHubRepository(f"https://github.com/{state.repository}", self.token)
            if stage == "inventory":
                state.event("inventory.started")
                self._inventory(state, {"repo": repo})
                state.event("inventory.finished")
            else:
                self._retrieve_memory(state)
                self._review(state, {"repo": repo})
        elif stage == "prepare":
            self._finish(state, approve=False)
        elif stage == "human_approval" and state.status != "stopped":
            from langgraph.types import interrupt
            approved = interrupt({"review_id": state.review_id, "findings": len(state.verified_findings),
                                  "status": state.status, "message": "Approve or reject this bounded review."})
            if type(approved) is not bool:
                raise ValueError("Approval decision must be a boolean.")
            self._apply_decision(state, approved)
        elif stage == "finalize" and state.approval in {"approved", "dismissed"}:
            self._remember_feedback(state)
            state.report = self.report(state)
        return {"review": state.model_dump()}

    def _invoke_graph(self, state: ReviewState | None = None, *, review_id: str = "", approved: bool | None = None) -> ReviewState:
        from langgraph.checkpoint.sqlite import SqliteSaver
        from langgraph.types import Command
        self.checkpoint_path.parent.mkdir(parents=True, exist_ok=True)
        thread_id = state.review_id if state is not None else review_id
        config = {"configurable": {"thread_id": thread_id}}
        with closing(sqlite3.connect(str(self.checkpoint_path), check_same_thread=False)) as connection:
            graph = self.build_graph(SqliteSaver(connection))
            if state is None:
                saved = graph.get_state(config)
                if not saved.values:
                    raise ValueError("No saved review exists for this ID.")
                previous = self._restore(saved.values["review"])
                if not saved.next:
                    return previous
                if saved.next != ("human_approval",):
                    raise ValueError("This review is not waiting for approval.")
                self.options = IntegrationOptions(**previous.integrations)
                if approved is None:
                    raise ValueError("An explicit approval decision is required.")
                result = graph.invoke(Command(resume=approved), config)
            else:
                state.integrations_used.append("langgraph")
                result = graph.invoke({"review": state.model_dump()}, config)
            return self._restore(result["review"])

    def resume(self, review_id: str, approved: bool) -> ReviewState:
        """Resume an approval checkpoint without rereading GitHub or calling a model."""
        return self._invoke_graph(review_id=review_id, approved=approved)

    def load_review(self, review_id: str) -> ReviewState:
        """Load a local checkpoint without executing nodes or contacting services."""
        from langgraph.checkpoint.sqlite import SqliteSaver
        if not self.checkpoint_path.is_file():
            raise ValueError("No checkpoint database exists yet.")
        with closing(sqlite3.connect(str(self.checkpoint_path), check_same_thread=False)) as connection:
            saved = self.build_graph(SqliteSaver(connection)).get_state({"configurable": {"thread_id": review_id}})
            if not saved.values:
                raise ValueError("No saved review exists for this ID.")
            state = self._restore(saved.values["review"])
            if saved.next and saved.next != ("human_approval",):
                raise ValueError("This checkpoint is mid-run; automatic failure recovery is not supported yet.")
            self.options = IntegrationOptions(**state.integrations)
            return state

    def _retrieve_memory(self, state: ReviewState) -> None:
        if not self.options.mem0 or state.status == "stopped":
            return
        try:
            self.memory = self.memory or HostedReviewMemory()
            state.memory_context = self.memory.retrieve(state)
            state.integrations_used.append("mem0")
            state.event("memory.retrieved", count=len(state.memory_context))
        except Exception as exc:
            state.tool_failures.append({"stage": "memory.search", "error": type(exc).__name__})
            state.event("memory.failed", operation="search", error=type(exc).__name__)

    def _remember_feedback(self, state: ReviewState) -> None:
        if not self.options.mem0 or not state.memory_feedback.strip():
            return
        try:
            self.memory = self.memory or HostedReviewMemory()
            saved = self.memory.remember(state)
            state.event("memory.queued" if saved is False else "memory.saved", content="explicit reviewer feedback only")
        except Exception as exc:
            state.tool_failures.append({"stage": "memory.add", "error": type(exc).__name__})
            state.event("memory.failed", operation="add", error=type(exc).__name__)

    @staticmethod
    def _apply_decision(state: ReviewState, approved: bool) -> None:
        state.approval = "approved" if approved else "dismissed"
        if approved and state.status == "awaiting_human":
            state.status = "complete"
        elif not approved and state.status == "awaiting_human":
            state.status = "stopped"
        state.event("human.approved" if approved else "human.rejected")

    def decide(self, state: ReviewState, approved: bool) -> ReviewState:
        if state.approval in {"approved", "dismissed", "stopped"}:
            return state
        if state.integrations.get("langgraph"):
            return self.resume(state.review_id, approved)
        self._apply_decision(state, approved)
        self._remember_feedback(state)
        state.report = self.report(state)
        return state

    def _init(self, state: ReviewState) -> dict[str, Any]:
        state.status = "running"
        state.event("intake", repository=state.repository)
        repo = GitHubRepository(state.repository, self.token)
        snapshot = repo.resolve_snapshot()
        state.branch, state.commit_sha = snapshot["branch"], snapshot["commit_sha"]
        state.repository = snapshot["repository"]
        state.event("snapshot.pinned", commit_sha=state.commit_sha)
        return {"repo": repo}

    def _inventory(self, state: ReviewState, context: dict[str, Any]) -> None:
        entries = context["repo"].tree(state.commit_sha)
        state.inventory = [classify_entry(entry) for entry in entries.get("tree", [])]
        state.event("inventory.completed", truncated=entries.get("truncated", False), entries=len(state.inventory))
        eligible_entries = [e for e in state.inventory if e["eligible"]]
        # Prefer executable/source files over README and documentation files so a bounded
        # review spends its budget on behavior that agents can actually analyze.
        source_extensions = {".py", ".js", ".jsx", ".ts", ".tsx", ".java", ".go", ".rs", ".rb", ".php", ".c", ".cpp", ".cs", ".sh"}
        risk_terms = ("secure", "security", "secret", "auth", "yaml", "password", "token", "pickle", "shell", "exec", "subprocess", "pydantic")
        eligible_entries.sort(
            key=lambda entry: (
                0 if any(term in entry["path"].lower() for term in risk_terms) else 1,
                0 if Path(entry["path"]).suffix.lower() in source_extensions else 1,
                0 if "test" in entry["path"].lower() else 1,
                entry["path"].lower(),
            )
        )
        eligible = [e["path"] for e in eligible_entries]
        limit = min(len(eligible), state.budget.max_files, state.budget.max_batches * 5)
        state.batches = [eligible[i:min(i + 5, limit)] for i in range(0, limit, 5)]
        for path in eligible[limit:]:
            state.files_skipped.append({"path": path, "reason": "file-or-batch-budget"})
        if limit < len(eligible):
            state.coverage_complete = False
            state.status = "partial"
        if entries.get("truncated"):
            state.coverage_complete = False
            state.status = "partial"
        if not eligible:
            state.status = "stopped"
            state.approval = "stopped"
            state.event("review.stopped", reason="no supported files found")

    def _review(self, state: ReviewState, context: dict[str, Any]) -> None:
        if state.status == "stopped":
            return
        repo = context["repo"]
        files: dict[str, str] = {}
        for entry in state.inventory:
            if not entry["eligible"]:
                state.files_skipped.append({"path": entry["path"], "reason": entry["reason"]})
        entries_by_path = {entry["path"]: entry for entry in state.inventory}
        selected_paths = [path for batch in state.batches for path in batch]
        state.event("read.started")
        for path in selected_paths:
            entry = entries_by_path[path]
            remaining = state.budget.max_total_bytes - state.bytes_read
            if remaining <= 0 or entry.get("size", 0) > min(remaining, state.budget.max_file_bytes):
                state.files_skipped.append({"path": path, "reason": "byte-budget"})
                state.coverage_complete = False
                state.status = "partial"
                continue
            started = perf_counter()
            state.event("file.started", path=path)
            try:
                source = repo.read_file(state.commit_sha, path, min(remaining, state.budget.max_file_bytes))
                size = len(source.encode("utf-8"))
                if size > min(remaining, state.budget.max_file_bytes):
                    raise ValueError("File exceeds remaining byte budget")
                files[path] = source
                state.source_files[path] = source
                state.source_contents[path] = source
                state.bytes_read += size
                state.files_read.append(path)
                state.event("file.completed", path=path, bytes=size, duration_ms=round((perf_counter() - started) * 1000, 2))
            except Exception as exc:
                state.coverage_complete = False
                state.tool_failures.append({"path": path, "error": str(exc)})
                state.event("file.failed", path=path, error=str(exc), duration_ms=round((perf_counter() - started) * 1000, 2))
        state.event("read.completed")
        state.event("dispatch.started")
        specialists = [agent for agent in AGENTS if not state._track_steps or agent.name not in {"N-OUTPUT VALIDATOR", "N-ORCHESTRATOR"}]
        if self.options.langchain:
            self.model = self.model or create_model()
            deadline = perf_counter() + MODEL_REVIEW_SECONDS
            state.scope_notes.append("Model phase: 180-second wall-clock budget; each request waits at most 60 seconds, without SDK retries. A timeout stops subsequent model roles and yields a partial report.")
            specialists = [ModelSpecialist(agent, self.model, deadline=deadline) for agent in AGENTS if agent.category in {"bug", "vulnerability", "missing_test"}]
        for run in state.agent_runs:
            run.input_files = list(files)
        state.event("dispatch.completed")
        calls = 0
        for agent in specialists:
            if calls >= state.budget.max_agent_calls:
                state.coverage_complete = False
                state.status = "partial"
                state.event("budget.exhausted", budget="max_agent_calls")
                break
            calls += 1
            agent_run = next((run for run in state.agent_runs if run.agent_name == agent.name), None)
            if agent_run is None:
                agent_run = AgentRun(agent_name=agent.name, input_files=list(files))
                state.agent_runs.append(agent_run)
            agent_run.status = "running"
            step = AgentStep(label="Static review", status="running", started_at=time())
            if agent.category not in {"bug", "vulnerability", "missing_test"}:
                agent_run.steps.append(step)
            started = perf_counter()
            state.event("agent.started", agent=agent.name)
            try:
                produced = agent.review(state, files) if hasattr(agent, "review") else []
                for finding in produced:
                    finding.agent_name = agent.name
                state.candidate_findings.extend(produced)
                agent_run.candidate_finding_ids = [finding.id for finding in produced]
                agent_run.status = "completed"
                agent_run.duration_ms = round((perf_counter() - started) * 1000, 2)
                step.status, step.duration_ms = "completed", agent_run.duration_ms
                state.event("agent.completed", agent=agent.name, candidates=len(produced), duration_ms=agent_run.duration_ms)
            except Exception as exc:
                state.coverage_complete = False
                state.status = "partial"
                agent_run.status = "failed"
                agent_run.error = str(exc)
                agent_run.duration_ms = round((perf_counter() - started) * 1000, 2)
                step.status, step.duration_ms = "failed", agent_run.duration_ms
                state.tool_failures.append({"agent": agent.name, "error": str(exc)})
                state.event("agent.failed", agent=agent.name, error=str(exc), duration_ms=agent_run.duration_ms)
                if isinstance(exc, ModelReviewError) and exc.blocks_run:
                    state.event("dispatch.stopped", reason="Model deadline or provider authorization, route or credit configuration blocks this run.")
                    break
        state.event("collect.started")
        before_validation = list(state.candidate_findings)
        state.all_candidate_findings = list(before_validation)
        state.event("collect.completed")
        started = perf_counter()
        state.event("validation.started")
        validated = NOutputValidator().validate(before_validation)
        state.event("validation.completed", duration_ms=round((perf_counter() - started) * 1000, 2))
        accepted_ids = {finding.id for finding in validated}
        validator_run = next((run for run in state.agent_runs if run.agent_name == NOutputValidator.name), None)
        if validator_run is not None:
            validator_run.input_finding_ids = [finding.id for finding in before_validation]
            validator_run.accepted_finding_ids = [finding.id for finding in validated]
            validator_run.rejected_count = len(before_validation) - len(validated)
        state.candidate_findings = validated
        for agent_run in state.agent_runs:
            if agent_run.agent_name != NOutputValidator.name:
                agent_run.accepted_finding_ids = [finding_id for finding_id in agent_run.candidate_finding_ids if finding_id in accepted_ids]
        started = perf_counter()
        state.event("verification.started")
        state.verified_findings = self.verify(state, files)
        state.event("verification.completed", duration_ms=round((perf_counter() - started) * 1000, 2))
        verified_ids = {finding.id for finding in state.verified_findings}
        for agent_run in state.agent_runs:
            agent_run.verified_finding_ids = [finding_id for finding_id in agent_run.accepted_finding_ids if finding_id in verified_ids]

    def verify(self, state: ReviewState, files: dict[str, str]) -> list[Finding]:
        seen: dict[tuple[str, int, str], Finding] = {}
        verified: list[Finding] = []
        for finding in state.candidate_findings:
            source = files.get(finding.path, "")
            if not source:
                finding.verdict, finding.verification_notes = "uncertain", "Cited file was not available in the bounded read set."
            elif finding.end_line > len(source.splitlines()):
                finding.verdict, finding.verification_notes = "unsupported", "Cited line is outside the pinned file content."
            else:
                key = (finding.path, finding.start_line, finding.title.lower())
                if key in seen:
                    finding.verdict, finding.duplicate_of = "duplicate", seen[key].id
                else:
                    finding.verdict = "uncertain" if finding.assumptions else "supported"
                    finding.verification_notes = "Pinned path and line verified. " + ("Stated assumptions require human verification." if finding.assumptions else "Static rule evidence supports this finding; human review remains required.")
                    seen[key] = finding
            finding.priority = {"critical": 100, "high": 85, "medium": 60, "low": 30, "info": 10}[finding.severity]
            verified.append(finding)
        return sorted(verified, key=lambda f: (-f.priority, f.path, f.start_line))

    def run(self, repository: str, approve: bool = False, *, budget: Budget | None = None, progress=None, progress_callback=None, on_progress=None, memory_feedback: str = "") -> ReviewState:
        validate_options(self.options)
        self._callbacks = {"_progress_callback": progress_callback, "_on_progress": on_progress, "_progress": progress}
        state = ReviewState(repository=repository, budget=budget or Budget())
        state.integrations = self.options.model_dump()
        state.scope_policy.update({"analysis_languages": ["Python"], "other_files": "inventory and source retention only; no semantic analysis", "notebooks": "unsupported: cell-to-JSON citation mapping unavailable"})
        state._progress_callback = progress_callback
        state._on_progress = on_progress
        state._progress = progress
        state._track_steps = True
        state.agent_runs = [AgentRun(agent_name=agent.name) for agent in AGENTS]
        if self.options.langchain:
            state.scope_notes = ["Model review covers bounded Python source chunks; candidate semantics require human review.",
                                 "Other file types are retained for inventory only. Model context is capped at 24,000 numbered source characters per request."]
        state.memory_feedback = memory_feedback[:2000]
        if self.options.langgraph:
            result = self._invoke_graph(state)
            return self.decide(result, True) if approve and result.approval == "pending" else result
        started = perf_counter()
        state.event("intake.started")
        context = self._init(state)
        state.event("intake.completed", duration_ms=round((perf_counter() - started) * 1000, 2))
        started = perf_counter()
        state.event("inventory.started")
        self._inventory(state, context)
        state.event("inventory.finished", duration_ms=round((perf_counter() - started) * 1000, 2))
        self._retrieve_memory(state)
        self._review(state, context)
        self._finish(state, approve=approve)
        if approve:
            self._remember_feedback(state)
            state.report = self.report(state)
        return state

    def _finish(self, state: ReviewState, approve: bool = False) -> None:
        if state.status == "stopped":
            state.event("report.started")
            state.report = self.report(state)
            state.event("report.completed")
            return
        state.status = "complete" if not state.tool_failures and state.status != "partial" else "partial"
        state.approval = "approved" if approve else "pending"
        if not approve and state.status != "partial":
            state.status = "awaiting_human"
        state.event("review.completed", status=state.status, coverage_complete=state.coverage_complete, bytes_read=state.bytes_read)
        state.event("report.started")
        state.report = self.report(state)
        state.event("report.completed")

    @staticmethod
    def report(state: ReviewState) -> dict[str, Any]:
        return {"integrations": state.integrations, "integrations_used": state.integrations_used, "model_calls": state.model_calls, "model_usage": state.model_usage, "repository": state.repository, "branch": state.branch, "commit_sha": state.commit_sha, "status": state.status, "approval": state.approval, "scope": {"inventory": len(state.inventory), "files_read": len(state.files_read), "files_skipped": len(state.files_skipped), "failures": len(state.tool_failures), "coverage_complete": state.coverage_complete, "notes": state.scope_notes, "policy": state.scope_policy, "budget": state.budget.model_dump()}, "agent_runs": [run.model_dump() for run in state.agent_runs], "findings": [f.model_dump() for f in state.verified_findings], "events": state.events, "human_feedback": state.human_feedback, "external_writes": False}

