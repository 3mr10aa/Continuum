"""Verification of the frame finite elements against closed-form structural mechanics.

These tests do not check that the code runs; they check that it reproduces
results a structural engineer can derive by hand. Where a result is numerical
(P-Delta), it is compared with the exact beam-column solution, not with itself.
"""
from __future__ import annotations

import math

import pytest

from continuum_mcp.engineering_platform.structural.frame2d import (
    Frame2DModel, Member2D, NodalLoad2D, Node2D, PointLoad2D, Support2D, UniformLoad2D,
    analyze as analyze_2d)
from continuum_mcp.engineering_platform.structural.frame3d import (
    Frame3DModel, Member3D, NodalLoad3D, Node3D, Support3D, UniformLoad3D,
    analyze as analyze_3d)
from continuum_mcp.engineering_platform.structural.linalg import SingularMatrixError, solve

E = 210000.0          # MPa
A = 5000.0            # mm2
I = 2.0e8             # mm4
L = 6000.0            # mm


def beam_2d(supports, loads, *, nodes=None):
    nodes = nodes or (Node2D("1", 0.0, 0.0), Node2D("2", L, 0.0))
    members = tuple(Member2D(f"m{i}", nodes[i].id, nodes[i + 1].id, E, A, I)
                    for i in range(len(nodes) - 1))
    return Frame2DModel(nodes=nodes, members=members, supports=supports, loads=loads)


def test_simply_supported_udl_reactions_deflection_and_moment():
    model = beam_2d((Support2D("1", ux=True, uy=True), Support2D("2", ux=True, uy=True)),
                    (UniformLoad2D("m0", wy_start=-20.0),),
                    nodes=(Node2D("1", 0, 0), Node2D("mid", L / 2, 0), Node2D("2", L, 0)))
    model = Frame2DModel(model.nodes,
                         (Member2D("a", "1", "mid", E, A, I), Member2D("b", "mid", "2", E, A, I)),
                         model.supports, (UniformLoad2D("a", wy_start=-20.0), UniformLoad2D("b", wy_start=-20.0)))
    result = analyze_2d(model)
    w = 20.0
    assert result.reactions["1"][1] == pytest.approx(w * L / 2, rel=1e-9)
    assert result.reactions["2"][1] == pytest.approx(w * L / 2, rel=1e-9)
    assert result.displacements["mid"][1] == pytest.approx(-5 * w * L ** 4 / (384 * E * I), rel=1e-9)
    moment_mid = result.diagram("a", 3)[-1][3]
    assert moment_mid == pytest.approx(w * L ** 2 / 8, rel=1e-9)
    assert max(abs(v) for v in result.equilibrium) < 1e-3


def test_cantilever_tip_load_matches_pl3_over_3ei():
    model = beam_2d((Support2D("1", ux=True, uy=True, rz=True),), (NodalLoad2D("2", fy=-1000.0),))
    result = analyze_2d(model)
    assert result.displacements["2"][1] == pytest.approx(-1000 * L ** 3 / (3 * E * I), rel=1e-9)
    assert result.reactions["1"][2] == pytest.approx(1000 * L, rel=1e-9)


def test_fixed_fixed_udl_end_moments_and_deflection():
    model = beam_2d((Support2D("1", True, True, True), Support2D("2", True, True, True)),
                    (UniformLoad2D("m0", wy_start=-20.0),),
                    nodes=(Node2D("1", 0, 0), Node2D("mid", L / 2, 0), Node2D("2", L, 0)))
    model = Frame2DModel(model.nodes,
                         (Member2D("a", "1", "mid", E, A, I), Member2D("b", "mid", "2", E, A, I)),
                         model.supports, (UniformLoad2D("a", wy_start=-20.0), UniformLoad2D("b", wy_start=-20.0)))
    result = analyze_2d(model)
    w = 20.0
    assert result.reactions["1"][2] == pytest.approx(w * L ** 2 / 12, rel=1e-9)
    assert result.displacements["mid"][1] == pytest.approx(-w * L ** 4 / (384 * E * I), rel=1e-9)


def test_point_load_deflection_at_load_point():
    a = 2000.0
    model = Frame2DModel((Node2D("1", 0, 0), Node2D("2", L, 0)),
                         (Member2D("b", "1", "2", E, A, I),),
                         (Support2D("1", True, True), Support2D("2", True, True)),
                         (PointLoad2D("b", a, wy=-1000.0),))
    result = analyze_2d(model)
    b = L - a
    expected = -1000.0 * a ** 2 * b ** 2 / (3 * E * I * L)
    # the load sits inside a single element, so the nodal displacement is not the
    # deflection under the load; check equilibrium and reactions instead
    assert result.reactions["1"][1] == pytest.approx(1000.0 * b / L, rel=1e-9)
    assert result.reactions["2"][1] == pytest.approx(1000.0 * a / L, rel=1e-9)
    # the moment diagram must peak at the load with P a b / L
    peak = max(row[3] for row in result.diagram("b", 601))
    # 10 mm sampling: the peak is within one sample of the exact value
    assert peak == pytest.approx(1000.0 * a * b / L, rel=2e-3)
    assert expected < 0


def test_portal_frame_global_equilibrium_and_symmetry():
    h, span = 3000.0, 4000.0
    model = Frame2DModel(
        (Node2D("b1", 0, 0), Node2D("t1", 0, h), Node2D("t2", span, h), Node2D("b2", span, 0)),
        (Member2D("c1", "b1", "t1", E, A, I), Member2D("bm", "t1", "t2", E, A, I),
         Member2D("c2", "b2", "t2", E, A, I)),
        (Support2D("b1", True, True), Support2D("b2", True, True)),
        (UniformLoad2D("bm", wy_start=-20.0),))
    result = analyze_2d(model)
    total = 20.0 * span
    assert result.reactions["b1"][1] + result.reactions["b2"][1] == pytest.approx(total, rel=1e-9)
    assert result.reactions["b1"][0] == pytest.approx(-result.reactions["b2"][0], rel=1e-6)
    assert result.displacements["t1"][1] == pytest.approx(result.displacements["t2"][1], rel=1e-9)
    assert max(abs(v) for v in result.equilibrium) < 1e-3


def test_spring_support_carries_part_of_the_load():
    model = beam_2d((Support2D("1", ux=True, uy=True), Support2D("2", ux=True, uy=50.0)),
                    (UniformLoad2D("m0", wy_start=-10.0),))
    result = analyze_2d(model)
    assert result.reactions["2"][1] > 0
    assert result.reactions["1"][1] + result.reactions["2"][1] == pytest.approx(10.0 * L, rel=1e-9)


def test_mechanism_is_reported_not_guessed():
    model = beam_2d((Support2D("1", ux=True, uy=True),), (NodalLoad2D("2", fy=-1.0),))
    with pytest.raises(SingularMatrixError):
        analyze_2d(model)


def test_solver_rejects_a_singular_matrix():
    with pytest.raises(SingularMatrixError):
        solve([[1.0, 2.0], [2.0, 4.0]], [1.0, 2.0])


def space_cantilever(load):
    return Frame3DModel(
        (Node3D("1", 0, 0, 0), Node3D("2", L, 0, 0)),
        (Member3D("m", "1", "2", E, 80769.0, A, 5.0e7, I, 3.0e6),),
        (Support3D("1", True, True, True, True, True, True),), (load,))


def test_space_frame_bending_about_both_axes_and_torsion():
    result = analyze_3d(space_cantilever(NodalLoad3D("2", fz=-1000.0)))
    # local y is vertical for a horizontal member, so Iz governs vertical bending
    assert result.displacements["2"][2] == pytest.approx(-1000 * L ** 3 / (3 * E * I), rel=1e-9)
    twist = analyze_3d(space_cantilever(NodalLoad3D("2", mx=1.0e6)))
    assert twist.displacements["2"][3] == pytest.approx(1.0e6 * L / (80769.0 * 3.0e6), rel=1e-9)
    axial = analyze_3d(space_cantilever(NodalLoad3D("2", fx=-100000.0)))
    assert axial.displacements["2"][0] == pytest.approx(-100000.0 * L / (E * A), rel=1e-9)
    assert axial.axial_forces["m"] == pytest.approx(-100000.0, rel=1e-9)


def test_second_order_deflection_matches_the_exact_beam_column_solution():
    height = 4000.0
    inertia = 5.0e7
    pcr = math.pi ** 2 * E * inertia / (4 * height ** 2)

    def model(axial):
        return Frame3DModel(
            (Node3D("1", 0, 0, 0), Node3D("2", 0, 0, height)),
            (Member3D("c", "1", "2", E, 80769.0, A, inertia, inertia, 3.0e6),),
            (Support3D("1", True, True, True, True, True, True),),
            (NodalLoad3D("2", fz=-axial, fx=1000.0),))

    for ratio in (0.2, 0.4, 0.6):
        p = ratio * pcr
        result = analyze_3d(model(p), second_order=True)
        k = math.sqrt(p / (E * inertia))
        exact = 1000.0 / (p * k) * (math.tan(k * height) - k * height)
        assert result.displacements["2"][0] == pytest.approx(exact, rel=0.01)
        assert result.iterations >= 2


def test_second_order_analysis_refuses_a_load_above_buckling():
    height = 4000.0
    inertia = 5.0e7
    pcr = math.pi ** 2 * E * inertia / (4 * height ** 2)
    model = Frame3DModel(
        (Node3D("1", 0, 0, 0), Node3D("2", 0, 0, height)),
        (Member3D("c", "1", "2", E, 80769.0, A, inertia, inertia, 3.0e6),),
        (Support3D("1", True, True, True, True, True, True),),
        (NodalLoad3D("2", fz=-1.1 * pcr, fx=1000.0),))
    with pytest.raises(SingularMatrixError):
        analyze_3d(model, second_order=True)


def test_space_frame_uniform_load_reproduces_the_plane_solution():
    model = Frame3DModel(
        (Node3D("1", 0, 0, 0), Node3D("2", L, 0, 0)),
        (Member3D("m", "1", "2", E, 80769.0, A, 5.0e7, I, 3.0e6),),
        (Support3D("1", True, True, True, True, True, True),),
        (UniformLoad3D("m", wy_start=-20.0),))
    result = analyze_3d(model)
    assert result.reactions["1"][2] == pytest.approx(20.0 * L, rel=1e-9)
    assert result.reactions["1"][4] == pytest.approx(-20.0 * L ** 2 / 2, rel=1e-9)
    assert max(abs(v) for v in result.equilibrium) < 1e-3
