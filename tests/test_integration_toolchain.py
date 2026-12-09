from openxc2064.simulator import RTLSimulator
from openxc2064.toolchain import compile_hdl_to_packed as compile_hdl_to_packed_netlist


def set_bus(sim: RTLSimulator, port: str, val: int, width: int = 4):
    for i in range(width):
        port_id = f"{port}[{i}]"
        net_name = sim.input_ports[port_id]
        sim.net_values[net_name] = (val >> i) & 1


def get_bus(sim: RTLSimulator, port: str, width: int = 4) -> int:
    val = 0
    for i in range(width):
        port_id = f"{port}[{i}]"
        net_name = sim.output_ports[port_id]
        val |= sim.net_values[net_name] << i
    return val


def test_full_toolchain_adder():
    hdl = """
    module adder(input [3:0] a, input [3:0] b, output [3:0] sum);
        assign sum = a + b;
    endmodule
    """
    nl = compile_hdl_to_packed_netlist(hdl, "adder")
    sim = RTLSimulator(nl)

    set_bus(sim, "a", 5)
    set_bus(sim, "b", 7)
    sim.step()
    assert get_bus(sim, "sum") == 12

    set_bus(sim, "a", 15)
    set_bus(sim, "b", 2)
    sim.step()
    assert get_bus(sim, "sum") == 1  # 17 % 16


def test_full_toolchain_registered_adder():
    hdl = """
    module adder(input [3:0] a, input [3:0] b, output reg [3:0] sum, input clk);
        always : seq @(posedge clk)
            sum = a + b;
    endmodule
    """
    nl = compile_hdl_to_packed_netlist(hdl, "adder")
    sim = RTLSimulator(nl)

    set_bus(sim, "a", 5)
    set_bus(sim, "b", 7)
    set_bus(sim, "clk", 0, 1)
    sim.step()

    set_bus(sim, "clk", 1, 1)
    sim.step()
    assert get_bus(sim, "sum") == 12


def test_full_toolchain_shift_register():
    hdl = """
    module shift_reg(input clk, input d_in, output reg [3:0] q);
        always : seq @(posedge clk) begin
            q[3] = q[2];
            q[2] = q[1];
            q[1] = q[0];
            q[0] = d_in;
        end
    endmodule
    """
    nl = compile_hdl_to_packed_netlist(hdl, "shift_reg")
    sim = RTLSimulator(nl)

    # 0 -> 1 -> 0 -> 1
    seq = [1, 0, 1, 0]
    for bit in seq:
        set_bus(sim, "d_in", bit, 1)
        set_bus(sim, "clk", 0, 1)
        sim.step()
        set_bus(sim, "clk", 1, 1)
        sim.step()

    assert get_bus(sim, "q") == 0b1010


def test_full_toolchain_optimisation_pass():
    # Dead code and constant folding should be entirely pruned
    hdl = """
    module optimisable(input [3:0] a, input [3:0] b, output [3:0] y);
        wire [3:0] dead_wire;
        wire [3:0] always_zero;
        wire [3:0] always_a;
        
        // Dead code that doesn't feed output
        assign dead_wire = a ^ b;
        
        // Constant folding (A & 0)
        assign always_zero = b & 4'b0000;
        
        // Identity folding (A | 0)
        assign always_a = a | 4'b0000;
        
        // The final output (a ^ 0 = a)
        assign y = always_a ^ always_zero;
    endmodule
    """
    nl = compile_hdl_to_packed_netlist(hdl, "optimisable")
    sim = RTLSimulator(nl)

    set_bus(sim, "a", 4)
    set_bus(sim, "b", 15)
    sim.step()
    # The output 'y' should just track 'a'
    assert get_bus(sim, "y") == 4

    set_bus(sim, "a", 11)
    sim.step()
    assert get_bus(sim, "y") == 11


def test_pipeline_optimises_after_lowering():
    # Lowering introduces constant-fed gates (zero-extension of narrow or
    # constant operands, ripple-carry seeds). A second optimiser pass after
    # lowering folds these before mapping
    from openxc2064.mapping.xc2064_primitives import CLB

    adder_hdl = """
    module adder(input [3:0] a, input [3:0] b, output [3:0] sum);
        assign sum = a + b;
    endmodule
    """
    nl = compile_hdl_to_packed_netlist(adder_hdl, "adder")
    assert sum(1 for n in nl.nodes if isinstance(n, CLB)) <= 8

    incr_hdl = """
    module incr(input [3:0] a, output [3:0] y);
        assign y = a + 1;
    endmodule
    """
    nl = compile_hdl_to_packed_netlist(incr_hdl, "incr")
    assert sum(1 for n in nl.nodes if isinstance(n, CLB)) <= 3

    # the extra pass must not change behaviour on a constant-heavy design
    sim = RTLSimulator(nl)
    for a_val in range(16):
        set_bus(sim, "a", a_val)
        sim.step()
        assert get_bus(sim, "y") == ((a_val + 1) & 0xF)
