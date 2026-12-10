"""Tests for the netlist checks (openxc2064.checks)."""

import pytest

from openxc2064.checks import netlist_problems
from openxc2064.synthesis.rtl_nodes import Netlist
from openxc2064.toolchain import compile_hdl_stages

ADDER_HDL = "module top(input [3:0] a, input [3:0] b, output [3:0] y); assign y = a + b; endmodule"
COUNTER_HDL = """module top(input clk, output reg [3:0] q);
    always : seq @(posedge clk) q <= q + 4'b0001;
endmodule"""


def inverter() -> Netlist:
    """A 1-bit netlist, y = ~a, that is consistent at bit level."""
    netlist = Netlist("top")
    a = netlist.create_net("a")
    y = netlist.create_net("y")
    netlist.add_input("a", a)
    netlist.inputs.append(a)
    netlist.add_logic("NOT", [a], [y])
    netlist.outputs.append(y)
    return netlist


@pytest.mark.parametrize("hdl", [ADDER_HDL, COUNTER_HDL], ids=["adder", "counter"])
def test_every_stage_of_a_compiled_design_is_consistent(hdl):
    for stage, netlist in compile_hdl_stages(hdl, "top").items():
        assert netlist_problems(netlist, stage) == [], stage


def test_a_consistent_netlist_has_no_problems():
    assert netlist_problems(inverter(), "bit") == []


def test_a_net_that_does_not_list_its_reader():
    netlist = inverter()
    gate = netlist.nodes[1]
    netlist.get_net("a").sinks.remove(gate)

    assert netlist_problems(netlist, "bit") == [
        f"node '{gate.id}' reads net 'a' 1 time(s), but the net lists it as a sink 0 time(s)"
    ]


def test_a_net_that_refers_to_a_removed_node():
    netlist = inverter()
    gate = netlist.nodes.pop()

    problems = netlist_problems(netlist, "bit")
    assert f"net 'a' refers to node '{gate.id}', which is not in the netlist" in problems
    assert "net 'y' is read but never driven" not in problems  # y still lists the gate


def test_two_nodes_with_the_same_id():
    netlist = inverter()
    netlist.nodes[1].id = netlist.nodes[0].id

    assert f"node id '{netlist.nodes[0].id}' is used by 2 nodes" in netlist_problems(netlist, "bit")


def test_a_net_missing_from_the_name_index():
    netlist = inverter()
    del netlist.nets_by_name["y"]

    assert netlist_problems(netlist, "bit") == ["net 'y' is missing from nets_by_name"]


def test_a_net_with_two_drivers_is_a_problem_from_bit_level_on():
    netlist = inverter()
    netlist.add_const(0, netlist.get_net("y"))

    assert netlist_problems(netlist, "word") == []
    assert netlist_problems(netlist, "bit") == ["net 'y' has 2 drivers"]


def test_a_net_that_is_read_but_never_driven():
    netlist = inverter()
    b = netlist.create_net("b")
    netlist.add_logic("AND", [netlist.get_net("a"), b], [netlist.create_net("z")])

    assert netlist_problems(netlist, "word") == ["net 'b' is read but never driven"]


def test_a_multi_bit_net_is_a_problem_from_bit_level_on():
    netlist = inverter()
    netlist.create_net("w", width=2)

    assert netlist_problems(netlist, "word") == []
    assert netlist_problems(netlist, "bit") == ["net 'w' is 2 bits wide in bit"]


def test_a_word_level_operation_after_lowering():
    netlist = inverter()
    y = netlist.get_net("y")
    gate = netlist.add_logic("ADD", [netlist.get_net("a"), y], [netlist.create_net("s")])

    assert netlist_problems(netlist, "bit") == [f"gate '{gate.id}' is a word-level ADD in bit"]


def test_a_node_kind_that_does_not_belong_to_the_stage():
    problems = netlist_problems(inverter(), "packed")

    assert "node 'in0' (Input) is not allowed in packed" in problems
    assert "node 'g1' (LogicGate) is not allowed in packed" in problems


def test_an_unknown_stage_is_rejected():
    with pytest.raises(ValueError, match="unknown stage 'routed'"):
        netlist_problems(inverter(), "routed")
