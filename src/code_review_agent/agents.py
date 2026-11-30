from __future__ import annotations

import ast
import re
from abc import ABC, abstractmethod
from typing import Any

from .models import Finding, ReviewState


class IndependentAgent(ABC):
    name: str
    category: str

    @abstractmethod
    def review(self, state: ReviewState, files: dict[str, str]) -> list[Finding]:
        raise NotImplementedError

    def _finding(self, state: ReviewState, path: str, start: int, **values: Any) -> Finding:
        return Finding(repository=state.repository, commit_sha=state.commit_sha, path=path, start_line=start, end_line=start, category=self.category, **values)


class NBugFinder(IndependentAgent):
    name, category = "NBUG FINDER", "bug"

    def review(self, state: ReviewState, files: dict[str, str]) -> list[Finding]:
        findings: list[Finding] = []
        for path, source in files.items():
            try:
                tree = ast.parse(source)
            except SyntaxError:
                continue
            for node in ast.walk(tree):
                if isinstance(node, ast.ExceptHandler) and node.type is None:
                    findings.append(self._finding(state, path, node.lineno, severity="medium", confidence="medium", title="Bare exception handler hides failures", evidence="A bare `except:` catches every exception, including interrupts and programming errors.", trigger="Any exception raised in the protected block is silently handled if the body does not re-raise.", impact="Unexpected failures can be mistaken for successful processing and become difficult to diagnose.", recommendation="Catch the narrow exception types expected by the operation and record or re-raise unexpected failures.", suggested_test="Add a test proving the expected exception is handled and an unexpected exception remains visible."))
                if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr == "get" and isinstance(node.func.value, ast.Name) and node.func.value.id == "os":
                    findings.append(self._finding(state, path, node.lineno, severity="low", confidence="low", title="Environment access should define missing-value behavior", evidence="The code reads an environment variable without a visible default or validation.", trigger="The variable is absent or contains an invalid value.", impact="Downstream code may fail later with a less actionable error or use an unsafe implicit assumption.", recommendation="Validate required configuration at intake and provide a safe default only when appropriate.", suggested_test="Test missing, empty, and malformed environment values."))
        return findings


class NVulnerabilityFinder(IndependentAgent):
    name, category = "NVULNERABILITY FINDER", "vulnerability"

    def review(self, state: ReviewState, files: dict[str, str]) -> list[Finding]:
        findings: list[Finding] = []
        dangerous = {"eval", "exec"}
        for path, source in files.items():
            if not path.lower().endswith(".py"):
                for line_number, line in enumerate(source.splitlines(), start=1):
                    match = re.search(r"\b(eval|exec|Function)\s*\(", line)
                    if match:
                        name = match.group(1)
                        findings.append(self._finding(state, path, line_number, severity="high", confidence="low", title=f"Dynamic code execution via {name}()", evidence=f"The source calls `{name}()` on a value whose provenance is not proven safe in this bounded excerpt.", trigger="An attacker-controlled or otherwise untrusted string reaches the call.", impact="Arbitrary code execution may occur in the process context.", assumptions=["The value may be influenced by an external input path not included in this excerpt."], recommendation="Remove dynamic execution or replace it with a strict parser and allowlist; validate the full dataflow before accepting a false positive.", suggested_test="Supply attacker-controlled input in a security regression test and assert that no code is executed."))
                continue
            try:
                tree = ast.parse(source)
            except SyntaxError:
                continue
            for node in ast.walk(tree):
                if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id in dangerous:
                    findings.append(self._finding(state, path, node.lineno, severity="high", confidence="medium", title=f"Dynamic code execution via {node.func.id}()", evidence=f"The source calls `{node.func.id}()` on a value whose provenance is not proven safe in this bounded excerpt.", trigger="An attacker-controlled or otherwise untrusted string reaches the call.", impact="Arbitrary code execution may occur in the process context.", assumptions=["The value may be influenced by an external input path not included in this excerpt."], recommendation="Remove dynamic execution or replace it with a strict parser and allowlist; validate the full dataflow before accepting a false positive.", suggested_test="Add a negative test with attacker-controlled input and assert no code is executed."))
                if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr == "loads" and isinstance(node.func.value, ast.Name) and node.func.value.id == "pickle":
                    findings.append(self._finding(state, path, node.lineno, severity="critical", confidence="medium", title="Unsafe pickle deserialization", evidence="The source calls `pickle.loads`, which can execute reducers during deserialization.", trigger="An attacker can control the serialized bytes.", impact="Deserialization can execute arbitrary code with the application's privileges.", assumptions=["The bytes are not cryptographically authenticated before loading."], recommendation="Use a data-only serialization format and validate its schema; never unpickle untrusted bytes.", suggested_test="Supply a maliciously crafted payload in a security regression test and verify it is rejected."))
        return findings


class NMissedTestFinder(IndependentAgent):
    name, category = "NMISSED TEST FINDER", "missing_test"

    def review(self, state: ReviewState, files: dict[str, str]) -> list[Finding]:
        tests = {p for p in files if "test" in p.lower()}
        if tests:
            return []
        for path, source in files.items():
            if path.endswith((".py", ".js", ".jsx", ".ts", ".tsx")) and "test" not in path.lower():
                try:
                    tree = ast.parse(source)
                except SyntaxError:
                    match = re.search(r"(?:export\s+)?(?:async\s+)?function\s+([A-Za-z_$][\w$]*)|export\s+const\s+([A-Za-z_$][\w$]*)\s*=", source)
                    if match:
                        name = next(group for group in match.groups() if group)
                        line_number = source[:match.start()].count("\n") + 1
                        return [self._finding(state, path, line_number, severity="medium", confidence="low", title="Public behavior has no related test file in the reviewed batch", evidence=f"`{name}()` is a public callable and no path classified as a test was read in this batch.", trigger="A regression changes the callable's behavior without a focused test detecting it.", impact="Failures may reach users before they are caught by automation.", recommendation="Add focused happy-path, boundary, and failure-case tests for the public behavior.", suggested_test=f"Call `{name}()` with valid, empty, and invalid inputs and assert both result and error behavior.")]
                    continue
                functions = [n for n in ast.walk(tree) if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)) and not n.name.startswith("_")]
                if functions:
                    node = functions[0]
                    return [self._finding(state, path, node.lineno, severity="medium", confidence="medium", title="Public behavior has no related test file in the reviewed batch", evidence=f"`{node.name}()` is a public callable and no path classified as a test was read in this batch.", trigger="A regression changes the callable's behavior without a focused test detecting it.", impact="Failures may reach users before they are caught by automation.", recommendation="Add focused happy-path, boundary, and failure-case tests for the public behavior.", suggested_test=f"Call `{node.name}()` with valid, empty, and invalid inputs and assert both result and error behavior.")]
        return []


class NOutputValidator(IndependentAgent):
    name, category = "NOUTPUT VALIDATOR", "other"

    def review(self, state: ReviewState, files: dict[str, str]) -> list[Finding]:
        return []

    def validate(self, findings: list[Finding]) -> list[Finding]:
        return [f for f in findings if f.evidence.strip() and f.path and f.start_line >= 1]


class NOrchestrator(IndependentAgent):
    name, category = "NORCHESTRATOR", "other"

    def review(self, state: ReviewState, files: dict[str, str]) -> list[Finding]:
        state.event("norchestrator.review", files=len(files), agents=5)
        return []


AGENTS: tuple[IndependentAgent, ...] = (NBugFinder(), NVulnerabilityFinder(), NMissedTestFinder(), NOutputValidator(), NOrchestrator())

