"""Equivalence checking by simulation.

Every compilation step and placement and routing can/should change how a
design is built but not its behaviour. This module checks that by
simulating the same design at several stages on the same input values and
comparing the outputs after every step:

    word -> word_optimised -> bit -> bit_optimised -> mapped -> packed -> routed

`verify_design` compiles HDL and compares every stage against the first one.
`verify_equivalence` compares a packed netlist with its placed and routed
configuration.

Stimulus: every combination of the data inputs when there are a small number
of them, otherwise seeded random values. Note: a clock input is not treated
as data. For each input combination the clock is pulsed low / high for
several cycles, and the outputs are compared after every edge.
"""

from __future__ import annotations

import random
from typing import Protocol

from openxc2064.device.config import DeviceConfig
from openxc2064.device.fabric import OSCILLATOR_NET, Fabric
from openxc2064.mapping.xc2064_primitives import CLB, IOB
from openxc2064.pnr.flow import place_and_route
from openxc2064.pnr.placement import OSCILLATOR_SITE, Placement
from openxc2064.simulator import FabricSimulator, RTLSimulator
from openxc2064.synthesis.rtl_nodes import Netlist
from openxc2064.toolchain import compile_hdl_stages


class EquivalenceError(Exception):
    """Two simulations of the same design disagree."""


class Simulation(Protocol):
    """A simulation driven and read through bit-level port names, such as
    'a[2]' for bit 2 of port 'a', or 'clk[0]' for a 1-bit port."""

    def set(self, bit: str, value: int) -> None: ...
    def get(self, bit: str) -> int: ...
    def step(self) -> None: ...


class NetlistSimulation:
    """An RTLSimulator on a netlist."""

    def __init__(self, netlist: Netlist):
        self.sim = RTLSimulator(netlist)

    def set(self, bit: str, value: int) -> None:
        if bit in self.sim.input_ports:  # bit level and below: one port per bit
            self.sim.net_values[self.sim.input_ports[bit]] = value
        else:  # word level: 'a[2]' is bit 2 of the port 'a'
            self.sim.set(bit, value)

    def get(self, bit: str) -> int:
        if bit in self.sim.output_ports:
            return self.sim.net_values[self.sim.output_ports[bit]]
        return self.sim.get(bit)

    def step(self) -> None:
        self.sim.step()


class FabricSimulation:
    """A FabricSimulator on a placed and routed configuration."""

    def __init__(self, packed: Netlist, config: DeviceConfig, placement: Placement):
        self.sim = FabricSimulator(config)
        if self.sim.warnings:
            raise EquivalenceError(
                "fabric simulator warnings (router bug?): " + "; ".join(self.sim.warnings)
            )
        self.sites = {
            node.pad_name: placement.iob_sites[node.id]
            for node in packed.nodes
            if isinstance(node, IOB)
        }

    def set(self, bit: str, value: int) -> None:
        site = self.sites[bit]
        if site == OSCILLATOR_SITE:
            self.sim.set_net(OSCILLATOR_NET, value)
        else:
            self.sim.set_pad(site, value)

    def get(self, bit: str) -> int:
        return self.sim.get_pad(self.sites[bit])

    def step(self) -> None:
        self.sim.step()


def ports(packed: Netlist) -> tuple[list[str], list[str], str | None]:
    """The bit-level input and output port names of a packed netlist and the
    input that clocks its flip-flops (None if no input pad drives a K pin)."""
    iobs = [node for node in packed.nodes if isinstance(node, IOB)]
    inputs = sorted(iob.pad_name for iob in iobs if iob.is_input)
    outputs = sorted(iob.pad_name for iob in iobs if iob.is_output)

    clock_nets = {
        clb.inputs[4].name
        for clb in packed.nodes
        if isinstance(clb, CLB) and len(clb.inputs) > 4 and clb.inputs[4] is not None
    }
    clocks = sorted(
        iob.pad_name
        for iob in iobs
        if iob.is_input and iob.outputs[1] is not None and iob.outputs[1].name in clock_nets
    )
    if len(clocks) > 1:
        raise EquivalenceError(f"more than one clock input: {clocks}")
    return inputs, outputs, clocks[0] if clocks else None


def compare_simulations(
    simulations: dict[str, Simulation],
    inputs: list[str],
    outputs: list[str],
    clock: str | None,
    *,
    max_exhaustive_inputs: int = 8,
    random_vectors: int = 200,
    seed: int = 0,
    clock_cycles: int = 8,
) -> int:
    """Drive every simulation with the same inputs and after every step,
    compare each one's outputs with those of the first simulation (the
    reference). Raises EquivalenceError naming the first simulation, in
    order, that disagrees. Returns the number of comparisons made."""
    if not inputs or not outputs:
        raise EquivalenceError("design has no input or no output pads")

    data_inputs = [bit for bit in inputs if bit != clock]
    count = len(data_inputs)
    if count <= max_exhaustive_inputs:
        vectors = [tuple((value >> i) & 1 for i in range(count)) for value in range(2**count)]
        if clock is None:
            vectors = vectors + vectors  # a second pass exercises any stored state
    else:
        rng = random.Random(seed)
        vectors = [tuple(rng.randint(0, 1) for _ in range(count)) for _ in range(random_vectors)]

    reference_name, *other_names = simulations
    reference = simulations[reference_name]
    checks = 0

    def step_and_compare(step: int, values: tuple, phase: str) -> None:
        nonlocal checks
        for simulation in simulations.values():
            simulation.step()
        checks += 1
        for name in other_names:
            for bit in outputs:
                expected = reference.get(bit)
                actual = simulations[name].get(bit)
                if actual != expected:
                    assignment = dict(zip(data_inputs, values))
                    raise EquivalenceError(
                        f"'{name}' disagrees with '{reference_name}' on output '{bit}' "
                        f"at step {step}{phase} (inputs {assignment}): "
                        f"{reference_name}={expected}, {name}={actual}"
                    )

    for step, values in enumerate(vectors):
        for simulation in simulations.values():
            for bit, value in zip(data_inputs, values):
                simulation.set(bit, value)

        if clock is None:
            step_and_compare(step, values, "")
            continue

        for cycle in range(clock_cycles):
            for level in (0, 1):  # one clock cycle: low, then high
                for simulation in simulations.values():
                    simulation.set(clock, level)
                step_and_compare(step, values, f" cycle {cycle} clk={level}")

    return checks


def verify_equivalence(
    packed: Netlist,
    config: DeviceConfig,
    placement: Placement,
    *,
    max_exhaustive_inputs: int = 8,
    random_vectors: int = 200,
    seed: int = 0,
    clock_cycles: int = 8,
) -> int:
    """Check that a placed and routed configuration behaves like the packed
    netlist it was built from. Raises EquivalenceError on any difference.
    Returns the number of comparisons made."""
    inputs, outputs, clock = ports(packed)
    simulations = {
        "packed": NetlistSimulation(packed),
        "routed": FabricSimulation(packed, config, placement),
    }
    return compare_simulations(
        simulations,
        inputs,
        outputs,
        clock,
        max_exhaustive_inputs=max_exhaustive_inputs,
        random_vectors=random_vectors,
        seed=seed,
        clock_cycles=clock_cycles,
    )


def verify_design(
    hdl: str,
    top: str,
    *,
    routed: bool = True,
    fabric: Fabric | None = None,
    seed: int = 0,
    max_exhaustive_inputs: int = 8,
    random_vectors: int = 200,
    clock_cycles: int = 8,
) -> int:
    """Check that compiling `top` doesn't change what it does.

    Simulates the netlist after every compilation step (`compile_hdl_stages`)
    and, unless `routed` is False, the placed and routed configuration, all on
    the same inputs. The first stage (the synthesised word-level netlist) is
    the reference. Returns the number of comparisons made.

    `seed` seeds both the placer and the random input values.
    """
    stages = compile_hdl_stages(hdl, top)
    packed = stages["packed"]

    simulations: dict[str, Simulation] = {
        name: NetlistSimulation(netlist) for name, netlist in stages.items()
    }
    if routed:
        config, placement, _ = place_and_route(packed, fabric, seed=seed)
        simulations["routed"] = FabricSimulation(packed, config, placement)

    inputs, outputs, clock = ports(packed)
    return compare_simulations(
        simulations,
        inputs,
        outputs,
        clock,
        max_exhaustive_inputs=max_exhaustive_inputs,
        random_vectors=random_vectors,
        seed=seed,
        clock_cycles=clock_cycles,
    )
