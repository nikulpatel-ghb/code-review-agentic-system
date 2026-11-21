from __future__ import annotations

import json
from pathlib import Path

from .models import ReviewState


def export_report(state: ReviewState, directory: str = "artifacts") -> tuple[Path, Path]:
    target = Path(directory)
    target.mkdir(parents=True, exist_ok=True)
    stem = target / f"review-{state.review_id}"
    json_path = stem.with_suffix(".json")
    md_path = stem.with_suffix(".md")
    json_path.write_text(json.dumps(state.report, indent=2), encoding="utf-8")
    lines = [f"# Code Review Report — {state.repository}", "", f"- Commit: `{state.commit_sha}`", f"- Status: **{state.status}**", f"- Files read: {len(state.files_read)} / {len(state.inventory)} inventory entries", "", "## Scope", "", "This report covers only the pinned, bounded, read-only file set shown in the audit trail.", "", "## Findings", ""]
    for f in state.verified_findings:
        lines.extend([f"### {f.id} — {f.title}", f"- **{f.verdict}** · {f.severity} · {f.confidence}", f"- Location: `{f.path}:{f.start_line}`", f"- Evidence: {f.evidence}", f"- Trigger: {f.trigger}", f"- Impact: {f.impact}", f"- Recommendation: {f.recommendation}", f"- Suggested test: {f.suggested_test}", ""])
    md_path.write_text("\n".join(lines), encoding="utf-8")
    return md_path, json_path

