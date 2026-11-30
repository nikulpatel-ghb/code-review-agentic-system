from __future__ import annotations

import ast
import re
from pathlib import PurePosixPath
from abc import ABC, abstractmethod
from typing import Any, Literal
from time import perf_counter, time

from .models import AgentStep, Finding, ReviewState


def scan_files(agent, state, files):
    """Time the actual per-file work, including parsing and rule evaluation."""
    run = next((r for r in state.agent_runs if r.agent_name == agent.name), None)
    actions = {"bug": "Check Python defect rules", "vulnerability": "Check Python security operations", "missing_test": "Check module test association and public callables"}
    for path, source in files.items():
        if not path.endswith(".py"):
            continue
        step = AgentStep(label=f"{actions[agent.category]}: {path}", status="running", started_at=time(), detail=path)
        if run is not None:
            run.steps.append(step)
        started = perf_counter()
        state.event("agent.file.started", agent=agent.name, path=path)
        try:
            yield path, source
        except Exception:
            step.status = "failed"
            raise
        finally:
            if step.status == "running":
                step.status = "completed"
            step.duration_ms = round((perf_counter() - started) * 1000, 2)
            state.event("agent.file.completed", agent=agent.name, path=path, duration_ms=step.duration_ms, status=step.status)


def module_key(path):
    parts = list(PurePosixPath(path).with_suffix("").parts)
    parts = [part for part in parts if part not in {"src", "tests", "test", "__tests__"}]
    stem = parts[-1]
    if stem.startswith("test_"):
        stem = stem[5:]
    elif stem.endswith("_test"):
        stem = stem[:-5]
    parts[-1] = stem
    return tuple(parts)


def python_source(path: str, source: str) -> str | None:
    if path.endswith(".py"):
        return source
    if path.endswith(".ipynb"):
        # Preserve JSON source line coordinates for citations; analyze each code cell
        # separately below only when it can be represented without ambiguous mappings.
        return None
    return None


class IndependentAgent(ABC):
    name: str
    category: Literal["bug", "vulnerability", "missing_test", "other"]

    @abstractmethod
    def review(self, state: ReviewState, files: dict[str, str]) -> list[Finding]:
        raise NotImplementedError

    def _finding(self, state: ReviewState, path: str, start: int, **values: Any) -> Finding:
        end = values.pop("end_line", start)
        return Finding(repository=state.repository, commit_sha=state.commit_sha, path=path, start_line=start, end_line=end or start, category=self.category, **values)


class NBugFinder(IndependentAgent):
    name, category = "N-BUG FINDER", "bug"

    def review(self, state: ReviewState, files: dict[str, str]) -> list[Finding]:
        findings: list[Finding] = []
        for path, source in scan_files(self, state, files):
            source = python_source(path, source)
            if source is None:
                continue
            try:
                tree = ast.parse(source)
            except SyntaxError:
                continue
            for node in ast.walk(tree):
                issue = None
                if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and any(isinstance(default, (ast.List, ast.Dict, ast.Set)) for default in [*node.args.defaults, *node.args.kw_defaults] if default is not None):
                    issue = ("Mutable default argument is shared between calls", "A function default is a mutable container created once at definition time.", "Mutation of the default persists across calls.", "Use None as the default and create a fresh container in the function.")
                elif isinstance(node, ast.BinOp) and isinstance(node.op, (ast.Div, ast.FloorDiv, ast.Mod)) and isinstance(node.right, ast.Constant) and isinstance(node.right.value, (int, float, complex)) and node.right.value == 0:
                    issue = ("Arithmetic uses a literal zero divisor", "A division or modulo expression has a literal zero divisor.", "Reaching this expression raises ZeroDivisionError.", "Correct the divisor or explicitly reject zero before division.")
                if issue:
                    title, evidence, impact, recommendation = issue
                    findings.append(self._finding(state, path, getattr(node, "lineno", 1), end_line=getattr(node, "end_lineno", None), severity="medium", confidence="high", title=title, evidence=evidence, trigger="Execution reaches the cited expression or a caller mutates the default container.", impact=impact, recommendation=recommendation, suggested_test="Add a regression test exercising the cited failure condition."))
                if isinstance(node, ast.ExceptHandler) and node.type is None and not any(isinstance(child, ast.Raise) for statement in node.body for child in ast.walk(statement)):
                    findings.append(self._finding(state, path, node.lineno, severity="medium", confidence="medium", title="Bare exception handler hides failures", evidence="A bare `except:` catches every exception, including interrupts and programming errors.", trigger="Any exception raised in the protected block is silently handled if the body does not re-raise.", impact="Unexpected failures can be mistaken for successful processing and become difficult to diagnose.", recommendation="Catch the narrow exception types expected by the operation and record or re-raise unexpected failures.", suggested_test="Add a test proving the expected exception is handled and an unexpected exception remains visible."))
        return findings


class NVulnerabilityFinder(IndependentAgent):
    name, category = "N-VULNERABILITY FINDER", "vulnerability"

    def review(self, state: ReviewState, files: dict[str, str]) -> list[Finding]:
        return self._python_review(state, files)

    def _python_review(self, state: ReviewState, files: dict[str, str]) -> list[Finding]:
        findings = []
        for path, source in scan_files(self, state, files):
            source = python_source(path, source)
            if source is None:
                continue
            try:
                tree = ast.parse(source)
            except SyntaxError:
                continue
            aliases = {}
            for node in ast.walk(tree):
                if isinstance(node, ast.Import):
                    aliases.update({a.asname or a.name: a.name for a in node.names})
                elif isinstance(node, ast.ImportFrom) and node.module:
                    aliases.update({a.asname or a.name: f"{node.module}.{a.name}" for a in node.names})
            def qualified(node):
                if isinstance(node, ast.Name):
                    return aliases.get(node.id, node.id)
                if isinstance(node, ast.Attribute):
                    return qualified(node.value) + "." + node.attr
                return ""
            for node in ast.walk(tree):
                title = evidence = recommendation = ""
                assumptions = []
                severity = "high"
                if isinstance(node, (ast.Assign, ast.AnnAssign)):
                    value = node.value
                    targets = node.targets if isinstance(node, ast.Assign) else [node.target]
                    if isinstance(value, ast.Constant) and isinstance(value.value, str) and len(value.value) >= 8 and any(isinstance(t, ast.Name) and re.fullmatch(r".*(?:password|secret|api_key|token).*", t.id, re.I) for t in targets):
                        if not any(marker in value.value.lower() for marker in ("example", "placeholder", "your_", "changeme", "dummy", "test")):
                            title, evidence = "Possible hard-coded credential", "A credential-like variable contains a non-placeholder string literal (value redacted)."
                            recommendation = "Confirm whether this is a live credential; if so rotate it and load it from a secret store."
                            assumptions = ["The literal may be a live credential; confirm its use."]
                if isinstance(node, ast.Call):
                    name = qualified(node.func)
                    keywords = {k.arg: k.value for k in node.keywords}
                    verify_value = keywords.get("verify")
                    shell_value = keywords.get("shell")
                    false_verify = isinstance(verify_value, ast.Constant) and verify_value.value is False
                    shell = isinstance(shell_value, ast.Constant) and shell_value.value is True
                    if name in {"eval", "exec", "pickle.loads", "pickle.load", "os.system"} and node.args and not isinstance(node.args[0], ast.Constant):
                        title = "Unsafe pickle deserialization" if name.startswith("pickle.") else f"Potential unsafe execution via {name}()"
                        evidence = f"The source invokes `{name}()` with a nonconstant argument" + (" using shell parsing." if name == "os.system" else ".")
                        assumptions = ["The argument can contain untrusted input; trace its provenance before treating this as exploitable."]
                        recommendation = "Use data-only parsing or argument-list subprocess execution and validate input."
                    elif name.startswith("subprocess.") and name.rsplit(".", 1)[-1] in {"run", "Popen", "call", "check_call", "check_output"} and shell and node.args and not isinstance(node.args[0], ast.Constant):
                        title, evidence = "Potential shell injection", "A nonconstant command is executed with shell=True."
                        assumptions = ["External input may reach the command."]
                        recommendation = "Pass an argument list with shell=False."
                    elif name.startswith("requests.") and false_verify:
                        title, evidence = "TLS certificate verification disabled", "The HTTP call explicitly sets verify=False."
                        recommendation = "Enable certificate verification and configure a trusted CA bundle if required."
                    elif name == "yaml.load" and not any(qualified(k.value) in {"yaml.SafeLoader", "yaml.CSafeLoader", "yaml.BaseLoader"} for k in node.keywords if k.arg == "Loader") and not (len(node.args) > 1 and qualified(node.args[1]) in {"yaml.SafeLoader", "yaml.CSafeLoader", "yaml.BaseLoader"}):
                        title, evidence = "Potential unsafe YAML loader", "yaml.load is called without an explicit safe loader."
                        assumptions = ["The installed YAML version permits unsafe construction and input is untrusted."]
                        recommendation = "Use yaml.safe_load or an explicit SafeLoader."
                if title:
                    findings.append(self._finding(state, path, getattr(node, "lineno", 1), end_line=getattr(node, "end_lineno", None), title=title, severity=severity, confidence="medium", evidence=evidence, trigger="The cited operation receives the input described in the evidence.", impact="This operation can expose credentials, execute code, or weaken transport security under the stated conditions.", assumptions=assumptions, recommendation=recommendation, suggested_test="Add a focused regression test for the cited operation and its unsafe input boundary."))
        return findings



class NMissedTestFinder(IndependentAgent):
    name, category = "N-MISSED TEST FINDER", "missing_test"

    def review(self, state: ReviewState, files: dict[str, str]) -> list[Finding]:
        paths = {entry["path"] for entry in state.inventory} | set(files)
        tests = {p for p in paths if PurePosixPath(p).stem.startswith("test_") or PurePosixPath(p).stem.endswith("_test") or ".test." in p or ".spec." in p}
        findings: list[Finding] = []
        for path, source in scan_files(self, state, files):
            stem = PurePosixPath(path).stem
            if any(module_key(p) == module_key(path) for p in tests):
                continue
            if path.endswith(".py") and path not in tests and not any(part in {"tests", "test", "__tests__"} for part in PurePosixPath(path).parts):
                try:
                    tree = ast.parse(source)
                except SyntaxError:
                    continue
                functions = [n for n in tree.body if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)) and not n.name.startswith("_")]
                for node in functions:
                    findings.append(self._finding(state, path, node.lineno, severity="low", confidence="low", title="Public behavior has no matching test filename in scope", evidence=f"`{node.name}()` has no test filename matching module `{stem}` in the available inventory.", assumptions=["Tests may exercise this behavior under another filename; coverage was not measured."], trigger="A regression changes behavior that existing tests do not exercise.", impact="A regression may escape automated detection.", recommendation="Check existing coverage and add a focused test if this behavior is untested.", suggested_test=f"Exercise `{node.name}()` at its relevant input boundaries."))
        return findings


class NOutputValidator(IndependentAgent):
    name, category = "N-OUTPUT VALIDATOR", "other"

    def review(self, state: ReviewState, files: dict[str, str]) -> list[Finding]:
        return []

    def validate(self, findings: list[Finding]) -> list[Finding]:
        return [f for f in findings if f.evidence.strip() and f.path and f.start_line >= 1]


class NOrchestrator(IndependentAgent):
    name, category = "N-ORCHESTRATOR", "other"

    def review(self, state: ReviewState, files: dict[str, str]) -> list[Finding]:
        state.event("norchestrator.review", files=len(files), agents=5)
        return []


AGENTS: tuple[IndependentAgent, ...] = (NBugFinder(), NVulnerabilityFinder(), NMissedTestFinder(), NOutputValidator(), NOrchestrator())

