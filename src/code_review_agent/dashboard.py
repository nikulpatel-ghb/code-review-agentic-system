
"""Interactive, isolated review dashboard and per-session background execution."""
from __future__ import annotations

import base64
import inspect
import logging
import os
from pathlib import Path
from threading import Lock, Thread
from time import perf_counter
from typing import Any

import streamlit as st

from .downloads import register_report
from .models import Budget, ReviewState
from .reporting import create_excel_report
from .repository import validate_repository_url
from .runtime import LANGCHAIN_AVAILABLE, LANGGRAPH_AVAILABLE, MEM0_AVAILABLE, ReviewRuntime
from .integrations import IntegrationOptions, availability, load_environment, validate_options

ROOT = Path(__file__).resolve().parents[2]
HERE = Path(__file__).resolve().parent
NAMES = ("N-ORCHESTRATOR", "N-BUG FINDER", "N-VULNERABILITY FINDER", "N-MISSED TEST FINDER", "N-OUTPUT VALIDATOR")
PLANNED_STEPS = {
    NAMES[0]: ["Pin repository commit", "Plan bounded read set", "Read source and test files", "Dispatch specialists", "Collect agent results"],
    NAMES[1]: ["Parse Python source", "Check mutable defaults and failure paths", "Attach source evidence"],
    NAMES[2]: ["Parse security-sensitive calls", "Inspect execution and deserialization", "Check TLS and credential patterns"],
    NAMES[3]: ["Map source files to related tests", "Inspect public callable behavior", "Propose missing regression assertions"],
    NAMES[4]: ["Validate finding contracts", "Check pinned evidence and duplicates", "Prepare human review report"],
}


def empty_run(name: str) -> dict[str, Any]:
    return {
        "agent_name": name, "status": "pending", "input_files": [],
        "input_finding_ids": [], "candidate_finding_ids": [], "accepted_finding_ids": [],
        "verified_finding_ids": [], "rejected_count": 0, "duration_ms": None, "error": None,
        "steps": [{"label": label, "status": "pending", "duration_ms": None} for label in PLANNED_STEPS[name]],
    }


class ReviewJob:
    """Worker owns the runtime; UI only reads snapshots protected by a lock."""

    def __init__(self, repository: str, limits: dict[str, int], integrations: IntegrationOptions | None = None, feedback: str = ""):
        self.lock = Lock()
        self.state = ReviewState(repository=repository).model_dump()
        self.error = ""
        self.running = True
        self.excel = ""
        self.options = integrations or IntegrationOptions()
        self.feedback = feedback
        self.updated_at = perf_counter()
        self.runtime = ReviewRuntime(integrations=self.options)
        self.thread = Thread(target=self._run, args=(repository, limits), daemon=True)

    def snapshot(self) -> tuple[dict, bool, str, str]:
        with self.lock:
            state = dict(self.state)
            delta = max(0, (perf_counter() - self.updated_at) * 1000) if self.running else 0
            state["agent_runs"] = [{**run, "steps": [
                {**step, "live_elapsed_ms": (step.get("duration_ms") or 0) + delta}
                if step.get("status") == "running" else dict(step)
                for step in run.get("steps", [])]} for run in self.state.get("agent_runs", [])]
            return state, self.running, self.error, self.excel

    def progress(self, value: Any) -> None:
        if isinstance(value, ReviewState):
            payload = value.model_dump()
        elif isinstance(value, dict) and "repository" in value and "agent_runs" in value:
            payload = value
        else:
            return
        with self.lock:
            self.state = payload
            self.updated_at = perf_counter()

    def _run(self, repository: str, limits: dict[str, int]) -> None:
        try:
            runtime = self.runtime
            options: dict[str, Any] = {"approve": False, "memory_feedback": self.feedback}
            params = inspect.signature(runtime.run).parameters
            budget = Budget(**limits, max_batches=max(1, (limits["max_files"] + 4) // 5))
            if "budget" in params:
                options["budget"] = budget
            for name in ("on_progress", "progress", "progress_callback"):
                if name in params:
                    options[name] = self.progress
                    break
            state = runtime.run(repository, **options)
            excel = register_report(create_excel_report(state), state.review_id)
            with self.lock:
                self.state = state.model_dump()
                self.excel = excel
        except Exception as exc:
            with self.lock:
                self.error = str(exc)
                self.state["status"] = "stopped"
                self.state["approval"] = "stopped"
                for run in self.state.get("agent_runs", []):
                    if run["status"] == "running":
                        run["status"] = "failed"
                        run["error"] = str(exc)
                    for step in run.get("steps", []):
                        if step["status"] == "running":
                            step["status"] = "failed"
        finally:
            with self.lock:
                self.running = False

    def decide(self, approved: bool) -> None:
        with self.lock:
            if self.running:
                return
            state = ReviewState.model_validate(self.state)
            # Rebuild the lightweight adapter after source hot reload; checkpoints
            # and plain state survive, imported graph classes need not.
            self.runtime = ReviewRuntime(integrations=IntegrationOptions(**state.integrations),
                                         checkpoint_path=self.runtime.checkpoint_path)
            state = self.runtime.decide(state, approved)
            self.state = state.model_dump()
            self.excel = register_report(create_excel_report(state), state.review_id, self.excel)


@st.cache_resource
def dashboard_component(asset_version: tuple[int, int]):
    font_css = ""
    for suffix, weight in (("Regular", 400), ("Bold", 700)):
        font = base64.b64encode((ROOT / "assets" / f"JetBrainsMono-{suffix}.ttf").read_bytes()).decode("ascii")
        font_css += f'@font-face {{font-family:"JetBrains Mono";font-weight:{weight};font-style:normal;src:url(data:font/ttf;base64,{font}) format("truetype");font-display:swap;}}\n'
    return st.components.v2.component(
        f"n_code_review_dashboard_{asset_version[0]}_{asset_version[1]}",
        html='<div id="review-root"></div>',
        css=font_css + HERE.joinpath("dashboard.css").read_text(encoding="utf-8"),
        js=HERE.joinpath("dashboard.js").read_text(encoding="utf-8"),
        isolate_styles=True,
    )


def normalize_state(raw: dict) -> dict:
    """Supply pending workflow structure even before a repository is submitted."""
    data = dict(raw)
    runs = []
    for name in NAMES:
        run = next((dict(item) for item in data.get("agent_runs", []) if item["agent_name"] == name), empty_run(name))
        if not run.get("steps"):
            # Old saved sessions contain no measured task data; never invent durations.
            run["steps"] = [{
                "label": "Review completed (legacy session)" if run["status"] == "completed" else label,
                "status": run["status"], "duration_ms": run.get("duration_ms"),
            } for label in (PLANNED_STEPS[name][:1] if run["status"] == "completed" else PLANNED_STEPS[name])]
        # Only render server-monotonic samples supplied by the worker snapshot.
        run["steps"] = [dict(step) for step in run["steps"]]
        for step in run["steps"]:
            if step.get("status") == "running":
                step["live_elapsed_ms"] = step.get("live_elapsed_ms", step.get("duration_ms") or 0)
        runs.append(run)
    data["agent_runs"] = runs
    source = data.get("source_contents") or data.get("source_files") or {}
    findings = []
    for raw_finding in data.get("verified_findings", []):
        finding = dict(raw_finding)
        if not finding.get("original_code"):
            lines = source.get(finding["path"], "").splitlines()
            finding["original_code"] = "\n".join(
                f"{number}: {line}" for number, line in enumerate(
                    lines[finding["start_line"] - 1:finding["end_line"]], finding["start_line"]
                )
            )
        findings.append(finding)
    data["verified_findings"] = findings
    # Do not send the entire source set or duplicate report to the browser each tick.
    data.pop("source_files", None)
    data.pop("source_contents", None)
    data.pop("report", None)
    return data


def render_dashboard() -> None:
    load_environment()
    st.session_state.setdefault("nr_theme", "light")
    st.session_state.setdefault("nr_repository", os.getenv("REVIEW_REPO_URL", "https://github.com/balapriyac/python-basics"))
    st.session_state.setdefault("nr_limits", {"max_files": 20, "max_file_bytes": 500_000, "max_total_bytes": 10_000_000})
    st.session_state.setdefault("nr_error", "")
    st.session_state.setdefault("nr_integrations", IntegrationOptions().model_dump())
    st.session_state.setdefault("nr_feedback", "")
    background = "#0c1321" if st.session_state.nr_theme == "dark" else "#ffffff"
    st.html(f"""<style>
      .stApp, [data-testid="stAppViewContainer"] {{background:{background};}}
      [data-testid="stHeader"], footer {{display:none;}}
      [data-testid="stMainBlockContainer"] {{padding:0;max-width:1600px;}}
      [data-testid="stMain"] {{padding:0;}}
    </style>""")
    job = st.session_state.get("nr_job")

    was_running = job is not None and job.running

    @st.fragment(run_every=1.0 if was_running else None)
    def live_dashboard():
        current = st.session_state.get("nr_job")
        if current is None:
            raw = ReviewState(repository=st.session_state.nr_repository).model_dump()
            running, error, excel = False, st.session_state.nr_error, ""
        else:
            raw, running, error, excel = current.snapshot()
        asset_version = (HERE.joinpath("dashboard.js").stat().st_mtime_ns, HERE.joinpath("dashboard.css").stat().st_mtime_ns)
        result = dashboard_component(asset_version)(
            key="nr_dashboard",
            data={
                "theme": st.session_state.nr_theme,
                "repository": st.session_state.nr_repository,
                "limits": st.session_state.nr_limits,
                "review": normalize_state(raw),
                "empty_runs": [empty_run(name) for name in NAMES],
                "running": running,
                "error": error or st.session_state.nr_error,
                "excel": excel,
                "github_token": bool(os.getenv("GITHUB_TOKEN")),
                "integrations": st.session_state.nr_integrations,
                "integration_availability": availability(),
                "feedback": st.session_state.nr_feedback,
            },
            on_action_change=lambda: None,
            width="stretch",
            height="content",
        )
        action = getattr(result, "action", None)
        if action and action.get("id") and action["id"] != st.session_state.get("nr_last_action"):
            st.session_state.nr_last_action = action["id"]
            kind = action.get("type")
            if kind == "theme":
                st.session_state.nr_theme = "dark" if action.get("theme") == "dark" else "light"
                st.rerun()
            elif kind == "integrations" and not running:
                try:
                    selected = IntegrationOptions.model_validate(action.get("integrations", {}))
                    st.session_state.nr_integrations = selected.model_dump()
                    st.session_state.nr_feedback = str(action.get("feedback", ""))[:2000]
                except ValueError:
                    st.session_state.nr_error = "Invalid integration settings."
                st.rerun()
            elif kind == "run" and not running:
                try:
                    repository = action.get("repository", "").strip()
                    validate_repository_url(repository)
                    limits = {key: int(action["limits"][key]) for key in st.session_state.nr_limits}
                    if not 1 <= limits["max_files"] <= 1000 or not 1000 <= limits["max_file_bytes"] <= 2_000_000 or not 10_000 <= limits["max_total_bytes"] <= 20_000_000:
                        raise ValueError("Review limits are outside the supported range.")
                    st.session_state.nr_repository = repository
                    st.session_state.nr_limits = limits
                    st.session_state.nr_error = ""
                    integrations = IntegrationOptions.model_validate(action.get("integrations", {}))
                    validate_options(integrations)
                    feedback = str(action.get("feedback", ""))[:2000]
                    st.session_state.nr_integrations = integrations.model_dump()
                    st.session_state.nr_feedback = feedback
                    new_job = ReviewJob(repository, limits, integrations, feedback)
                    st.session_state.nr_job = new_job
                    new_job.thread.start()
                except (ValueError, KeyError, TypeError) as exc:
                    st.session_state.nr_error = str(exc)
                st.rerun()
            elif kind == "restore" and not running:
                try:
                    runtime = ReviewRuntime()
                    state = runtime.load_review(str(action.get("review_id", "")))
                    restored = ReviewJob(state.repository, state.budget.model_dump(include={"max_files", "max_file_bytes", "max_total_bytes"}))
                    restored.runtime = runtime
                    restored.state = state.model_dump()
                    restored.running = False
                    restored.excel = register_report(create_excel_report(state), state.review_id)
                    st.session_state.nr_job = restored
                    st.session_state.nr_repository = state.repository if state.repository.startswith("https://") else f"https://github.com/{state.repository}"
                    st.session_state.nr_limits = state.budget.model_dump(include={"max_files", "max_file_bytes", "max_total_bytes"})
                    st.session_state.nr_integrations = state.integrations
                    st.session_state.nr_feedback = state.memory_feedback
                    st.session_state.nr_error = ""
                except Exception as exc:
                    logging.getLogger(__name__).exception("Checkpoint restoration failed")
                    st.session_state.nr_error = str(exc)
                st.rerun()
            elif kind in {"approve", "reject"} and current is not None and not running:
                try:
                    current.decide(kind == "approve")
                    st.session_state.nr_error = ""
                except Exception as exc:
                    logging.getLogger(__name__).exception("Checkpoint decision failed")
                    st.session_state.nr_error = f"Could not apply decision ({type(exc).__name__}). Restore the saved checkpoint and retry."
                st.rerun()
        if current is not None and not running and was_running:
            st.rerun()

    live_dashboard()

