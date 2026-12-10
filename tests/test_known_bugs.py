"""Behaviour the toolchain currently gets wrong.

Each test states the correct behaviour and is marked xfail(strict=True). When
a fix lands, the test passes and strict=True turns that into a failure. The
fix then removes the xfail marker and moves the test into the test file for
the stage it covers where it stays as a regression test.

Delete this file once it is empty.
"""

import pytest

from openxc2064.checks import netlist_problems
from openxc2064.device import Fabric
from openxc2064.hdl import parse_hdl
from openxc2064.mapping.mapper import GreedyMapper
from openxc2064.simulator import RTLSimulator
from openxc2064.synthesis import (
    HDLElaborator,
    HDLValidationError,
    LoweringPass,
    SynthesisException,
    Synthesiser,
)
from openxc2064.synthesis.rtl_nodes import Netlist
from openxc2064.toolchain import compile_hdl_stages
from openxc2064.verify import verify_design

# an error reported by the front end (before mapping)
FRONT_END_ERRORS = (HDLValidationError, SynthesisException)


def known_bug(reason: str):
    return pytest.mark.xfail(strict=True, reason=reason)


def synthesise(hdl: str) -> Netlist:
    """Parses, elaborates and synthesises the module `top`."""
    return Synthesiser(HDLElaborator(parse_hdl(hdl)).get_library()).synthesise("top")


def evaluate(hdl: str, **inputs: int) -> dict[str, int]:
    """Simulates the synthesised word-level netlist of `top` for one set of
    input values, and returns the value of every output."""
    sim = RTLSimulator(synthesise(hdl))
    for name, value in inputs.items():
        sim.set(name, value)
    sim.step()
    return {name: sim.get(name) for name in sim.output_ports}


@pytest.fixture(scope="module")
def fabric8() -> Fabric:
    return Fabric.load("xc2064_8x8")


# Designs whose compilation stages do not all behave like the synthesised
# netlist, or whose compilation crashes.
STAGE_MISMATCHES = [
    pytest.param(
        "module top(input [3:0] a, output [3:0] y); assign y = a & 4'b0011; endmodule",
        marks=known_bug("the word-level optimiser treats a & c, with c a multi-bit constant, as a"),
        id="and-with-a-multi-bit-constant",
    ),
    pytest.param(
        "module top(input [3:0] a, output [3:0] y); assign y = a | 4'b0100; endmodule",
        marks=known_bug("the word-level optimiser treats a | c, with c a multi-bit constant, as a"),
        id="or-with-a-multi-bit-constant",
    ),
    pytest.param(
        "module top(input [3:0] a, output [3:0] y); assign y = a ^ 4'b0101; endmodule",
        marks=known_bug("the word-level optimiser treats a ^ c, with c nonzero, as ~a"),
        id="xor-with-a-multi-bit-constant",
    ),
    pytest.param(
        "module top(input [3:0] a, output [3:0] y); assign y = a & 1; endmodule",
        marks=known_bug("the word-level optimiser treats a & 1, with a multi-bit, as a"),
        id="and-with-one",
    ),
    pytest.param(
        "module top(input [1:0] a, output y); assign y = a == ~(a ^ a); endmodule",
        marks=known_bug("the word-level optimiser folds ~0 on two bits to 1, not 2'b11"),
        id="not-of-a-folded-constant",
    ),
    pytest.param(
        "module top(input [3:0] a, output y);"
        " wire [1:0] t; assign t = a; assign y = t == 2'b11; endmodule",
        marks=known_bug("the optimiser bypasses a buffer that truncates a 4-bit value to 2 bits"),
        id="truncating-wire",
    ),
    pytest.param(
        "module top(input [1:0] a, input [1:0] b, output y); assign y = a && b; endmodule",
        marks=known_bug("lowering applies && to bit 0 of each operand only"),
        id="logical-and-of-buses",
    ),
    pytest.param(
        "module top(input [1:0] a, output y); assign y = !a; endmodule",
        marks=known_bug("lowering applies ! to bit 0 of its operand only"),
        id="logical-not-of-a-bus",
    ),
    pytest.param(
        "module top(input [1:0] a, input b, output reg y);"
        " always : comb if (a) y = b; else y = 0; endmodule",
        marks=known_bug("lowering tests only bit 0 of a multi-bit if condition"),
        id="multi-bit-if-condition",
    ),
    pytest.param(
        "module top(input [1:0] a, output [1:0] y); assign y = a[0] << a; endmodule",
        marks=known_bug("lowering reads past the end of a value narrower than its shift result"),
        id="shift-wider-than-its-value",
    ),
    pytest.param(
        "module top(input [1:0] a, output reg y); always : comb"
        " if (a[0]) y = a; else if (a[1]) y = a; else y = ((a << a) == (a & a[1]));"
        " endmodule",
        marks=known_bug(
            "the RTL simulator reports a false combinational loop through a CLB pin"
            " that the CLB's LUT ignores"
        ),
        id="false-loop-in-packed-netlist",
    ),
    pytest.param(
        "module top(input a, input clk, output reg [1:0] q);"
        " always : seq @(posedge clk) q <= a; endmodule",
        marks=known_bug("lowering reads past the end of a value narrower than its register"),
        id="register-assigned-a-narrower-value",
    ),
    pytest.param(
        "module top(input [1:0] a, input clk, output reg [3:0] q);"
        " always : seq @(posedge clk) if (a[0]) if (a == q[2]) q <= a + 4'b0000; endmodule",
        marks=known_bug("register feedback leads the mapper to create the same net twice"),
        id="mapper-feedback",
    ),
]


@pytest.mark.parametrize("hdl", STAGE_MISMATCHES)
def test_every_stage_behaves_like_the_synthesised_design(hdl):
    verify_design(hdl, "top", routed=False)


# Designs that compile correctly but fail in packing, placement, or routing.
ROUTED_MISMATCHES = [
    pytest.param(
        "module top(input clk, input d, output reg q);"
        " always : seq @(negedge clk) q <= d; endmodule",
        marks=known_bug("the packer clocks every flip-flop on the rising edge"),
        id="negedge-register",
    ),
    pytest.param(
        "module top(input a, output [1:0] y, output z); assign y = 2'b10; assign z = a; endmodule",
        marks=known_bug("a constant output reaches a pad, and the fabric has no constant source"),
        id="constant-output",
    ),
    pytest.param(
        "module top(input clk, output reg q); always : seq @(posedge clk) q <= 1; endmodule",
        marks=known_bug("a flip-flop's data input is routed from a constant net"),
        id="register-with-a-constant-input",
    ),
    pytest.param(
        "module top(input clk, input a, input b, output y, output reg q, output z);"
        " assign y = a & b; always : seq @(posedge clk) q <= y; assign z = a | b; endmodule",
        marks=known_bug("the packer pairs LUTs into a CLB that needs three outputs"),
        id="clb-with-three-outputs",
    ),
]


@pytest.mark.parametrize("hdl", ROUTED_MISMATCHES)
def test_every_stage_including_the_fabric_behaves_alike(hdl, fabric8):
    verify_design(hdl, "top", fabric=fabric8)


# Designs whose synthesised netlist computes the wrong values.


@known_bug("bit indices of a range that does not start at 0 are not converted to offsets")
def test_index_into_a_range_that_does_not_start_at_zero():
    hdl = "module top(input [7:4] a, output y); assign y = a[5]; endmodule"
    for value in range(16):
        assert evaluate(hdl, a=value)["y"] == (value >> 1) & 1


@known_bug("the elaborator reports a default followed by an override as two drivers")
def test_default_then_override_in_one_block():
    hdl = """module top(input a, output reg [1:0] y);
        always : comb begin
            y = 2'b00;
            y[1] = a;
        end
    endmodule"""
    for a in (0, 1):
        assert evaluate(hdl, a=a)["y"] == a << 1


@known_bug("assigning to a slice inside an always block crashes the elaborator")
def test_slice_assignments_in_an_always_block():
    hdl = """module top(input [1:0] a, output reg [3:0] y);
        always : comb begin
            y[1:0] = a;
            y[3:2] = a;
        end
    endmodule"""
    for a in range(4):
        assert evaluate(hdl, a=a)["y"] == a | (a << 2)


@known_bug("a blocking assignment reads the final value of a variable, not the latest")
def test_blocking_assignment_reads_the_latest_value():
    hdl = """module top(input a, input b, output reg y);
        reg t;
        always : comb begin
            t = a;
            y = t;
            t = b;
        end
    endmodule"""
    for a in (0, 1):
        for b in (0, 1):
            assert evaluate(hdl, a=a, b=b)["y"] == a


@known_bug("reading a variable after assigning it in the same block creates a loop")
def test_blocking_assignment_can_update_a_variable():
    hdl = """module top(input [1:0] a, input [1:0] b, output reg [1:0] y);
        always : comb begin
            y = a;
            y = y ^ b;
        end
    endmodule"""
    for a in range(4):
        for b in range(4):
            assert evaluate(hdl, a=a, b=b)["y"] == a ^ b


@known_bug("& binds tighter than + (SystemVerilog: + binds tighter)")
def test_addition_binds_tighter_than_bitwise_and():
    hdl = """module top(input [1:0] a, input [1:0] b, input [1:0] c, output [1:0] y);
        assign y = a + b & c;
    endmodule"""
    for a in range(4):
        for b in range(4):
            for c in range(4):
                assert evaluate(hdl, a=a, b=b, c=c)["y"] == ((a + b) & c) & 3


@known_bug("& binds tighter than == (SystemVerilog: == binds tighter)")
def test_equality_binds_tighter_than_bitwise_and():
    hdl = """module top(input [1:0] a, input [1:0] b, input [1:0] c, output [1:0] y);
        assign y = a & b == c;
    endmodule"""
    for a in range(4):
        for b in range(4):
            for c in range(4):
                assert evaluate(hdl, a=a, b=b, c=c)["y"] == a & int(b == c)


@known_bug("a sum is as wide as its widest operand, so a wider result loses the carry")
def test_a_wider_result_keeps_the_carry():
    hdl = """module top(input [1:0] a, input [1:0] b, output [2:0] y);
        assign y = a + b;
    endmodule"""
    for a in range(4):
        for b in range(4):
            assert evaluate(hdl, a=a, b=b)["y"] == a + b


# Netlists whose two sides of a connection disagree.


@known_bug(
    "after removing a buffer, the optimiser lists a node once as a reader of a net"
    " that the node reads twice"
)
def test_the_optimiser_keeps_a_net_and_its_readers_consistent():
    hdl = (
        "module top(input [1:0] a, output y); wire t; assign t = a[0]; assign y = t == t; endmodule"
    )
    netlist = compile_hdl_stages(hdl, "top")["word_optimised"]
    assert netlist_problems(netlist, "word_optimised") == []


# Designs the front end accepts but should reject with an error.
CHILD = "module child(input a, input b, output y); assign y = a & b; endmodule\n"

REJECTED = [
    pytest.param(
        "module top(input a, input b, output reg y); always : comb if (a) y = b; endmodule",
        marks=known_bug("an incomplete if in a combinational block infers a latch silently"),
        id="latch",
    ),
    pytest.param(
        "module top(input clk, input a, output reg q1, output reg q2);"
        " always : seq @(posedge clk) begin q1 = a; q2 = q1; end endmodule",
        marks=known_bug("blocking assignments are accepted in sequential blocks"),
        id="blocking-assignment-in-a-sequential-block",
    ),
    pytest.param(
        "module top(input a, output y, output z); assign z = a; endmodule",
        marks=known_bug("an output that is never driven is accepted"),
        id="undriven-output",
    ),
    pytest.param(
        "module top(input a, output y); wire w; assign y = a & w; endmodule",
        marks=known_bug("reading a wire that is never driven is accepted"),
        id="undriven-wire",
    ),
    pytest.param(
        CHILD + "module top(input a, output y); child u0(.a(a), .y(y)); endmodule",
        marks=known_bug("an unconnected input port of an instance is accepted"),
        id="unconnected-instance-input",
    ),
    pytest.param(
        "module top(inout a, output y); assign y = a; endmodule",
        marks=known_bug("inout ports are accepted but cannot be compiled"),
        id="inout-port",
    ),
    pytest.param(
        CHILD + "module top(input a, input b, output y);"
        " child #(.W(2)) u0(.a(a), .b(b), .y(y)); endmodule",
        marks=known_bug("parameter overrides are parsed and ignored"),
        id="unknown-parameter",
    ),
    pytest.param(
        CHILD + "module top(input a, input b, output y);"
        " child u0(.a(a), .a(b), .b(b), .y(y)); endmodule",
        marks=known_bug("a port connected twice in one instance is accepted"),
        id="port-connected-twice",
    ),
    pytest.param(
        "module top(input [0:3] a, output y); assign y = a[0]; endmodule",
        marks=known_bug("ascending ranges are accepted with a different bit order"),
        id="ascending-range",
    ),
]


@pytest.mark.parametrize("hdl", REJECTED)
def test_the_front_end_rejects(hdl):
    with pytest.raises(FRONT_END_ERRORS):
        synthesise(hdl)


@known_bug("two instances with the same name are reported as a net name collision")
def test_duplicate_instance_names_are_rejected_by_the_elaborator():
    hdl = (
        CHILD
        + """module top(input a, input b, output y, output z);
        child u0(.a(a), .b(b), .y(y));
        child u0(.a(a), .b(b), .y(z));
    endmodule"""
    )
    with pytest.raises(HDLValidationError, match="u0"):
        synthesise(hdl)


@known_bug("RANGE and INDEX are lexer tokens, so spaces inside brackets do not parse")
def test_spaces_inside_a_range():
    parse_hdl("module top(input [3 : 0] a, output y); assign y = a[ 0 ]; endmodule")


# A combinational loop makes the mapper loop forever.
@pytest.mark.xfail(run=False, reason="the mapper loops forever on a combinational loop")
def test_the_mapper_rejects_a_combinational_loop():
    hdl = "module top(input a, input b, output reg y); always : comb if (a) y = b; endmodule"
    lowered = LoweringPass().run(synthesise(hdl))
    with pytest.raises(Exception):
        GreedyMapper(k_max=3).run(lowered)
