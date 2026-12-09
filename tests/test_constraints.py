"""Pin (pad) assignment constraints."""

import pytest

from openxc2064.device import Fabric
from openxc2064.mapping.xc2064_primitives import IOB
from openxc2064.pnr import (
    AnnealingPlacer,
    DesignView,
    PinConstraintError,
    PinConstraints,
    place_and_route,
    verify_equivalence,
)
from openxc2064.simulator import FabricSimulator
from openxc2064.toolchain import build, compile_hdl_to_packed

COUNTER_HDL = """module counter(input clk, output reg [3:0] count);
    always : seq @(posedge clk)
        count = count + 1;
endmodule
"""

ADDER_HDL = """module adder(input [3:0] a, input [3:0] b, output [3:0] sum);
    assign sum = a + b;
endmodule
"""


@pytest.fixture(scope="module")
def fabric8() -> Fabric:
    return Fabric.load("xc2064_8x8")


@pytest.fixture(scope="module")
def counter_packed():
    return compile_hdl_to_packed(COUNTER_HDL, "counter")


@pytest.fixture(scope="module")
def counter_design(counter_packed):
    return DesignView(counter_packed)


def pads_of(packed, prefix: str) -> list[IOB]:
    return sorted(
        (n for n in packed.nodes if isinstance(n, IOB) and n.pad_name.startswith(prefix)),
        key=lambda n: n.pad_name,
    )


def test_assign_and_assign_bus_name_pads_bitwise():
    pins = PinConstraints().assign("clk", "AA_IO0")
    pins.assign_bus("count", ["AB_IO0", "AB_IO1"])
    assert pins.pins == {
        "clk": "AA_IO0",
        "count[0]": "AB_IO0",
        "count[1]": "AB_IO1",
    }


def test_assign_buses_lays_each_bus_out_in_order():
    banks = [f"B{i}" for i in range(6)]
    pins = PinConstraints().assign_buses([("a", 2), ("b", 3)], banks)

    assert pins.pins == {
        "a[0]": "B0",
        "a[1]": "B1",
        "b[0]": "B2",
        "b[1]": "B3",
        "b[2]": "B4",
    }


def test_assign_buses_rejects_a_pool_that_is_too_small():
    with pytest.raises(PinConstraintError, match="5 pads needed"):
        PinConstraints().assign_buses([("a", 2), ("b", 3)], ["B0", "B1"])


def test_assign_buses_chains_and_shares_a_pool_with_a_scalar(fabric8):
    north = fabric8.pad_banks(edge="N")
    pins = PinConstraints({"clk": fabric8.pad_banks(edge="W")[0]})
    returned = pins.assign_buses([("count", 4)], north)

    assert returned is pins
    assert pins.pins["count[0]"] == north[0]
    assert pins.pins["count[3]"] == north[3]


def test_resolve_maps_pad_names_to_iob_nodes(counter_design, fabric8):
    north = fabric8.pad_banks(edge="N")
    pins = PinConstraints({"clk": fabric8.pad_banks(edge="W")[0]})
    pins.assign_buses([("count", 4)], north)

    resolved = pins.resolve(counter_design, fabric8)

    # every constraint lands on a distinct IOB node and its requested bank
    assert len(resolved) == 5
    assert sorted(resolved.values()) == sorted(
        [fabric8.pad_banks(edge="W")[0], *north[:4]]
    )


def test_resolve_rejects_two_pads_on_one_bank(counter_design, fabric8):
    bank = fabric8.pad_banks(edge="N")[0]
    pins = PinConstraints({"clk": bank, "count[0]": bank})
    with pytest.raises(PinConstraintError, match="claimed by both"):
        pins.resolve(counter_design, fabric8)


def test_resolve_rejects_a_bare_bus_name(counter_design, fabric8):
    pins = PinConstraints({"count": fabric8.pad_banks(edge="N")[0]})
    with pytest.raises(PinConstraintError, match="4 bits wide"):
        pins.resolve(counter_design, fabric8)


def test_resolve_rejects_an_unknown_pad(counter_design, fabric8):
    with pytest.raises(PinConstraintError, match="no top-level pad named 'nope'"):
        PinConstraints({"nope": "AA_IO0"}).resolve(counter_design, fabric8)


def test_resolve_rejects_an_unknown_bank(counter_design, fabric8):
    with pytest.raises(PinConstraintError, match="unknown IO bank"):
        PinConstraints({"clk": "ZZ_IO9"}).resolve(counter_design, fabric8)


def test_resolve_rejects_a_padless_bank(counter_design):
    fabric = Fabric.load("xc2064_3x3")
    bank_id = fabric.pad_banks()[0]
    fabric.io_banks[bank_id].has_pad = False

    with pytest.raises(PinConstraintError, match="no physical pad"):
        PinConstraints({"clk": bank_id}).resolve(counter_design, fabric)


def test_resolve_rejects_the_same_pad_pinned_twice(counter_design, fabric8):
    # 'clk' and 'clk[0]' name the same pad; silently letting one win is a trap
    with pytest.raises(PinConstraintError, match="pinned more than once"):
        PinConstraints({"clk": "AA_IO0", "clk[0]": "AA_IO1"}).resolve(
            counter_design, fabric8
        )


def test_constraints_roundtrip_json():
    pins = PinConstraints().assign_buses([("count", 2)], ["AB_IO0", "AB_IO1"])
    assert PinConstraints.from_json(pins.to_json()).pins == pins.pins


def test_from_json_rejects_a_non_object():
    with pytest.raises(PinConstraintError, match="must be a dict"):
        PinConstraints.from_json("[1, 2, 3]")


# placement and routing with constraints
def test_a_pinned_bus_lands_on_a_contiguous_row(counter_packed, fabric8):
    clk_bank = fabric8.pad_banks(edge="W")[0]
    row = fabric8.pad_banks(edge="N")[4:8]
    pins = PinConstraints({"clk": clk_bank}).assign_bus("count", row)

    config, placement, _ = place_and_route(counter_packed, fabric8, seed=0, pins=pins)

    outs = pads_of(counter_packed, "count")
    assert [placement.iob_sites[n.id] for n in outs] == row
    assert placement.iob_sites[pads_of(counter_packed, "clk")[0].id] == clk_bank

    # a pinned design still routes cleanly and still matches the RTL
    assert FabricSimulator(config).warnings == []
    verify_equivalence(counter_packed, config, placement, clock_cycles=32)


def test_pins_hold_for_every_seed(counter_packed, fabric8):
    row = fabric8.pad_banks(edge="S")[:4]
    pins = PinConstraints().assign_bus("count", row)
    outs = pads_of(counter_packed, "count")

    for seed in range(3):
        placement = AnnealingPlacer().run(
            DesignView(counter_packed), fabric8, seed=seed, pins=pins
        )
        assert [placement.iob_sites[n.id] for n in outs] == row


def test_partial_constraints_leave_the_rest_free(fabric8):
    packed = compile_hdl_to_packed(ADDER_HDL, "adder")
    pins = PinConstraints({"a[0]": "AA_IO0", "sum[3]": "HH_IO1"})

    config, placement, _ = place_and_route(packed, fabric8, seed=0, pins=pins)

    by_name = {n.pad_name: n for n in packed.nodes if isinstance(n, IOB)}
    assert placement.iob_sites[by_name["a[0]"].id] == "AA_IO0"
    assert placement.iob_sites[by_name["sum[3]"].id] == "HH_IO1"

    # everything else still got a distinct, real pad bank
    assert placement.validate(DesignView(packed), fabric8) == []
    banks = list(placement.iob_sites.values())
    assert len(set(banks)) == len(banks)
    verify_equivalence(packed, config, placement)


def test_empty_constraints_place_like_no_constraints(counter_design, fabric8):
    baseline = AnnealingPlacer().run(counter_design, fabric8, seed=0)

    for empty in (None, PinConstraints(), {}):
        same = AnnealingPlacer().run(counter_design, fabric8, seed=0, pins=empty)
        assert same.iob_sites == baseline.iob_sites
        assert same.clb_sites == baseline.clb_sites


def test_a_plain_dict_is_accepted(counter_packed, fabric8):
    placement = AnnealingPlacer().run(
        DesignView(counter_packed), fabric8, seed=0, pins={"clk": "AA_IO2"}
    )
    assert placement.iob_sites[pads_of(counter_packed, "clk")[0].id] == "AA_IO2"


def test_build_accepts_pins(fabric8):
    pins = PinConstraints({"clk": "AA_IO0"})
    _, placement, report = build(COUNTER_HDL, "counter", fabric=fabric8, seed=0, pins=pins)
    assert "AA_IO0" in placement.iob_sites.values()
    assert report.total_hops > 0
