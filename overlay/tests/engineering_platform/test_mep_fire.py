"""Fire: NFPA 13 layout limits, Hazen-Williams validated against the NFPA example, hydraulics, pump."""
from __future__ import annotations

import math

import pytest

from continuum_mcp.engineering_platform.mep.fire import (
    BAR_PER_M_WATER, HAZARDS, Pipe, SprinklerHead, fire_pump_check,
    hazen_williams_head_loss_m, pump_shaft_power_kw, solve_sprinkler_tree, sprinkler_layout)


def test_hazen_williams_reproduces_the_nfpa_13_imperial_example():
    # NFPA 13 worked example: 20 gpm through 1.049 in ID steel (C = 120) -> 0.1301 psi/ft
    q_m3s = 20.0 * 0.00378541 / 60.0
    d_m = 1.049 * 0.0254
    slope = hazen_williams_head_loss_m(q_m3s, d_m, 1.0, 120.0)
    assert slope * 0.433527 == pytest.approx(0.1301, rel=2e-3)


def test_hazen_williams_scales_with_flow_and_diameter():
    q = 0.005
    small = hazen_williams_head_loss_m(q, 0.05, 1.0, 120.0)
    large = hazen_williams_head_loss_m(q, 0.10, 1.0, 120.0)
    assert small > large
    assert hazen_williams_head_loss_m(q, 0.05, 10.0, 120.0) == pytest.approx(small * 10.0, rel=1e-12)
    assert hazen_williams_head_loss_m(0.0, 0.05, 10.0, 120.0) == 0.0


def test_light_hazard_layout_stays_inside_the_spacing_and_coverage_limits():
    hazard = HAZARDS["light"]
    layout = sprinkler_layout(20.0, 12.0, hazard)
    assert layout.coverage_m2 <= hazard.max_coverage_m2 + 1e-9
    assert max(layout.spacing_along_m, layout.spacing_between_m) <= hazard.max_spacing_m + 1e-9
    assert layout.status == "checks_passed"
    assert layout.count == layout.rows * layout.columns


def test_ordinary_hazard_needs_more_heads_than_light_hazard():
    light = sprinkler_layout(30.0, 20.0, HAZARDS["light"])
    ordinary = sprinkler_layout(30.0, 20.0, HAZARDS["ordinary_2"])
    assert ordinary.count > light.count
    assert ordinary.coverage_m2 <= HAZARDS["ordinary_2"].max_coverage_m2 + 1e-9


def _tree(branch_pipe_mm: float = 40.0, main_mm: float = 100.0, heads: int = 6):
    pipes = [Pipe("main", "source", "j0", 20.0, main_mm)]
    previous = "j0"
    sprinklers = []
    for index in range(heads):
        node = f"n{index}"
        pipes.append(Pipe(f"p{index}", previous, node, 3.0, branch_pipe_mm))
        sprinklers.append(SprinklerHead(f"h{index}", node, 80.0, 12.1))
        previous = node
    return sprinklers, pipes


def test_hydraulic_calculation_converges_and_conserves_flow():
    sprinklers, pipes = _tree()
    hazard = HAZARDS["ordinary_1"]
    result = solve_sprinkler_tree(sprinklers, pipes, "source", hazard)
    assert result.iterations < 100
    assert result.supply_flow_lpm == pytest.approx(sum(result.head_flows_lpm.values()) +
                                                   hazard.hose_allowance_lpm, rel=1e-9)
    assert result.supply_pressure_bar > 0
    # every head must carry at least its design flow (density x coverage)
    for head in sprinklers:
        assert result.head_flows_lpm[head.id] >= hazard.density_mm_per_min * head.coverage_m2 - 1e-6


def test_heads_further_from_the_source_see_less_pressure():
    sprinklers, pipes = _tree()
    result = solve_sprinkler_tree(sprinklers, pipes, "source", HAZARDS["ordinary_1"])
    # h5 is the far end of the branch, h0 the near end
    assert result.head_pressures_bar["h5"] < result.head_pressures_bar["h0"]
    assert result.head_flows_lpm["h0"] > result.head_flows_lpm["h5"]


def test_a_longer_run_needs_more_pressure():
    sprinklers, pipes = _tree()
    short = solve_sprinkler_tree(sprinklers, pipes, "source", HAZARDS["ordinary_1"])
    longer = [Pipe(p.id, p.upstream, p.downstream, p.length_m * 2.0, p.diameter_mm, p.c_factor,
                   p.elevation_change_m) for p in pipes]
    long_result = solve_sprinkler_tree(sprinklers, longer, "source", HAZARDS["ordinary_1"])
    assert long_result.supply_pressure_bar > short.supply_pressure_bar


def test_elevation_increases_the_demand():
    sprinklers, pipes = _tree()
    flat = solve_sprinkler_tree(sprinklers, pipes, "source", HAZARDS["ordinary_1"])
    rising = [Pipe(p.id, p.upstream, p.downstream, p.length_m, p.diameter_mm, p.c_factor,
                   10.0 if p.id == "main" else 0.0) for p in pipes]
    tall = solve_sprinkler_tree(sprinklers, rising, "source", HAZARDS["ordinary_1"])
    assert tall.supply_pressure_bar == pytest.approx(flat.supply_pressure_bar + 10.0 * BAR_PER_M_WATER, rel=0.05)


def test_design_area_guard_refuses_a_partial_calculation():
    sprinklers, pipes = _tree(heads=4)      # 4 x 12.1 = 48 m2, far below the 140 m2 design area
    result = solve_sprinkler_tree(sprinklers, pipes, "source", HAZARDS["ordinary_1"])
    assert result.status == "failed"
    assert any(f["code"] == "DESIGN_AREA_SHORT" for f in result.report.findings)


def test_a_network_that_is_not_a_tree_is_rejected():
    sprinklers = [SprinklerHead("h1", "a", 80.0, 12.0)]
    pipes = [Pipe("p1", "source", "a", 5.0, 40.0), Pipe("p2", "source", "a", 5.0, 40.0)]
    with pytest.raises(ValueError):
        solve_sprinkler_tree(sprinklers, pipes, "source", HAZARDS["light"])


def test_fire_pump_envelope_pass_and_fail():
    curve = [(0.0, 7.0), (500.0, 6.4), (1000.0, 5.6), (1500.0, 4.6)]
    good = fire_pump_check(curve, rated_flow_lpm=1000.0, rated_head_bar=5.6,
                           demand_flow_lpm=1100.0, demand_pressure_bar=4.0)
    assert good.status in {"checks_passed", "review_required"}
    assert not any(f["code"] == "PUMP_ENVELOPE_150" for f in good.report.findings)
    # a curve that falls away too fast fails the 65 % rule
    weak = [(0.0, 7.0), (500.0, 5.0), (1000.0, 5.6), (1500.0, 2.0)]
    bad = fire_pump_check(weak, rated_flow_lpm=1000.0, rated_head_bar=5.6,
                          demand_flow_lpm=1100.0, demand_pressure_bar=4.0)
    assert bad.status == "failed"
    assert any(f["code"] == "PUMP_ENVELOPE_150" for f in bad.report.findings)


def test_fire_pump_reports_a_demand_it_cannot_meet():
    curve = [(0.0, 7.0), (500.0, 6.4), (1000.0, 5.6), (1500.0, 4.6)]
    result = fire_pump_check(curve, rated_flow_lpm=1000.0, rated_head_bar=5.6,
                             demand_flow_lpm=1000.0, demand_pressure_bar=6.5)
    assert any(f["code"] == "PUMP_DEMAND_UNMET" for f in result.report.findings)


def test_pump_shaft_power():
    # 1000 L/min at 5 bar: P = rho g Q H / eta
    power = pump_shaft_power_kw(1000.0, 5.0, 0.65)
    expected = 1000.0 * 9.81 * (1000.0 / 60000.0) * (5.0 / BAR_PER_M_WATER) / 0.65 / 1000.0
    assert power == pytest.approx(expected, rel=1e-9)
