from __future__ import annotations

import json
import math
import os
import re
from io import BytesIO
from pathlib import Path
from urllib.parse import quote, urlsplit
from zipfile import ZipFile

from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.worksheet.table import Table, TableStyleInfo
from openpyxl.xml import LXML

from .models import ReviewState


def _text(value: str) -> str:
    """Replace XML-invalid characters without losing their location in source."""
    return re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f\ud800-\udfff\ufffe\uffff]", "\ufffd", value)


def _append(sheet, values) -> None:
    # Assign strings explicitly: openpyxl otherwise interprets '=' as a formula.
    row = sheet.max_row + 1
    for column, value in enumerate(values, 1):
        cell = sheet.cell(row, column)
        if isinstance(value, str):
            cell.value = _text(value)
            cell.data_type = "s"
        else:
            cell.value = value


def _github_url(state: ReviewState, path: str, start: int | None = None, end: int | None = None) -> str:
    repository = state.repository.strip().rstrip("/")
    if "://" in repository:
        repository = urlsplit(repository).path.strip("/")
    if repository.endswith(".git"):
        repository = repository[:-4]
    url = f"https://github.com/{quote(repository, safe='/')}/blob/{quote(state.commit_sha, safe='')}/{quote(path, safe='/')}"
    if start is not None:
        url += f"#L{start}" + (f"-L{end}" if end and end != start else "")
    return url


def _original_code(state: ReviewState, finding) -> str:
    original = getattr(finding, "original_code", "")
    if original:
        return original
    source = getattr(state, "source_contents", {}).get(finding.path)
    if source is not None:
        # Only source line endings delimit lines; control characters remain part
        # of the original text until XML sanitization at the cell boundary.
        lines = re.findall(r"[^\r\n]*(?:\r\n|\r|\n|$)", source)
        if lines and lines[-1] == "":
            lines.pop()
        if 1 <= finding.start_line <= finding.end_line <= len(lines):
            return "".join(lines[finding.start_line - 1:finding.end_line])
    return "Original source unavailable for this finding."


def _style_sheet(sheet, table_name: str, widths: dict[str, int]) -> None:
    header_fill = PatternFill("solid", fgColor="1D4ED8")
    for cell in sheet[1]:
        cell.fill = header_fill
        cell.font = Font(color="FFFFFF", bold=True)
        cell.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
    sheet.freeze_panes = "A2"
    sheet.auto_filter.ref = sheet.dimensions
    sheet.row_dimensions[1].height = 30
    sheet.sheet_view.showGridLines = False
    sheet.sheet_properties.pageSetUpPr.fitToPage = True
    sheet.page_setup.orientation = "landscape"
    sheet.page_setup.paperSize = sheet.PAPERSIZE_A3
    sheet.page_setup.fitToWidth = 1
    sheet.page_setup.fitToHeight = 0
    sheet.print_title_rows = "1:1"
    for column, width in widths.items():
        sheet.column_dimensions[column].width = width
    for row in sheet.iter_rows(min_row=2):
        wrapped_lines = 1
        for cell in row:
            cell.alignment = Alignment(vertical="top", wrap_text=True)
            width = widths.get(cell.column_letter, 20)
            wrapped_lines = max(wrapped_lines, sum(max(1, math.ceil(len(line) / max(1, width - 2))) for line in str(cell.value or "").split("\n")))
        sheet.row_dimensions[row[0].row].height = min(409, max(32, wrapped_lines * 15 + 8))
    if sheet.max_row >= 2 and sheet.max_column >= 1:
        ref = f"A1:{sheet.cell(sheet.max_row, sheet.max_column).coordinate}"
        table = Table(displayName=table_name, ref=ref)
        table.tableStyleInfo = TableStyleInfo(
            name="TableStyleMedium2",
            showFirstColumn=False,
            showLastColumn=False,
            showRowStripes=True,
            showColumnStripes=False,
        )
        sheet.add_table(table)


def create_excel_report(state: ReviewState) -> bytes:
    """Return a formatted two-sheet workbook for the bounded review."""
    workbook = Workbook()
    summary = workbook.active
    summary.title = "File Summary"
    summary_headers = [
        "Input file",
        "GitHub path",
        "N-BUG FINDER",
        "N-VULNERABILITY FINDER",
        "N-MISSED TEST FINDER",
        "Total findings",
    ]
    summary.append(summary_headers)
    findings_by_id = {finding.id: finding for finding in (state.all_candidate_findings or state.candidate_findings)}
    for path in dict.fromkeys(state.files_read):
        counts = {}
        for agent_name in summary_headers[2:5]:
            finding_ids = {finding_id for run in state.agent_runs if run.agent_name == agent_name for finding_id in run.candidate_finding_ids}
            counts[agent_name] = sum(
                1
                for finding_id in finding_ids
                if findings_by_id.get(finding_id) and findings_by_id[finding_id].path == path
            )
        total = sum(counts.values())
        url = _github_url(state, path)
        _append(summary, [path, url, counts[summary_headers[2]], counts[summary_headers[3]], counts[summary_headers[4]], total])
        summary.cell(summary.max_row, 2).hyperlink = url
        summary.cell(summary.max_row, 2).style = "Hyperlink"

    detail = workbook.create_sheet("Findings")
    detail_headers = [
        "Agent",
        "File",
        "GitHub path",
        "Affected lines",
        "Severity",
        "Confidence",
        "Verdict",
        "Problem",
        "Evidence",
        "Suggested New Code / Comment",
        "Suggested Test",
        "Original affected code",
        "Trigger",
        "Impact",
        "Assumptions",
        "Verification notes",
        "Finding ID",
    ]
    detail.append(detail_headers)
    for finding in state.verified_findings:
        url = _github_url(state, finding.path, finding.start_line, finding.end_line)
        suggestion = finding.suggested_code if finding.suggested_code.strip() else finding.recommendation
        _append(detail,
            [
                finding.agent_name,
                finding.path,
                url,
                f"{finding.start_line}-{finding.end_line}",
                finding.severity,
                finding.confidence,
                finding.verdict,
                finding.title,
                finding.evidence,
                suggestion,
                finding.suggested_test,
                _original_code(state, finding),
                finding.trigger,
                finding.impact,
                "\n".join(finding.assumptions),
                finding.verification_notes,
                finding.id,
            ]
        )
        detail.cell(detail.max_row, 3).hyperlink = url
        detail.cell(detail.max_row, 3).style = "Hyperlink"

    _style_sheet(
        summary,
        "FileSummaryTable",
        {"A": 48, "B": 72, "C": 18, "D": 26, "E": 24, "F": 18},
    )
    _style_sheet(
        detail,
        "FindingsTable",
        {"A": 24, "B": 40, "C": 48, "D": 16, "E": 13, "F": 13, "G": 16, "H": 42, "I": 60, "J": 72, "K": 60, "L": 72, "M": 42, "N": 42, "O": 40, "P": 48, "Q": 20},
    )
    for row in detail.iter_rows(min_row=2):
        for column in (10, 12):
            row[column - 1].font = Font(name="Consolas", size=11)
        severity = row[4]
        severity.fill = PatternFill("solid", fgColor={"critical": "FECACA", "high": "FED7AA", "medium": "FEF08A", "low": "DBEAFE", "info": "E2E8F0"}.get(severity.value, "FFFFFF"))
    workbook.properties.title = "N-Code Review Agentic System findings"
    workbook.properties.subject = "Bounded read-only code review results"
    output = BytesIO()
    workbook.save(output)
    # Some XML backends emit literal carriage returns, which XML readers
    # normalize to newlines. Character references preserve exact source text.
    preserved = BytesIO()
    with ZipFile(output) as archive, ZipFile(preserved, "w") as target:
        for entry in archive.infolist():
            content = archive.read(entry.filename)
            if entry.filename.startswith("xl/worksheets/") and entry.filename.endswith(".xml"):
                # The stdlib XML writer uses a text stream with OS newline
                # translation; undo that translation before escaping source CRs.
                if not LXML and os.linesep == "\r\n":
                    content = content.replace(b"\r\n", b"\n")
                content = content.replace(b"\r", b"&#13;")
            target.writestr(entry, content)
    return preserved.getvalue()


def export_report(state: ReviewState, directory: str = "artifacts") -> tuple[Path, Path]:
    """Persist Excel, JSON, and Markdown artifacts for local workflows."""
    target = Path(directory)
    target.mkdir(parents=True, exist_ok=True)
    stem = target / f"review-{state.review_id}"
    json_path = stem.with_suffix(".json")
    md_path = stem.with_suffix(".md")
    xlsx_path = stem.with_suffix(".xlsx")
    json_path.write_text(json.dumps(state.report, indent=2), encoding="utf-8")
    lines = [
        f"# Code Review Report — {state.repository}",
        "",
        f"- Commit: {state.commit_sha}",
        f"- Status: {state.status}",
        f"- Files read: {len(state.files_read)} / {len(state.inventory)} inventory entries",
        "",
        "## Findings",
        "",
    ]
    for finding in state.verified_findings:
        lines.extend(
            [
                f"### {finding.id} — {finding.title}",
                f"- {finding.verdict} · {finding.severity} · {finding.confidence}",
                f"- Location: {finding.path}:{finding.start_line}",
                f"- Evidence: {finding.evidence}",
                f"- Recommendation: {finding.recommendation}",
                f"- Suggested test: {finding.suggested_test}",
                "",
            ]
        )
    md_path.write_text("\n".join(lines), encoding="utf-8")
    xlsx_path.write_bytes(create_excel_report(state))
    return md_path, json_path

