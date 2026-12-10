"""Structural checks on a netlist. For use between compilation steps.

A netlist is a graph stored twice over: a node lists its input and output
nets, and a net lists the nodes that drive it and the nodes it feeds. A pass
that edits one side and forgets the other leaves a graph that later passes
read inconsistently.

`netlist_problems(netlist, stage)` returns a list of problems, empty when the
netlist is consistent. The stage names are those of `compile_hdl_stages`.
"""

from __future__ import annotations

from collections import Counter

from openxc2064.mapping.xc2064_primitives import CLB, IOB, LUT
from openxc2064.synthesis.rtl_nodes import DFF, Constant, Input, LogicGate, Net, Netlist, Node

WORD_STAGES = ("word", "word_optimised")
BIT_STAGES = ("bit", "bit_optimised", "mapped", "packed")

# the node kinds each stage may contain
NODE_KINDS: dict[str, tuple[type, ...]] = {
    "word": (Input, Constant, LogicGate, DFF),
    "word_optimised": (Input, Constant, LogicGate, DFF),
    "bit": (Input, Constant, LogicGate, DFF),
    "bit_optimised": (Input, Constant, LogicGate, DFF),
    "mapped": (Input, Constant, LUT, DFF),
    "packed": (CLB, IOB, Constant),
}

# the gates lowering produces
BIT_GATES = {"AND", "OR", "XOR", "NOT", "BUF", "MUX"}


def _count(items: list, item) -> int:
    """How many entries of `items` are `item` itself (by identity: the node
    classes compare by value, so `in` and `list.count` would match copies)."""
    return sum(1 for entry in items if entry is item)


def _connections(node: Node) -> tuple[list[Net], list[Net]]:
    # a packed CLB or IOB keeps None in place of an unused pin
    inputs = [net for net in node.inputs if net is not None]
    outputs = [net for net in node.outputs if net is not None]
    return inputs, outputs


def _distinct(nets: list[Net]) -> list[Net]:
    """The nets in `nets`, each once, in order."""
    return list({id(net): net for net in nets}.values())


def netlist_problems(netlist: Netlist, stage: str) -> list[str]:
    """Checks `netlist`, the result of compilation step `stage`, and returns
    one line per problem found."""
    if stage not in NODE_KINDS:
        raise ValueError(f"unknown stage '{stage}'; expected one of {list(NODE_KINDS)}")
    problems: list[str] = []
    nodes = netlist.nodes
    nets = netlist.nets
    node_ids = {id(node) for node in nodes}
    net_ids = {id(net) for net in nets}

    # names and identities
    for node_id, count in Counter(node.id for node in nodes).items():
        if count > 1:
            problems.append(f"node id '{node_id}' is used by {count} nodes")
    for name, count in Counter(net.name for net in nets).items():
        if count > 1:
            problems.append(f"net name '{name}' is used by {count} nets")
    for net in nets:
        if netlist.nets_by_name.get(net.name) is not net:
            problems.append(f"net '{net.name}' is missing from nets_by_name")
    for name, net in netlist.nets_by_name.items():
        if id(net) not in net_ids:
            problems.append(f"nets_by_name['{name}'] is not one of the netlist's nets")
    for port in (*netlist.inputs, *netlist.outputs):
        if id(port) not in net_ids:
            problems.append(f"port net '{port.name}' is not one of the netlist's nets")

    # both sides of every connection agree
    for node in nodes:
        if not isinstance(node, NODE_KINDS[stage]):
            problems.append(f"node '{node.id}' ({type(node).__name__}) is not allowed in {stage}")
        inputs, outputs = _connections(node)
        for net in _distinct(inputs):
            if id(net) not in net_ids:
                problems.append(
                    f"node '{node.id}' reads net '{net.name}', which is not in the netlist"
                )
            elif _count(net.sinks, node) != _count(inputs, net):
                problems.append(
                    f"node '{node.id}' reads net '{net.name}' {_count(inputs, net)} time(s), "
                    f"but the net lists it as a sink {_count(net.sinks, node)} time(s)"
                )
        for net in _distinct(outputs):
            if id(net) not in net_ids:
                problems.append(
                    f"node '{node.id}' drives net '{net.name}', which is not in the netlist"
                )
            elif _count(net.drivers, node) != _count(outputs, net):
                problems.append(
                    f"node '{node.id}' drives net '{net.name}' {_count(outputs, net)} time(s), "
                    f"but the net lists it as a driver {_count(net.drivers, node)} time(s)"
                )
    for net in nets:
        for node in (*net.drivers, *net.sinks):
            if id(node) not in node_ids:
                problems.append(
                    f"net '{net.name}' refers to node '{node.id}', which is not in the netlist"
                )

    # every net that is read or is an output has a driver; a packed netlist's
    # input ports are pad nets, driven from outside the chip
    external = {id(net) for net in netlist.inputs} if stage == "packed" else set()
    outputs = {id(net) for net in netlist.outputs}
    for net in nets:
        if not net.drivers and id(net) not in external and (net.sinks or id(net) in outputs):
            problems.append(f"net '{net.name}' is read but never driven")

    # A word-level net assigned in parts (y[0] = ...; y[1] = ...) has one
    # driver per part, so the single-driver rule starts at bit level.
    if stage in BIT_STAGES:
        for net in nets:
            if net.width != 1:
                problems.append(f"net '{net.name}' is {net.width} bits wide in {stage}")
            if len(net.drivers) > 1:
                problems.append(f"net '{net.name}' has {len(net.drivers)} drivers")
        if stage in ("bit", "bit_optimised"):
            for node in nodes:
                if isinstance(node, LogicGate) and node.op not in BIT_GATES:
                    problems.append(f"gate '{node.id}' is a word-level {node.op} in {stage}")

    return problems
