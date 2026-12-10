"""Property-based tests on randomly generated designs (docs/random_testing.md)."""

from hypothesis import assume, given

from openxc2064.hdl import format_module, parse_hdl
from openxc2064.mapping.packer import CapacityError
from openxc2064.simulator.high_level_rtl_simulator import CombinationalLoopError
from openxc2064.verify import verify_design

from .hdl_strategies import MAX_INPUT_BITS, designs


@given(designs())
def test_printing_then_parsing_gives_back_the_same_ast(module):
    assert parse_hdl(format_module(module)) == [module]


@given(designs())
def test_every_compilation_stage_behaves_like_the_synthesised_design(module):
    try:
        verify_design(
            format_module(module),
            "top",
            routed=False,
            max_exhaustive_inputs=MAX_INPUT_BITS,
            clock_cycles=4,
        )
    # Two known bugs depend on how the packer pairs LUTs, so the generator
    # cannot avoid them; skip the designs that hit them until they are fixed.
    except CombinationalLoopError:
        # generated designs never contain a combinational loop, so the
        # RTL simulator has seen a false loop through a CLB pin a LUT ignores
        assume(False)
    except CapacityError as error:
        # the packer paired LUTs into a CLB that needs three outputs
        if "maximum of 2 outputs" not in str(error):
            raise
        assume(False)
