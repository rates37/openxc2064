"""An 8-bit counter, clocked by the on-chip oscillator.

Run from the repo root with:
    uv run python examples/counter/counter.py
"""

from pathlib import Path

from openxc2064.device import Fabric
from openxc2064.device.fabric import OSCILLATOR_NET
from openxc2064.mapping.xc2064_primitives import IOB
from openxc2064.pnr import OSCILLATOR_SITE, PinAssignments, place_and_route
from openxc2064.simulator import FabricSimulator
from openxc2064.toolchain import compile_hdl_to_packed
from openxc2064.verify import verify_equivalence

HERE = Path(__file__).parent
WIDTH = 8

HDL = """module counter(input clk, output reg [7:0] count);
    always : seq @(posedge clk)
        count <= count + 1;
endmodule
"""

fabric = Fabric.load("xc2064_8x8")
packed = compile_hdl_to_packed(HDL, "counter")
pins = PinAssignments.from_file(HERE / "pin_assignments.csv")
config, placement, report = place_and_route(packed, fabric, pins=pins)

pads_used = sum(1 for site in placement.iob_sites.values() if site != OSCILLATOR_SITE)
print(f"CLBs used:   {len(placement.clb_sites)} of {len(fabric.clbs)}")
print(f"Pads used:   {pads_used} of {len(fabric.pad_banks())}")

# 256 clock cycles: every value of the 8-bit counter, compared at every edge
checks = verify_equivalence(packed, config, placement, clock_cycles=256)
print(f"Verified:    fabric and RTL agree over {checks} comparisons")

# count a few cycles in the fabric simulator, driving the oscillator net by hand
iob_by_pad = {node.pad_name: node for node in packed.nodes if isinstance(node, IOB)}
count_banks = [placement.iob_sites[iob_by_pad[f"count[{i}]"].id] for i in range(WIDTH)]

sim = FabricSimulator(config)
values = []
for _ in range(8):
    for level in (0, 1):  # one full clock cycle (low then high)
        sim.set_net(OSCILLATOR_NET, level)
        sim.step()
    values.append(sum(sim.get_pad(bank) << i for i, bank in enumerate(count_banks)))
print(f"counting:   {' '.join(str(v) for v in values)}")

config.save(HERE / "counter.json")
print(f"saved {HERE / 'counter.json'}")
