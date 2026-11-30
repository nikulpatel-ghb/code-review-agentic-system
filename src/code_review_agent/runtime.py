from __future__ import annotations

import os
from time import perf_counter
from typing import Any

try:
    from langgraph.graph import END, START, StateGraph
    LANGGRAPH_AVAILABLE = True
except ImportError:  # deterministic fallback keeps the app usable while dependencies are unavailable
    END = START = StateGraph = None
    LANGGRAPH_AVAILABLE = False

try:
    from langchain_core.runnables import RunnableLambda
    LANGCHAIN_AVAILABLE = True
except ImportError:
    RunnableLambda = None
    LANGCHAIN_AVAILABLE = False

try:
    from mem0 import Memory
    MEM0_AVAILABLE = True
except ImportError:
    Memory = None
    MEM0_AVAILABLE = False

from .agents import AGENTS, NOutputValidator
from .models import AgentRun, Finding, ReviewState
from .repository import GitHubRepository, classify_entry


class ReviewRuntime:
    """Central integration point for tools, LangChain, LangGraph, and Mem0."""

    def __init__(self, token: str | None = None, use_memory: bool = True) -> None:
        self.token = token or os.getenv("GITHUB_TOKEN")
        self.memory = None
        if use_memory and MEM0_AVAILABLE and os.getenv("MEM0_API_KEY"):
            self.memory = Memory()

    def build_graph(self):
        """Build the visible LangGraph control flow when LangGraph is installed."""
        if not LANGGRAPH_AVAILABLE:
            return None
        graph = StateGraph(dict)
        graph.add_node("intake", lambda data: data)
        graph.add_node("inventory", lambda data: data)
        graph.add_node("specialists", lambda data: data)
        graph.add_node("verify", lambda data: data)
        graph.add_node("human_approval", lambda data: data)
        graph.add_edge(START, "intake")
        graph.add_edge("intake", "inventory")
        graph.add_edge("inventory", "specialists")
        graph.add_edge("specialists", "verify")
        graph.add_edge("verify", "human_approval")
        graph.add_edge("human_approval", END)
        return graph.compile()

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
        eligible = [e["path"] for e in state.inventory if e["eligible"]]
        state.batches = [eligible[i:i + 5] for i in range(0, min(len(eligible), state.budget.max_files), 5)]
        if entries.get("truncated"):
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
            if not entry["eligible"] or len(files) >= state.budget.max_files:
                if not entry["eligible"]:
                    state.files_skipped.append({"path": entry["path"], "reason": entry["reason"]})
                continue
            try:
                files[entry["path"]] = repo.read_file(state.commit_sha, entry["path"], state.budget.max_file_bytes)
                state.files_read.append(entry["path"])
            except Exception as exc:
                state.tool_failures.append({"path": entry["path"], "error": str(exc)})
        for agent in AGENTS:
            agent_run = AgentRun(agent_name=agent.name, status="running", input_files=list(files))
            state.agent_runs.append(agent_run)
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
                state.event("agent.completed", agent=agent.name, candidates=len(produced), duration_ms=agent_run.duration_ms)
            except Exception as exc:
                agent_run.status = "failed"
                agent_run.error = str(exc)
                agent_run.duration_ms = round((perf_counter() - started) * 1000, 2)
                state.tool_failures.append({"agent": agent.name, "error": str(exc)})
                state.event("agent.failed", agent=agent.name, error=str(exc), duration_ms=agent_run.duration_ms)
        before_validation = list(state.candidate_findings)
        validated = NOutputValidator().validate(before_validation)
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
        state.verified_findings = self.verify(state, files)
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
            elif finding.start_line > len(source.splitlines()):
                finding.verdict, finding.verification_notes = "unsupported", "Cited line is outside the pinned file content."
            else:
                key = (finding.path, finding.start_line, finding.title.lower())
                if key in seen:
                    finding.verdict, finding.duplicate_of = "duplicate", seen[key].id
                else:
                    finding.verdict, finding.verification_notes = "supported", "Pinned path and line were found; semantic judgment remains human-reviewed."
                    seen[key] = finding
            finding.priority = {"critical": 100, "high": 85, "medium": 60, "low": 30, "info": 10}[finding.severity]
            verified.append(finding)
        return sorted(verified, key=lambda f: (-f.priority, f.path, f.start_line))

    def run(self, repository: str, approve: bool = False) -> ReviewState:
        state = ReviewState(repository=repository)
        context = self._init(state)
        self._inventory(state, context)
        self._review(state, context)
        if state.status == "stopped":
            state.report = self.report(state)
            return state
        state.status = "complete" if not state.tool_failures and state.status != "partial" else "partial"
        state.approval = "approved" if approve else "pending"
        state.status = "complete" if approve and state.status != "partial" else ("awaiting_human" if not approve else state.status)
        state.report = self.report(state)
        if self.memory is not None:
            self.memory.add([{"role": "user", "content": f"Review {state.repository} at {state.commit_sha}"}], user_id=state.review_id)
        return state

    @staticmethod
    def report(state: ReviewState) -> dict[str, Any]:
        return {"repository": state.repository, "branch": state.branch, "commit_sha": state.commit_sha, "status": state.status, "scope": {"inventory": len(state.inventory), "files_read": len(state.files_read), "files_skipped": len(state.files_skipped), "failures": len(state.tool_failures)}, "agent_runs": [run.model_dump() for run in state.agent_runs], "findings": [f.model_dump() for f in state.verified_findings], "events": state.events, "human_feedback": state.human_feedback, "external_writes": False}

