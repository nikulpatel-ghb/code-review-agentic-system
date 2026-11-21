from __future__ import annotations

import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent / "src"))
import streamlit as st

from code_review_agent.reporting import export_report
from code_review_agent.repository import validate_repository_url
from code_review_agent.runtime import LANGCHAIN_AVAILABLE, LANGGRAPH_AVAILABLE, MEM0_AVAILABLE, ReviewRuntime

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
    run = st.button("Run read-only review", type="primary", use_container_width=True)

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
    if state.approval != "approved":
        st.info("Human approval is still pending. Findings are candidates, not final engineering judgments.")
    st.subheader("Findings")
    if not state.verified_findings:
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

