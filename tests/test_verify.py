"""Tests for equivalence checking by simulation (openxc2064.verify)."""

import pytest

from openxc2064.device import Fabric
from openxc2064.mapping.xc2064_primitives import CLB, IOB, LUT
from openxc2064.pnr.flow import place_and_route
from openxc2064.simulator import FabricSimulator
from openxc2064.toolchain import compile_hdl_stages, compile_hdl_to_packed
from openxc2064.verify import (
    EquivalenceError,
    NetlistSimulation,
    compare_simulations,
    ports,
    verify_design,
    verify_equivalence,
)

COUNTER_HDL = """module counter(input clk, output reg [7:0] count);
    always : seq @(posedge clk)
        count = count + 1;
endmodule
"""

REG_ADDER_HDL = """module radder(input [3:0] a, input [3:0] b, output reg [3:0] sum, input clk);
    always : seq @(posedge clk)
        sum = a + b;
endmodule
"""


@pytest.fixture(scope="module")
def fabric8() -> Fabric:
    return Fabric.load("xc2064_8x8")


def test_counter_is_clocked_for_many_cycles(fabric8):
    packed = compile_hdl_to_packed(COUNTER_HDL, "counter")
    config, placement, _ = place_and_route(packed, fabric8, seed=0)

    checks = verify_equivalence(packed, config, placement)
    assert checks > 4


def test_counter_deep_coverage_over_full_range(fabric8):
    # 256 rising edges wraps the 8-bit counter exactly once
    packed = compile_hdl_to_packed(COUNTER_HDL, "counter")
    config, placement, _ = place_and_route(packed, fabric8, seed=0)

    checks = verify_equivalence(packed, config, placement, clock_cycles=256)
    assert checks >= 256


def test_two_stage_shift_register_shifts_one_stage_per_edge(fabric8):
    # The minimal test that registers sample simultaneously. With d held high a
    # correct shift register fills one stage per rising edge. If a flip-flop
    # could see another's post-edge value the signal would race through both
    # stages at once (i.e., q = 3 immediately). Based on a race that the web
    # simulator previously had.
    # See: commit 72e184a70f441be35b127ace5fb79d69a266c236
    hdl = """module shift2(input clk, input d, output reg [1:0] q);
        always : seq @(posedge clk) begin
            q[1] = q[0];
            q[0] = d;
        end
    endmodule
    """
    packed = compile_hdl_to_packed(hdl, "shift2")
    config, placement, _ = place_and_route(packed, fabric8, seed=0)

    iobs = {n.pad_name: n for n in packed.nodes if isinstance(n, IOB)}
    sim = FabricSimulator(config)
    assert sim.warnings == []

    sim.set_pad(placement.iob_sites[iobs["d[0]"].id], 1)
    clk_bank = placement.iob_sites[iobs["clk[0]"].id]
    q_banks = [placement.iob_sites[iobs[f"q[{i}]"].id] for i in range(2)]

    seen = []
    for _ in range(4):
        for level in (0, 1):
            sim.set_pad(clk_bank, level)
            sim.step()
        seen.append(sum(sim.get_pad(b) << i for i, b in enumerate(q_banks)))

    assert seen == [1, 3, 3, 3], f"expected one stage per edge, got {seen}"


def test_registered_adder_verifies_under_clock_protocol(fabric8):
    packed = compile_hdl_to_packed(REG_ADDER_HDL, "radder")
    config, placement, _ = place_and_route(packed, fabric8, seed=0)
    verify_equivalence(packed, config, placement, max_exhaustive_inputs=6)


ADDER_HDL = """module adder(input [1:0] a, input [1:0] b, output [1:0] sum);
    assign sum = a + b;
endmodule
"""


def test_compile_hdl_stages_keeps_every_step_in_order():
    stages = compile_hdl_stages(ADDER_HDL, "adder")

    assert list(stages) == [
        "word",
        "word_optimised",
        "bit",
        "bit_optimised",
        "mapped",
        "packed",
    ]
    assert any(isinstance(node, LUT) for node in stages["mapped"].nodes)
    assert any(isinstance(node, CLB) for node in stages["packed"].nodes)


def test_ports_finds_the_clock_input():
    inputs, outputs, clock = ports(compile_hdl_to_packed(COUNTER_HDL, "counter"))

    assert inputs == ["clk[0]"]
    assert outputs == [f"count[{i}]" for i in range(8)]
    assert clock == "clk[0]"


def test_verify_design_passes_a_correct_design(fabric8):
    assert verify_design(ADDER_HDL, "adder", fabric=fabric8) > 0
    assert verify_design(REG_ADDER_HDL, "radder", fabric=fabric8, max_exhaustive_inputs=6) > 0


def test_verify_design_can_stop_before_place_and_route(monkeypatch):
    def place_and_route(*args, **kwargs):
        raise AssertionError("routed=False must not place and route")

    monkeypatch.setattr("openxc2064.verify.place_and_route", place_and_route)
    assert verify_design(ADDER_HDL, "adder", routed=False) > 0


def test_the_first_stage_that_differs_is_reported():
    stages = compile_hdl_stages(ADDER_HDL, "adder")

    # break the mapped netlist; the packed netlist was built before this, so
    # only the mapped stage is wrong
    lut = next(node for node in stages["mapped"].nodes if isinstance(node, LUT))
    lut.truth_table ^= 1

    simulations = {name: NetlistSimulation(netlist) for name, netlist in stages.items()}
    inputs, outputs, clock = ports(stages["packed"])
    with pytest.raises(EquivalenceError, match="'mapped' disagrees with 'word'"):
        compare_simulations(simulations, inputs, outputs, clock)
