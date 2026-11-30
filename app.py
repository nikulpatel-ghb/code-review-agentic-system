from __future__ import annotations

import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent / "src"))
import streamlit as st

from code_review_agent.reporting import export_report
from code_review_agent.repository import validate_repository_url
from code_review_agent.runtime import LANGCHAIN_AVAILABLE, LANGGRAPH_AVAILABLE, MEM0_AVAILABLE, ReviewRuntime


def render_agent_pipeline(state) -> None:
    runs = getattr(state, "agent_runs", [])
    if not runs:
        return

    st.subheader("Agent contribution pipeline")
    st.caption(
        f"Bounded read set: {len(state.files_read)} files read (maximum {state.budget.max_files}). "
        "Each card shows the agent's output and how it moved through validation and verification."
    )
    st.markdown("**Read set** → **five agents** → **NOutputValidator** → **verification** → **human approval**")

    status_icons = {"completed": "✅", "running": "🔄", "failed": "❌", "pending": "⏳"}
    finding_by_id = {finding.id: finding for finding in state.verified_findings}
    with st.grid(5, min_column_width=200, gap="small", vertical_alignment="top"):
        for agent_run in runs:
            with st.container(border=True):
                st.markdown(f"**{agent_run.agent_name}**")
                st.caption(f"{status_icons.get(agent_run.status, '•')} {agent_run.status}")
                st.metric("Candidates", len(agent_run.candidate_finding_ids))
                st.metric("Accepted", len(agent_run.accepted_finding_ids))
                st.metric("Verified", len(agent_run.verified_finding_ids))
                st.caption(f"Input files: {len(agent_run.input_files)}")
                if agent_run.rejected_count:
                    st.caption(f"Rejected by validator: {agent_run.rejected_count}")
                if agent_run.duration_ms is not None:
                    st.caption(f"Runtime: {agent_run.duration_ms:.2f} ms")
                if agent_run.error:
                    st.error(agent_run.error)

    st.subheader("Agent-level outputs")
    for agent_run in runs:
        if agent_run.agent_name == "NOUTPUT VALIDATOR":
            output_ids = agent_run.accepted_finding_ids
            output_label = f"{agent_run.agent_name} — {len(agent_run.input_finding_ids)} inputs → {len(output_ids)} accepted"
        else:
            output_ids = agent_run.verified_finding_ids
            output_label = f"{agent_run.agent_name} — {len(output_ids)} verified outputs"
        with st.expander(output_label, expanded=False):
            if agent_run.agent_name == "NOUTPUT VALIDATOR":
                st.write(f"Received {len(agent_run.input_finding_ids)} candidate findings and rejected {agent_run.rejected_count}.")
            if not output_ids:
                st.caption("No findings were emitted or retained by this agent.")
            for finding_id in output_ids:
                finding = finding_by_id.get(finding_id)
                if finding:
                    st.markdown(f"- `{finding.id}` · **{finding.verdict}** · {finding.title} (`{finding.path}:{finding.start_line}`)")


st.set_page_config(page_title="Code Review Agent", page_icon="🔍", layout="wide")
st.title("🔍 Code Review Agent")
st.caption("Read-only, pinned-snapshot review with five independent agents and human approval.")

with st.sidebar:
    st.header("Review configuration")
    repo_url = st.text_input("Public GitHub repository", os.getenv("REVIEW_REPO_URL", "https://github.com/pallets/flask"))
    approve = st.checkbox("Approve report export", value=False, help="Approval is required before export is treated as accepted.")
    st.divider()
    st.subheader("Central integrations")
    st.write({"LangChain": LANGCHAIN_AVAILABLE, "LangGraph": LANGGRAPH_AVAILABLE, "Mem0": MEM0_AVAILABLE})
    st.caption("Mem0 is optional and only receives explicit review metadata when MEM0_API_KEY is configured.")
    run = st.button("Run read-only review", type="primary", width="stretch")

if run:
    try:
        validate_repository_url(repo_url)
    except ValueError as exc:
        st.error(str(exc))
        st.stop()
    with st.status("Running bounded review…", expanded=True) as status:
        st.write("Pinning repository commit")
        try:
            state = ReviewRuntime().run(repo_url, approve=approve)
        except Exception as exc:
            status.update(label="Review stopped safely", state="error")
            st.error(f"Read-only review failed: {exc}")
            st.stop()
        status.update(label=f"Review {state.status}", state="complete")
    st.session_state["review_state"] = state

state = st.session_state.get("review_state")
if state:
    left, mid, right = st.columns(3)
    left.metric("Pinned commit", state.commit_sha[:12])
    mid.metric("Files read", len(state.files_read))
    right.metric("Verified candidates", len(state.verified_findings))
    if state.status == "partial":
        st.warning("Partial scope: failures or truncation are visible below. This is not a complete review claim.")
    if state.status == "stopped" and not state.files_read:
        st.error("Review stopped: no supported source files were found in this repository. Check the scope and audit trail below.")
    if state.approval != "approved":
        st.info("Human approval is still pending. Findings are candidates, not final engineering judgments.")
    render_agent_pipeline(state)
    st.subheader("Findings")
    if not state.verified_findings and state.status != "stopped":
        st.success("No findings were produced for the bounded read set.")
    for finding in state.verified_findings:
        label = f"{finding.id} · {finding.severity.upper()} · {finding.verdict} · {finding.title}"
        with st.expander(label):
            st.write(f"**{finding.category}** · confidence: {finding.confidence}")
            st.code(f"{finding.path}:{finding.start_line}")
            st.markdown(f"**Evidence:** {finding.evidence}\n\n**Trigger:** {finding.trigger}\n\n**Impact:** {finding.impact}\n\n**Recommendation:** {finding.recommendation}\n\n**Suggested test:** {finding.suggested_test}")
            if finding.verification_notes:
                st.caption(f"Verification: {finding.verification_notes}")
    with st.expander("Scope and audit trail"):
        st.json({"repository": state.repository, "branch": state.branch, "commit_sha": state.commit_sha, "files_read": state.files_read, "files_skipped": state.files_skipped, "tool_failures": state.tool_failures, "events": state.events})
    if state.approval == "approved" and st.button("Export Markdown + JSON", type="secondary"):
        md, js = export_report(state)
        st.success(f"Exported {md} and {js}")

