"""Weighted 2D least-squares adjustment for distance/control networks.

This is a small-network engineering kernel, not a replacement for a geodetic
adjustment package supporting directions, GNSS covariance blocks, datum defects,
projection/grid corrections, or rigorous stochastic models.
"""
from __future__ import annotations

from dataclasses import dataclass
from math import hypot, isfinite, sqrt
from typing import Mapping


@dataclass(frozen=True)
class DistanceObservation:
    id: str
    from_point: str
    to_point: str
    distance: float
    sigma: float

    def __post_init__(self):
        if not self.id or not self.from_point or not self.to_point or self.from_point == self.to_point:
            raise ValueError("distance observation requires unique identity and two distinct points")
        if not isfinite(self.distance) or self.distance <= 0:
            raise ValueError("observed distance must be finite and positive")
        if not isfinite(self.sigma) or self.sigma <= 0:
            raise ValueError("distance sigma must be finite and positive")


@dataclass(frozen=True)
class CoordinateObservation:
    id: str
    point_id: str
    x: float
    y: float
    sigma_x: float
    sigma_y: float

    def __post_init__(self):
        if not self.id or not self.point_id:
            raise ValueError("coordinate observation requires identity and point ID")
        if not all(isfinite(v) for v in (self.x, self.y, self.sigma_x, self.sigma_y)):
            raise ValueError("coordinate observations and sigmas must be finite")
        if self.sigma_x <= 0 or self.sigma_y <= 0:
            raise ValueError("coordinate sigmas must be positive")


@dataclass(frozen=True)
class AdjustmentResult:
    coordinates: Mapping[str, tuple[float, float]]
    distance_residuals: Mapping[str, float]
    coordinate_residuals: Mapping[str, tuple[float, float]]
    covariance: Mapping[str, tuple[tuple[float, float], tuple[float, float]]]
    variance_factor: float
    weighted_sum_squares: float
    redundancy: int
    iterations: int
    converged: bool
    max_standardized_residual: float


def _solve(a, b, pivot_tolerance=1e-13):
    """Solve a dense square system with scaled partial pivoting."""
    n = len(b)
    if n == 0 or len(a) != n or any(len(row) != n for row in a):
        raise ValueError("normal equation matrix must be non-empty and square")
    m = [list(map(float, row)) + [float(rhs)] for row, rhs in zip(a, b)]
    scales = [max(abs(v) for v in row[:-1]) for row in m]
    if any(s == 0 for s in scales):
        raise ValueError("survey network is rank deficient (zero normal-equation row)")
    for col in range(n):
        pivot = max(range(col, n), key=lambda r: abs(m[r][col]) / scales[r])
        if abs(m[pivot][col]) <= pivot_tolerance * scales[pivot]:
            raise ValueError("survey network is rank deficient or datum is not constrained")
        if pivot != col:
            m[col], m[pivot] = m[pivot], m[col]
            scales[col], scales[pivot] = scales[pivot], scales[col]
        pv = m[col][col]
        for j in range(col, n + 1):
            m[col][j] /= pv
        for r in range(n):
            if r == col:
                continue
            factor = m[r][col]
            if factor:
                for j in range(col, n + 1):
                    m[r][j] -= factor * m[col][j]
    return [m[i][n] for i in range(n)]


def _inverse(a):
    n = len(a)
    cols = [_solve(a, [1.0 if i == j else 0.0 for i in range(n)]) for j in range(n)]
    return [[cols[j][i] for j in range(n)] for i in range(n)]


def adjust_distance_network(
    initial_coordinates: Mapping[str, tuple[float, float]],
    fixed_coordinates: Mapping[str, tuple[float, float]],
    distance_observations,
    coordinate_observations=(),
    *,
    max_iterations: int = 30,
    coordinate_tolerance: float = 1e-9,
) -> AdjustmentResult:
    """Adjust a 2D network using weighted distances and optional XY observations.

    Fixed coordinates define the datum. Every unknown point must have an initial
    approximate coordinate. Distances are linearized iteratively; stochastic
    weights are 1/sigma². The function fails closed for singular or zero-redundancy
    networks rather than silently constraining them.
    """
    if max_iterations < 1 or coordinate_tolerance <= 0:
        raise ValueError("iteration limit and convergence tolerance must be positive")
    initial = dict(initial_coordinates)
    fixed = dict(fixed_coordinates)
    if not fixed:
        raise ValueError("at least one fixed control coordinate is required to define the datum")
    if set(initial) & set(fixed):
        raise ValueError("a point cannot be both adjusted and fixed")
    for name, xy in list(initial.items()) + list(fixed.items()):
        if not name or len(xy) != 2 or not all(isfinite(float(v)) for v in xy):
            raise ValueError("all initial and fixed coordinates must contain finite XY values")
    distances = list(distance_observations)
    coords = list(coordinate_observations)
    observation_ids = [o.id for o in distances + coords]
    if len(set(observation_ids)) != len(observation_ids):
        raise ValueError("observation IDs must be unique")
    if not distances and not coords:
        raise ValueError("at least one observation is required")
    all_points = set(initial) | set(fixed)
    for obs in distances:
        if obs.from_point not in all_points or obs.to_point not in all_points:
            raise ValueError(f"{obs.id}: observation references a point with no coordinates")
    for obs in coords:
        if obs.point_id not in initial:
            raise ValueError(f"{obs.id}: coordinate observations must refer to an adjustable point")
    unknown_ids = sorted(initial)
    if not unknown_ids:
        raise ValueError("no adjustable points were supplied")
    index = {pid: (2 * i, 2 * i + 1) for i, pid in enumerate(unknown_ids)}
    x = {k: (float(v[0]), float(v[1])) for k, v in initial.items()}
    x.update({k: (float(v[0]), float(v[1])) for k, v in fixed.items()})
    equation_count = len(distances) + 2 * len(coords)
    unknown_count = 2 * len(unknown_ids)
    redundancy = equation_count - unknown_count
    if redundancy <= 0:
        raise ValueError("network has no positive redundancy; add independent observations")

    def build_rows(current):
        rows = []
        weighted_sq = 0.0
        residuals_d = {}
        residuals_c = {}
        max_std = 0.0
        for obs in distances:
            ax, ay = current[obs.from_point]
            bx, by = current[obs.to_point]
            dx, dy = ax - bx, ay - by
            predicted = hypot(dx, dy)
            if predicted <= 1e-12:
                raise ValueError(f"{obs.id}: approximate point coordinates coincide")
            residual = predicted - obs.distance
            row = [0.0] * unknown_count
            derivative = (dx / predicted, dy / predicted)
            if obs.from_point in index:
                ix, iy = index[obs.from_point]
                row[ix], row[iy] = derivative
            if obs.to_point in index:
                ix, iy = index[obs.to_point]
                row[ix], row[iy] = -derivative[0], -derivative[1]
            weight = 1.0 / (obs.sigma * obs.sigma)
            rows.append((row, residual, weight))
            residuals_d[obs.id] = residual
            weighted_sq += residual * residual * weight
            max_std = max(max_std, abs(residual) / obs.sigma)
        for obs in coords:
            px, py = current[obs.point_id]
            for axis, residual, sigma in ((0, px - obs.x, obs.sigma_x), (1, py - obs.y, obs.sigma_y)):
                row = [0.0] * unknown_count
                row[index[obs.point_id][axis]] = 1.0
                weight = 1.0 / (sigma * sigma)
                rows.append((row, residual, weight))
                weighted_sq += residual * residual * weight
                max_std = max(max_std, abs(residual) / sigma)
            residuals_c[obs.id] = (px - obs.x, py - obs.y)
        return rows, weighted_sq, residuals_d, residuals_c, max_std

    converged = False
    iterations = 0
    for iteration in range(1, max_iterations + 1):
        rows, _, _, _, _ = build_rows(x)
        normal = [[0.0] * unknown_count for _ in range(unknown_count)]
        rhs = [0.0] * unknown_count
        for arow, residual, weight in rows:
            for i, ai in enumerate(arow):
                if ai == 0.0:
                    continue
                rhs[i] -= weight * ai * residual
                for j, aj in enumerate(arow):
                    if aj:
                        normal[i][j] += weight * ai * aj
        delta = _solve(normal, rhs)
        max_delta = 0.0
        for pid in unknown_ids:
            ix, iy = index[pid]
            dx, dy = delta[ix], delta[iy]
            x[pid] = (x[pid][0] + dx, x[pid][1] + dy)
            max_delta = max(max_delta, abs(dx), abs(dy))
        iterations = iteration
        if max_delta <= coordinate_tolerance:
            converged = True
            break
    rows, weighted_sq, distance_residuals, coordinate_residuals, max_std = build_rows(x)
    if not converged:
        raise RuntimeError(f"least-squares adjustment did not converge in {max_iterations} iterations")
    normal = [[0.0] * unknown_count for _ in range(unknown_count)]
    for arow, _, weight in rows:
        for i, ai in enumerate(arow):
            if ai:
                for j, aj in enumerate(arow):
                    if aj:
                        normal[i][j] += weight * ai * aj
    variance_factor = weighted_sq / redundancy
    inv = _inverse(normal)
    covariance = {}
    for pid in unknown_ids:
        ix, iy = index[pid]
        covariance[pid] = (
            (inv[ix][ix] * variance_factor, inv[ix][iy] * variance_factor),
            (inv[iy][ix] * variance_factor, inv[iy][iy] * variance_factor),
        )
    return AdjustmentResult(
        coordinates={k: tuple(v) for k, v in sorted(x.items())},
        distance_residuals=distance_residuals,
        coordinate_residuals=coordinate_residuals,
        covariance=covariance,
        variance_factor=variance_factor,
        weighted_sum_squares=weighted_sq,
        redundancy=redundancy,
        iterations=iterations,
        converged=converged,
        max_standardized_residual=max_std,
    )
