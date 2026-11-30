from io import BytesIO
import json
from zipfile import ZipFile

from openpyxl import load_workbook

from code_review_agent.models import AgentRun, Finding, ReviewState
from code_review_agent.reporting import create_excel_report, export_report


def make_finding(**updates):
    values = dict(id="F-1", category="bug", title="=UNTRUSTED()", repository="org/repo",
                  commit_sha="abc123", path="src/a #?.py", start_line=2, end_line=4,
                  evidence="Evidence\x00 with\uffff invalid XML", trigger="Run", impact="Crash",
                  recommendation="Check input before calling", suggested_test="Test empty input",
                  agent_name="N-BUG FINDER", verdict="supported")
    values.update(updates)
    return Finding(**values)


def test_workbook_roundtrip_content_links_counts_and_styles():
    finding = make_finding(suggested_code="  =literal\n    return 1\n")
    # Supports the model field being added by the engine task as well as legacy models.
    object.__setattr__(finding, "original_code", "=source\x01\n  return value\n")
    state = ReviewState(repository="https://github.com/org/repo.git/", commit_sha="abc123",
                        files_read=[finding.path, "clean.py", finding.path],
                        all_candidate_findings=[finding], verified_findings=[finding],
                        agent_runs=[AgentRun(agent_name=finding.agent_name, candidate_finding_ids=[finding.id]),
                                    AgentRun(agent_name=finding.agent_name, candidate_finding_ids=[finding.id])])
    exported = create_excel_report(state)
    with ZipFile(BytesIO(exported)) as archive:
        assert not any(name.startswith('xl/tables/') for name in archive.namelist())
        assert b'<autoFilter' in archive.read('xl/worksheets/sheet1.xml')
    workbook = load_workbook(BytesIO(exported))
    assert workbook.sheetnames == ["File Summary", "Findings"]
    summary, detail = workbook.worksheets
    assert summary.max_row == 3
    assert [summary.cell(2, col).value for col in range(3, 7)] == [1, 0, 0, 1]
    assert [summary.cell(3, col).value for col in range(3, 7)] == [0, 0, 0, 0]
    url = "https://github.com/org/repo/blob/abc123/src/a%20%23%3F.py"
    assert summary["B2"].hyperlink.target == url
    assert detail["C2"].hyperlink.target == url + "#L2-L4"
    values = dict(zip([cell.value for cell in detail[1]], [cell.value for cell in detail[2]]))
    assert values["Original affected code"] == "=source\ufffd\n  return value\n"
    assert values["Suggested New Code / Comment"] == finding.suggested_code
    assert values["Affected lines"] == "2-4"
    assert values["Evidence"] == "Evidence\ufffd with\ufffd invalid XML"
    assert values["Verdict"] == "supported"
    assert values["Finding ID"] == finding.id
    for sheet in workbook:
        assert sheet.freeze_panes == "A2"
        assert len(sheet.tables) == 0
        assert sheet.auto_filter.ref == sheet.dimensions
        assert sheet.row_dimensions[2].height >= 32
        assert sheet["A1"].font.bold
        assert sheet["A2"].alignment.wrap_text
        assert all(cell.data_type != "f" for row in sheet for cell in row)
    assert detail["L2"].font.name == "Consolas"
    assert detail.column_dimensions["L"].width == 72


def test_actionable_comment_fallback_and_untrusted_strings():
    finding = make_finding(path="=file.py", suggested_code=" \n", recommendation="@review\x0b fix validation")
    state = ReviewState(repository="org/repo", commit_sha="pinned", files_read=[finding.path], verified_findings=[finding])
    workbook = load_workbook(BytesIO(create_excel_report(state)))
    assert workbook["File Summary"]["A2"].value == "=file.py"
    assert workbook["File Summary"]["A2"].data_type == "s"
    detail = workbook["Findings"]
    assert detail["H2"].value == "=UNTRUSTED()"
    assert detail["H2"].data_type == "s"
    assert detail["J2"].value == "@review\ufffd fix validation"
    assert "unavailable" in detail["L2"].value


def test_empty_workbook_and_export_tuple_compatibility(tmp_path):
    state = ReviewState(repository="org/repo", review_id="test", report={"status": "complete"})
    md_path, json_path = export_report(state, str(tmp_path))
    assert md_path.suffix == ".md"
    assert json.loads(json_path.read_text(encoding="utf-8")) == state.report
    assert "Code Review Report" in md_path.read_text(encoding="utf-8")
    workbook = load_workbook(md_path.with_suffix(".xlsx"))
    assert workbook.sheetnames == ["File Summary", "Findings"]
    assert all(sheet.max_row == 1 for sheet in workbook)


def test_source_contents_extracts_exact_range_and_preserves_literal_text():
    finding = make_finding(start_line=2, end_line=3)
    state = ReviewState(repository="org/repo", commit_sha="abc123", verified_findings=[finding])
    source = "outside\r\n=SUM(A1)\r\n\treturn '\x0bvalue'  \r\nlast"
    object.__setattr__(state, "source_contents", {finding.path: source})
    content = create_excel_report(state)
    assert isinstance(content, bytes)
    workbook = load_workbook(BytesIO(content))
    cell = workbook["Findings"]["L2"]
    assert cell.value == "=SUM(A1)\r\n\treturn '\ufffdvalue'  \r\n"
    assert cell.data_type == "s"
    # An explicit captured excerpt takes precedence over the source cache.
    object.__setattr__(finding, "original_code", "=explicit\n")
    workbook = load_workbook(BytesIO(create_excel_report(state)))
    assert workbook["Findings"]["L2"].value == "=explicit\n"


def test_source_contents_out_of_bounds_is_explicitly_unavailable():
    finding = make_finding(start_line=2, end_line=4)
    state = ReviewState(repository="org/repo", verified_findings=[finding])
    object.__setattr__(state, "source_contents", {finding.path: "one\ntwo\n"})
    workbook = load_workbook(BytesIO(create_excel_report(state)))
    assert "unavailable" in workbook["Findings"]["L2"].value
