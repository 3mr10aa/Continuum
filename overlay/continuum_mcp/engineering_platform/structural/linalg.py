"""Dense linear algebra for structural finite elements.

Pure Python, no third-party dependency, so the engine runs inside the
Continuum engine process on any machine that can run Python 3.10.

Every routine validates its input and raises a named error instead of
returning a plausible-looking wrong answer. A singular stiffness matrix is
always reported: it means the analytical model has a mechanism, not that the
model is "approximately fine".
"""
from __future__ import annotations

from math import isfinite, sqrt
from typing import Iterable, Sequence


class SingularMatrixError(ValueError):
    """Raised when a stiffness matrix is singular or numerically unusable."""


def zeros(n: int, m: int | None = None) -> list[list[float]]:
    m = n if m is None else m
    return [[0.0] * m for _ in range(n)]


def identity(n: int) -> list[list[float]]:
    out = zeros(n)
    for i in range(n):
        out[i][i] = 1.0
    return out


def matmul(a: Sequence[Sequence[float]], b: Sequence[Sequence[float]]) -> list[list[float]]:
    if not a or not b:
        raise ValueError("matmul requires non-empty operands")
    if len(a[0]) != len(b):
        raise ValueError("matmul: inner dimensions disagree")
    out = zeros(len(a), len(b[0]))
    for i in range(len(a)):
        row = out[i]
        ai = a[i]
        for k in range(len(b)):
            aik = ai[k]
            if aik == 0.0:
                continue
            bk = b[k]
            for j in range(len(bk)):
                row[j] += aik * bk[j]
    return out


def transpose(a: Sequence[Sequence[float]]) -> list[list[float]]:
    return [list(row) for row in zip(*a)]


def matvec(a: Sequence[Sequence[float]], x: Sequence[float]) -> list[float]:
    if len(a[0]) != len(x):
        raise ValueError("matvec: dimension mismatch")
    return [sum(row[j] * x[j] for j in range(len(x))) for row in a]


def dot(a: Sequence[float], b: Sequence[float]) -> float:
    if len(a) != len(b):
        raise ValueError("dot: dimension mismatch")
    return sum(x * y for x, y in zip(a, b))


def cross(a: Sequence[float], b: Sequence[float]) -> tuple[float, float, float]:
    if len(a) != 3 or len(b) != 3:
        raise ValueError("cross requires 3-vectors")
    return (a[1] * b[2] - a[2] * b[1],
            a[2] * b[0] - a[0] * b[2],
            a[0] * b[1] - a[1] * b[0])


def norm(a: Sequence[float]) -> float:
    return sqrt(sum(v * v for v in a))


def unit(a: Sequence[float]) -> tuple[float, ...]:
    n = norm(a)
    if not isfinite(n) or n <= 1e-12:
        raise ValueError("cannot normalise a zero-length or non-finite vector")
    return tuple(v / n for v in a)


def add_scaled(target: list[list[float]], source: Sequence[Sequence[float]], factor: float = 1.0) -> None:
    """target += factor * source, in place."""
    for i, row in enumerate(source):
        trow = target[i]
        for j, value in enumerate(row):
            trow[j] += factor * value


def solve(a: Sequence[Sequence[float]], b: Sequence[float],
          *, pivot_tolerance: float = 1e-12) -> list[float]:
    """Solve a x = b by LU decomposition with scaled partial pivoting.

    The tolerance is relative to the row scale, so the check is independent of
    the unit system (N, mm vs kN, m) and of the overall magnitude of E and I.
    """
    n = len(b)
    if n == 0:
        raise ValueError("solve requires at least one unknown")
    if len(a) != n or any(len(row) != n for row in a):
        raise ValueError("solve requires a square matrix")
    if not all(isfinite(v) for v in b):
        raise ValueError("right-hand side must be finite")

    m = [list(map(float, row)) + [float(b[i])] for i, row in enumerate(a)]
    scale = [max((abs(v) for v in row[:-1]), default=0.0) for row in m]
    for i, s in enumerate(scale):
        if s == 0.0:
            raise SingularMatrixError(
                f"stiffness matrix row {i} is entirely zero: the degree of freedom is unconnected")
    if not all(isfinite(v) for row in m for v in row):
        raise ValueError("stiffness matrix contains a non-finite value")

    for col in range(n):
        pivot = max(range(col, n), key=lambda r: abs(m[r][col]) / scale[r])
        if abs(m[pivot][col]) <= pivot_tolerance * scale[pivot]:
            raise SingularMatrixError(
                "stiffness matrix is singular at degree of freedom "
                f"{col}: the analytical model has an unrestrained mechanism")
        if pivot != col:
            m[col], m[pivot] = m[pivot], m[col]
            scale[col], scale[pivot] = scale[pivot], scale[col]
        p = m[col][col]
        for j in range(col, n + 1):
            m[col][j] /= p
        for r in range(n):
            if r == col:
                continue
            f = m[r][col]
            if f:
                row_r, row_c = m[r], m[col]
                for j in range(col, n + 1):
                    row_r[j] -= f * row_c[j]
    return [m[i][n] for i in range(n)]


def cholesky_solve(a: Sequence[Sequence[float]], b: Sequence[float],
                   *, pivot_tolerance: float = 1e-12) -> list[float]:
    """Solve a symmetric positive-definite system, falling back to LU.

    The Cholesky factorisation is only valid for a positive-definite matrix;
    when it fails (a model with a mechanism, or a matrix made indefinite by a
    negative geometric stiffness) the general solver is used so the failure is
    reported by the singularity check rather than by a square root of a
    negative number.
    """
    n = len(b)
    if len(a) != n or any(len(row) != n for row in a):
        raise ValueError("cholesky_solve requires a square matrix")
    low = zeros(n)
    try:
        for i in range(n):
            for j in range(i + 1):
                s = a[i][j] - sum(low[i][k] * low[j][k] for k in range(j))
                if i == j:
                    if s <= 0.0:
                        raise ArithmeticError("not positive definite")
                    low[i][i] = sqrt(s)
                else:
                    low[i][j] = s / low[j][j]
    except (ArithmeticError, ZeroDivisionError):
        return solve(a, b, pivot_tolerance=pivot_tolerance)

    y = [0.0] * n
    for i in range(n):
        y[i] = (b[i] - sum(low[i][k] * y[k] for k in range(i))) / low[i][i]
    x = [0.0] * n
    for i in range(n - 1, -1, -1):
        x[i] = (y[i] - sum(low[k][i] * x[k] for k in range(i + 1, n))) / low[i][i]
    return x


def positive_definite(a: Sequence[Sequence[float]], *, tolerance: float = 1e-12) -> bool:
    """True when a Cholesky factorisation exists, i.e. the matrix is positive definite.

    A tangent stiffness that is not positive definite means the model has lost
    stability: for a second-order analysis it is the buckling check, so this is
    reported rather than solved around.
    """
    n = len(a)
    if n == 0 or len(a[0]) != n:
        return False
    low = zeros(n)
    scale = max((abs(a[i][i]) for i in range(n)), default=0.0) or 1.0
    for i in range(n):
        for j in range(i + 1):
            s = a[i][j] - sum(low[i][k] * low[j][k] for k in range(j))
            if i == j:
                if s <= tolerance * scale:
                    return False
                low[i][i] = sqrt(s)
            else:
                low[i][j] = s / low[j][j]
    return True


def max_abs(values: Iterable[float]) -> float:
    return max((abs(v) for v in values), default=0.0)


def quadratic_roots(a: float, b: float, c: float) -> tuple[float, ...]:
    """Real roots of a x^2 + b x + c = 0, largest first."""
    if a == 0.0:
        if b == 0.0:
            return ()
        return (-c / b,)
    disc = b * b - 4.0 * a * c
    if disc < 0.0:
        return ()
    r = sqrt(disc)
    return tuple(sorted(((-b + r) / (2.0 * a), (-b - r) / (2.0 * a)), reverse=True))
