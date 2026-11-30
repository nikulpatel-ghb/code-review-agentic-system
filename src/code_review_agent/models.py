from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Literal
from uuid import uuid4

from pydantic import BaseModel, Field, PrivateAttr, model_validator
from threading import RLock
from time import perf_counter, time
from copy import deepcopy

Severity = Literal["critical", "high", "medium", "low", "info"]
Confidence = Literal["high", "medium", "low"]
Verdict = Literal["supported", "uncertain", "unsupported", "duplicate"]
Status = Literal["created", "running", "awaiting_human", "complete", "partial", "stopped"]
AgentStatus = Literal["pending", "running", "completed", "failed"]


class Budget(BaseModel):
    max_files: int = Field(default=50, ge=0)
    max_file_bytes: int = Field(default=100_000, ge=0)
    max_total_bytes: int = Field(default=2_000_000, ge=0)
    max_batches: int = Field(default=10, ge=0)
    max_agent_calls: int = Field(default=50, ge=0)


class Finding(BaseModel):
    id: str = Field(default_factory=lambda: f"F-{uuid4().hex[:8]}")
    category: Literal["bug", "vulnerability", "missing_test", "other"]
    severity: Severity = "medium"
    confidence: Confidence = "medium"
    verdict: Verdict = "uncertain"
    title: str
    repository: str
    commit_sha: str
    path: str
    start_line: int = Field(ge=1)
    end_line: int = Field(ge=1)
    evidence: str = Field(min_length=1)
    trigger: str = Field(min_length=1)
    impact: str = Field(min_length=1)
    assumptions: list[str] = Field(default_factory=list)
    recommendation: str = Field(min_length=1)
    suggested_code: str = ""
    suggested_test: str = Field(min_length=1)
    duplicate_of: str | None = None
    verification_notes: str = ""
    priority: int = Field(default=50, ge=0, le=100)
    agent_name: str = ""

    @model_validator(mode="after")
    def validate_location(self) -> "Finding":
        if self.end_line < self.start_line:
            raise ValueError("end_line must be >= start_line")
        return self


class AgentStep(BaseModel):
    _clock_started: float = PrivateAttr(default_factory=perf_counter)
    label: str
    status: AgentStatus = "pending"
    duration_ms: float | None = None
    started_at: float | None = None
    detail: str = ""


class AgentRun(BaseModel):
    agent_name: str
    steps: list[AgentStep] = Field(default_factory=list)
    status: AgentStatus = "pending"
    input_files: list[str] = Field(default_factory=list)
    input_finding_ids: list[str] = Field(default_factory=list)
    candidate_finding_ids: list[str] = Field(default_factory=list)
    accepted_finding_ids: list[str] = Field(default_factory=list)
    verified_finding_ids: list[str] = Field(default_factory=list)
    rejected_count: int = 0
    duration_ms: float | None = None
    error: str | None = None


class ReviewState(BaseModel):
    _event_lock: Any = PrivateAttr(default_factory=RLock)
    _progress_callback: Any = PrivateAttr(default=None)
    _on_progress: Any = PrivateAttr(default=None)
    _progress: Any = PrivateAttr(default=None)
    _track_steps: bool = PrivateAttr(default=False)
    _started: float = PrivateAttr(default_factory=perf_counter)
    source_files: dict[str, str] = Field(default_factory=dict)
    source_contents: dict[str, str] = Field(default_factory=dict)
    scope_notes: list[str] = Field(default_factory=lambda: ["Semantic static analysis covers Python .py files only. Other supported files are inventoried and retained as source text, not semantically analyzed.", "Notebook code cells are not analyzed because reliable original JSON line mapping is unavailable.", "Missing-test findings use module-path filename associations, not measured test coverage."])
    bytes_read: int = 0
    integrations: dict[str, bool] = Field(default_factory=lambda: {"langchain": False, "langgraph": False, "mem0": False})
    integrations_used: list[str] = Field(default_factory=list)
    model_calls: int = 0
    model_usage: list[dict[str, Any]] = Field(default_factory=list)
    memory_context: list[str] = Field(default_factory=list)
    memory_feedback: str = ""
    coverage_complete: bool = True
    repository: str
    commit_sha: str = ""
    branch: str = ""
    review_id: str = Field(default_factory=lambda: uuid4().hex)
    status: Status = "created"
    scope_policy: dict[str, Any] = Field(default_factory=lambda: {"extensions": [".md", ".txt", ".rst", ".yml", ".yaml", ".json", ".toml", ".xml", ".properties", ".cfg", ".in", ".lock", ".js", ".jsx", ".ts", ".tsx", ".mjs", ".cjs", ".html", ".css", ".scss", ".svg", ".py", ".java", ".c", ".h", ".cpp", ".cs", ".go", ".rs", ".php", ".rb", ".sh", ".gitignore"], "read_only": True})
    inventory: list[dict[str, Any]] = Field(default_factory=list)
    batches: list[list[str]] = Field(default_factory=list)
    files_read: list[str] = Field(default_factory=list)
    files_skipped: list[dict[str, Any]] = Field(default_factory=list)
    tool_failures: list[dict[str, Any]] = Field(default_factory=list)
    budget: Budget = Field(default_factory=Budget)
    candidate_findings: list[Finding] = Field(default_factory=list)
    all_candidate_findings: list[Finding] = Field(default_factory=list)
    verified_findings: list[Finding] = Field(default_factory=list)
    agent_runs: list[AgentRun] = Field(default_factory=list)
    report: dict[str, Any] = Field(default_factory=dict)
    human_feedback: str = ""
    approval: Literal["pending", "approved", "dismissed", "stopped"] = "pending"
    events: list[dict[str, Any]] = Field(default_factory=list)
    created_at: str = Field(default_factory=lambda: datetime.now(timezone.utc).isoformat())

    def event(self, name: str, **data: Any) -> None:
        with self._event_lock:
            phases = {"intake": ("N-ORCHESTRATOR", "Pin snapshot"), "inventory": ("N-ORCHESTRATOR", "Inventory"), "read": ("N-ORCHESTRATOR", "Read sources"), "dispatch": ("N-ORCHESTRATOR", "Dispatch specialists"), "collect": ("N-ORCHESTRATOR", "Collect findings"), "validation": ("N-OUTPUT VALIDATOR", "Validate findings"), "verification": ("N-OUTPUT VALIDATOR", "Verify evidence"), "report": ("N-OUTPUT VALIDATOR", "Build report")}
            phase, _, action = name.partition(".")
            if self._track_steps and phase in phases and action in {"started", "completed", "finished"}:
                agent, label = phases[phase]
                run = next((r for r in self.agent_runs if r.agent_name == agent), None)
                if run is None:
                    run = AgentRun(agent_name=agent, status="running")
                    self.agent_runs.append(run)
                if action == "started":
                    for previous in run.steps:
                        if previous.status == "running":
                            previous.status = "completed"
                            previous.duration_ms = round((perf_counter() - previous._clock_started) * 1000, 2)
                    run.status = "running"
                    run.steps.append(AgentStep(label=label, status="running", started_at=time()))
                else:
                    step = next((s for s in reversed(run.steps) if s.label == label and s.status == "running"), None)
                    if step is not None:
                        step.status = "completed"
                        step.duration_ms = data.get("duration_ms", round((perf_counter() - step._clock_started) * 1000, 2))
                    run.duration_ms = sum(s.duration_ms or 0 for s in run.steps)
                    run.status = "completed"
            event = {"name": name, "at": datetime.now(timezone.utc).isoformat(), "elapsed_ms": round((perf_counter() - self._started) * 1000, 2), **data}
            self.events.append(event)
            for live_run in self.agent_runs:
                for live_step in live_run.steps:
                    if live_step.status == "running":
                        live_step.duration_ms = round((perf_counter() - live_step._clock_started) * 1000, 2)
            if self._progress_callback is not None:
                try:
                    self._progress_callback(deepcopy(event))
                except Exception as exc:
                    self.tool_failures.append({"stage": "progress_callback", "error": str(exc)})
            if self._on_progress is not None:
                try:
                    self._on_progress(deepcopy(self.model_dump()))
                except Exception as exc:
                    self.tool_failures.append({"stage": "on_progress", "error": str(exc)})
            if self._progress is not None:
                try:
                    self._progress(ReviewState.model_validate(deepcopy(self.model_dump())))
                except Exception as exc:
                    self.tool_failures.append({"stage": "progress", "error": str(exc)})

