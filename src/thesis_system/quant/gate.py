"""Mandatory, fail-closed gate for agent-written quantitative tools (plan section 7.6)."""

import ast
import hashlib
import json
import math
import tomllib
from pathlib import Path
from tempfile import TemporaryDirectory

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from thesis_system.quant.runtime import RUNNER_PATH
from thesis_system.quant.sandbox import SandboxError, SandboxLimits, run_in_sandbox

CHECKS = (
    "reference_cases",
    "property_tests",
    "external_cross_check",
    "canonical_agreement",
    "mutation_and_coverage",
    "determinism",
    "static_checks",
)
_SUITE_CHECKS = tuple(check for check in CHECKS if check not in {"determinism", "static_checks"})
_ALLOWED_IMPORT_ROOTS = frozenset(
    {
        "collections",
        "dataclasses",
        "decimal",
        "fractions",
        "functools",
        "itertools",
        "math",
        "statistics",
        "typing",
    }
)
_BANNED_NAMES = frozenset(
    {"__import__", "compile", "eval", "exec", "globals", "input", "locals", "open"}
)


class GateResult(BaseModel):
    verified_verticals: bool = False
    tool_path: str
    passed: dict[str, bool]
    log: str = Field(max_length=16_384)
    evidence_hash: str | None = None
    candidate_hash: str | None = None

    @property
    def ok(self) -> bool:
        return set(self.passed) == set(CHECKS) and all(self.passed.values())


class NumericTolerance(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, allow_inf_nan=False)

    absolute: float = Field(default=0, ge=0)
    relative: float = Field(default=0, ge=0, lt=1)


class ReferenceCase(BaseModel):
    payload: dict[str, object]
    expected: dict[str, object] = Field(min_length=1)
    tolerances: dict[str, NumericTolerance] = Field(default_factory=dict)

    def matches(self, actual: dict[str, object]) -> bool:
        if actual.keys() != self.expected.keys() or self.tolerances.keys() - actual.keys():
            return False
        for key, expected in self.expected.items():
            observed = actual[key]
            tolerance = self.tolerances.get(key)
            if tolerance is None:
                if json.dumps(observed, sort_keys=True, allow_nan=False) != json.dumps(
                    expected, sort_keys=True, allow_nan=False
                ):
                    return False
            elif (
                not isinstance(expected, (float, int))
                or isinstance(expected, bool)
                or not isinstance(observed, (float, int))
                or isinstance(observed, bool)
                or not math.isfinite(observed)
                or not math.isfinite(expected)
                or not math.isclose(
                    observed, expected, abs_tol=tolerance.absolute, rel_tol=tolerance.relative
                )
            ):
                return False
        return True


class ReferenceCases(BaseModel):
    cases: list[ReferenceCase] = Field(min_length=1, max_length=64)


class _SuiteEvidence(BaseModel):
    """Strict JSON contract emitted by an agent-authored suite inside the sandbox."""

    model_config = ConfigDict(extra="forbid")

    checks: dict[str, bool]
    summary: str = Field(max_length=8_000)

    def validated_checks(self) -> dict[str, bool]:
        if set(self.checks) != set(_SUITE_CHECKS):
            raise ValueError("Gate suite must report exactly: " + ", ".join(sorted(_SUITE_CHECKS)))
        return self.checks


def _failed(tool_path: Path, message: str, *, static: bool = False) -> GateResult:
    return GateResult(
        tool_path=str(tool_path),
        passed={check: static if check == "static_checks" else False for check in CHECKS},
        log=message[:16_384],
    )


def _static_check(tool_path: Path, dependencies: frozenset[str] = frozenset()) -> str | None:
    """Reject filesystem, process, network, and dynamic-code capabilities before execution."""
    if tool_path.suffix != ".py" or not tool_path.is_file():
        return "Tool must be an existing Python file"
    try:
        source = tool_path.read_text()
        tree = ast.parse(source, filename=str(tool_path))
    except (OSError, SyntaxError) as error:
        return f"Tool source cannot be parsed: {error}"
    docstring = ast.get_docstring(tree)
    if not docstring:
        return "Tool needs a TOML metadata docstring"
    try:
        metadata = tomllib.loads(docstring)["tool"]
    except (KeyError, tomllib.TOMLDecodeError) as error:
        return f"Tool metadata is invalid: {error}"
    required = {"id", "version", "tier", "quantity", "inputs", "outputs", "status", "canonical"}
    if missing := required - set(metadata):
        return f"Tool metadata missing required fields: {sorted(missing)}"
    for node in ast.walk(tree):
        if isinstance(node, (ast.Import, ast.ImportFrom)):
            if isinstance(node, ast.ImportFrom) and (node.level or not node.module):
                return "Relative imports are disallowed"
            names = (
                [node.module or ""]
                if isinstance(node, ast.ImportFrom)
                else [alias.name for alias in node.names]
            )
            roots = [name.split(".", maxsplit=1)[0] for name in names]
            if any(root not in _ALLOWED_IMPORT_ROOTS | dependencies for root in roots):
                return f"Disallowed import in tool: {', '.join(names)}"
        if isinstance(node, ast.Name) and node.id in _BANNED_NAMES:
            return f"Disallowed dynamic or I/O capability in tool: {node.id}"
    return None


def run_gate(
    tool_path: Path,
    suite_path: Path,
    reference_cases_path: Path,
    *,
    image: str,
    limits: SandboxLimits,
    canonical_tool_path: Path | None = None,
    dependencies: dict[str, bytes] | None = None,
    holdout_path: Path | None = None,
) -> GateResult:
    """Run a candidate-owned test suite twice inside Docker, under host-owned policy.

    The suite gets the candidate, JSON reference cases, and optionally a canonical predecessor as
    read-only positional inputs. It emits ``checks`` and a concise ``summary`` as JSON. Missing or
    malformed evidence, sandbox errors, and differing repeat results all fail the gate.
    """
    tool_path = tool_path.resolve()
    candidate_hash = (
        hashlib.sha256(tool_path.read_bytes()).hexdigest() if tool_path.is_file() else None
    )
    allowed = frozenset(f"quantdep_{name}" for name in dependencies or {})
    if static_error := _static_check(tool_path, allowed):
        return _failed(tool_path, static_error)
    if not suite_path.is_file() or suite_path.suffix != ".py":
        return _failed(tool_path, "Gate suite must be an existing Python file", static=True)
    if not reference_cases_path.is_file():
        return _failed(tool_path, "Reference-case fixture is required", static=True)
    try:
        references = ReferenceCases.model_validate_json(reference_cases_path.read_bytes())
        holdouts = (
            ReferenceCases.model_validate_json(holdout_path.read_bytes()) if holdout_path else None
        )
    except (OSError, ValueError) as error:
        return _failed(tool_path, f"Reference-case fixture is not valid JSON: {error}", static=True)

    inputs = [tool_path, reference_cases_path]
    if canonical_tool_path is not None:
        canonical_tool_path = canonical_tool_path.resolve()
        if canonical_error := _static_check(canonical_tool_path, allowed):
            return _failed(
                tool_path, f"Canonical comparison tool is invalid: {canonical_error}", static=True
            )
        inputs.append(canonical_tool_path)
    try:
        first = run_in_sandbox(suite_path, inputs, limits, image=image, dependencies=dependencies)
        second = run_in_sandbox(suite_path, inputs, limits, image=image, dependencies=dependencies)
        first_evidence = _SuiteEvidence.model_validate(first)
        second_evidence = _SuiteEvidence.model_validate(second)
        suite_checks = first_evidence.validated_checks()
        second_evidence.validated_checks()
    except (SandboxError, ValidationError, ValueError) as error:
        return _failed(tool_path, f"Gate suite failed: {error}", static=True)

    deterministic = first == second
    if deterministic and all(suite_checks.values()):
        # The authored suite cannot certify its own financial outputs. Only the input is mounted
        # when the host compares actual output to the independent expected result.
        try:
            with TemporaryDirectory() as directory:
                payload = Path(directory) / "payload.json"
                for case in references.cases + (holdouts.cases if holdouts else []):
                    payload.write_text(json.dumps(case.payload, allow_nan=False))
                    previous = None
                    modules = [tool_path, tool_path]
                    if canonical_tool_path is not None:
                        modules.append(canonical_tool_path)
                    for index, module in enumerate(modules):
                        actual = run_in_sandbox(
                            RUNNER_PATH,
                            [module, payload],
                            limits,
                            image=image,
                            dependencies=dependencies,
                        )
                        serialized = json.dumps(actual, sort_keys=True, allow_nan=False)
                        if index == 1 and previous != serialized:
                            return _failed(
                                tool_path, "Candidate output changed on repeat", static=True
                            )
                        previous = serialized
                        if not case.matches(actual):
                            return _failed(
                                tool_path, "Independent reference output mismatch", static=True
                            )
        except (OSError, ValueError, OverflowError, SandboxError) as error:
            return _failed(tool_path, f"Independent reference run failed: {error}", static=True)
    passed = {**suite_checks, "determinism": deterministic, "static_checks": True}
    evidence = json.dumps(
        {
            "candidate": candidate_hash,
            "dependencies": {
                k: hashlib.sha256(v).hexdigest() for k, v in (dependencies or {}).items()
            },
            "suite": hashlib.sha256(suite_path.read_bytes()).hexdigest(),
            "independent_cases": references.model_dump(),
            "holdouts": holdouts.model_dump() if holdouts else None,
            "image": image,
            "report": first,
            "checks": passed,
        },
        sort_keys=True,
        separators=(",", ":"),
    )
    log = first_evidence.summary
    if not deterministic:
        log = f"{log}\nGate suite returned different results on repeat execution."
    vertical_rights = {
        proposal.get("right")
        for case in (holdouts.cases if holdouts else [])
        if isinstance((proposal := case.expected.get("vertical_comparison")), dict)
        and isinstance(proposal.get("right"), str)
    }
    return GateResult(
        tool_path=str(tool_path),
        passed=passed,
        verified_verticals=all(passed.values()) and vertical_rights == {"call", "put"},
        log=log[:16_384],
        evidence_hash=hashlib.sha256(evidence.encode()).hexdigest(),
        candidate_hash=candidate_hash,
    )
