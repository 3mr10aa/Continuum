"""Reproducible solver benchmark runner with analytic reference cases and external JSON adapters."""
from __future__ import annotations
from dataclasses import dataclass, asdict
from typing import Any, Callable
import json
import math
import os
import subprocess
import time

from .solver_framework import SolverResult, compare_benchmark


@dataclass(frozen=True)
class BenchmarkCase:
    case_id: str
    domain: str
    units: str
    reference_values: dict[str, float]
    tolerances: dict[str, float]
    assumptions: tuple[str, ...]
    reference_method: str

    def __post_init__(self):
        if not self.case_id or not self.domain or not self.units or not self.reference_method:
            raise ValueError("benchmark identity, domain, units and reference method are required")
        if not self.reference_values or set(self.reference_values) != set(self.tolerances):
            raise ValueError("every reference value must have exactly one tolerance")
        for key, value in self.reference_values.items():
            if not math.isfinite(float(value)):
                raise ValueError(f"non-finite reference value: {key}")
            tolerance = float(self.tolerances[key])
            if not math.isfinite(tolerance) or tolerance < 0:
                raise ValueError(f"invalid tolerance: {key}")


def euler_bernoulli_cantilever_case(*, youngs_modulus: float, second_moment: float,
                                    length: float, tip_load: float, tolerance: float = 1e-8) -> BenchmarkCase:
    """Closed-form cantilever tip deflection and fixed-end moment reference."""
    vals = (youngs_modulus, second_moment, length, tip_load)
    if not all(math.isfinite(float(v)) and float(v) > 0 for v in vals):
        raise ValueError("E, I, L and P must be finite and positive")
    if tolerance < 0 or not math.isfinite(tolerance):
        raise ValueError("tolerance must be finite and nonnegative")
    delta = tip_load * length ** 3 / (3.0 * youngs_modulus * second_moment)
    moment = tip_load * length
    return BenchmarkCase(
        case_id="beam.cantilever_tip_load.euler_bernoulli.v1", domain="structural", units="SI",
        reference_values={"tip_deflection_m": delta, "fixed_end_moment_Nm": moment},
        tolerances={"tip_deflection_m": tolerance, "fixed_end_moment_Nm": tolerance},
        assumptions=("linear elastic", "small displacement", "prismatic Euler-Bernoulli beam",
                     "ideal fixed support", "static point load at free end"),
        reference_method="closed-form Euler-Bernoulli cantilever solution")



def _solve_dense_system(matrix: list[list[float]], rhs: list[float]) -> list[float]:
    """Small dense Gaussian elimination with partial pivoting for benchmark FE fixtures."""
    n = len(rhs)
    if len(matrix) != n or any(len(row) != n for row in matrix):
        raise ValueError("matrix must be square and match rhs length")
    a = [list(map(float, row)) + [float(rhs[i])] for i, row in enumerate(matrix)]
    scale = max((abs(v) for row in matrix for v in row), default=0.0)
    if scale == 0:
        raise ValueError("singular zero stiffness matrix")
    for col in range(n):
        pivot = max(range(col, n), key=lambda row: abs(a[row][col]))
        if abs(a[pivot][col]) <= scale * 1e-14:
            raise ValueError("singular or ill-conditioned benchmark stiffness matrix")
        if pivot != col:
            a[col], a[pivot] = a[pivot], a[col]
        diagonal = a[col][col]
        for j in range(col, n + 1):
            a[col][j] /= diagonal
        for row in range(n):
            if row == col:
                continue
            factor = a[row][col]
            if factor == 0:
                continue
            for j in range(col, n + 1):
                a[row][j] -= factor * a[col][j]
    return [a[i][n] for i in range(n)]


def solve_cantilever_beam_fem(*, youngs_modulus: float, second_moment: float, length: float,
                              tip_load: float, elements: int = 4) -> SolverResult:
    """Euler-Bernoulli 1D beam FEM using cubic Hermite beam elements (SI units).

    This is a deterministic reference fixture for solver verification, not a
    general structural design solver. It models a prismatic, linear-elastic,
    small-displacement cantilever with a point load at the free-end node.
    """
    E, I, L, P = map(float, (youngs_modulus, second_moment, length, tip_load))
    if not all(math.isfinite(v) and v > 0 for v in (E, I, L, P)):
        raise ValueError("E, I, L and P must be finite and positive")
    if not isinstance(elements, int) or elements < 1 or elements > 128:
        raise ValueError("elements must be an integer from 1 to 128 for the dense benchmark solver")
    nodes = elements + 1
    dofs = 2 * nodes
    stiffness = [[0.0] * dofs for _ in range(dofs)]
    force = [0.0] * dofs
    le = L / elements
    factor = E * I / (le ** 3)
    ke = [[12.0, 6.0*le, -12.0, 6.0*le],
          [6.0*le, 4.0*le*le, -6.0*le, 2.0*le*le],
          [-12.0, -6.0*le, 12.0, -6.0*le],
          [6.0*le, 2.0*le*le, -6.0*le, 4.0*le*le]]
    ke = [[factor * value for value in row] for row in ke]
    for e in range(elements):
        indices = (2*e, 2*e+1, 2*e+2, 2*e+3)
        for i in range(4):
            for j in range(4):
                stiffness[indices[i]][indices[j]] += ke[i][j]
    force[-2] = P
    free = list(range(2, dofs))
    reduced_k = [[stiffness[i][j] for j in free] for i in free]
    reduced_f = [force[i] for i in free]
    displacement_free = _solve_dense_system(reduced_k, reduced_f)
    displacement = [0.0, 0.0] + displacement_free
    residual = [sum(stiffness[i][j] * displacement[j] for j in range(dofs)) - force[i]
                for i in range(dofs)]
    return SolverResult(
        values={"tip_deflection_m": float(displacement[-2]),
                "fixed_end_moment_Nm": abs(float(residual[1]))},
        units="SI",
        diagnostics={"elements": elements, "nodes": nodes, "degrees_of_freedom": dofs,
                     "tip_rotation_rad": float(displacement[-1]),
                     "vertical_reaction_N": float(residual[0]),
                     "free_dof_residual_max": max(abs(residual[i]) for i in free),
                     "method": "direct stiffness Euler-Bernoulli beam FEM"},
        solver=f"continuum-eb-beam-fem-{elements}-elements", converged=True)

def run_benchmark(case: BenchmarkCase, candidate: Callable[[BenchmarkCase], SolverResult]) -> dict[str, Any]:
    started = time.perf_counter()
    result = candidate(case)
    elapsed = time.perf_counter() - started
    if not isinstance(result, SolverResult):
        raise TypeError("candidate must return SolverResult")
    if result.units != case.units:
        return {"passed": False, "status": "unit_mismatch", "expected_units": case.units,
                "candidate_units": result.units, "solver": result.solver, "elapsed_seconds": elapsed}
    reference = SolverResult(dict(case.reference_values), case.units,
                             {"method": case.reference_method, "assumptions": list(case.assumptions)},
                             "analytical-reference", True)
    comparison = compare_benchmark(result, reference, case.tolerances)
    return {"passed": comparison["passed"], "status": "passed" if comparison["passed"] else "failed",
            "case": asdict(case), "candidate": {"solver": result.solver, "values": result.values,
            "diagnostics": result.diagnostics, "converged": result.converged},
            "comparison": comparison, "elapsed_seconds": elapsed,
            "certification": "not_certified", "reference_independence": "closed_form_analytical"}


class ExternalJSONSolver:
    """Run an independent solver bridge without shell=True.

    Protocol: send JSON to stdin and receive one JSON object on stdout with
    solver, units, values, diagnostics (optional), and converged (optional).
    A bridge may call CalculiX, OpenSees, Code_Aster, or another solver and
    parse its native result files, but that bridge must be supplied separately.
    """
    def __init__(self, argv: list[str] | tuple[str, ...], *, timeout_seconds: float = 120,
                 environment: dict[str, str] | None = None):
        if not argv or not all(isinstance(x, str) and x for x in argv):
            raise ValueError("argv must be a non-empty sequence of command strings")
        if not math.isfinite(float(timeout_seconds)) or timeout_seconds <= 0:
            raise ValueError("timeout_seconds must be finite and positive")
        self.argv = tuple(argv)
        self.timeout_seconds = float(timeout_seconds)
        self.environment = environment

    def __call__(self, case: BenchmarkCase) -> SolverResult:
        payload = json.dumps(asdict(case), sort_keys=True, separators=(",", ":"), allow_nan=False)
        env = os.environ.copy()
        if self.environment:
            env.update(self.environment)
        try:
            completed = subprocess.run(self.argv, input=payload, capture_output=True, text=True,
                                       timeout=self.timeout_seconds, env=env, check=False, shell=False)
        except subprocess.TimeoutExpired as exc:
            raise TimeoutError(f"external solver timed out after {self.timeout_seconds}s") from exc
        if completed.returncode != 0:
            raise RuntimeError(f"external solver failed ({completed.returncode}): {completed.stderr[-2000:]}")
        try:
            data = json.loads(completed.stdout)
        except json.JSONDecodeError as exc:
            raise ValueError("external solver stdout must contain one JSON result object") from exc
        required = {"solver", "units", "values"}
        if not isinstance(data, dict) or not required.issubset(data) or not isinstance(data["values"], dict):
            raise ValueError("external solver result must contain solver, units and values")
        if not isinstance(data["solver"], str) or not data["solver"].strip() or not isinstance(data["units"], str) or not data["units"].strip():
            raise ValueError("external solver name and units must be non-empty strings")
        if any(isinstance(v, bool) or not isinstance(v, (int, float)) for v in data["values"].values()):
            raise ValueError("external solver values must be numeric scalars")
        diagnostics = data.get("diagnostics", {})
        converged = data.get("converged", True)
        if not isinstance(diagnostics, dict) or not isinstance(converged, bool):
            raise ValueError("external solver diagnostics must be an object and converged must be boolean")
        values = {str(k): float(v) for k, v in data["values"].items()}
        if any(not math.isfinite(v) for v in values.values()):
            raise ValueError("external solver returned non-finite values")
        return SolverResult(values=values, units=str(data["units"]),
                            diagnostics=diagnostics, solver=data["solver"], converged=converged)
