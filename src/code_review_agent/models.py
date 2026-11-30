from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Literal
from uuid import uuid4

from pydantic import BaseModel, Field, model_validator

Severity = Literal["critical", "high", "medium", "low", "info"]
Confidence = Literal["high", "medium", "low"]
Verdict = Literal["supported", "uncertain", "unsupported", "duplicate"]
Status = Literal["created", "running", "awaiting_human", "complete", "partial", "stopped"]
AgentStatus = Literal["pending", "running", "completed", "failed"]


class Budget(BaseModel):
    max_files: int = 20
    max_file_bytes: int = 100_000
    max_total_bytes: int = 2_000_000
    max_batches: int = 10
    max_agent_calls: int = 50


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


class AgentRun(BaseModel):
    agent_name: str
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
    verified_findings: list[Finding] = Field(default_factory=list)
    agent_runs: list[AgentRun] = Field(default_factory=list)
    report: dict[str, Any] = Field(default_factory=dict)
    human_feedback: str = ""
    approval: Literal["pending", "approved", "dismissed", "stopped"] = "pending"
    events: list[dict[str, Any]] = Field(default_factory=list)
    created_at: str = Field(default_factory=lambda: datetime.now(timezone.utc).isoformat())

    def event(self, name: str, **data: Any) -> None:
        self.events.append({"name": name, "at": datetime.now(timezone.utc).isoformat(), **data})

