# Random testing of the compiler

This doc explains how openxc2064 tests the compiler with randomly generated designs. It also documents what that testing found.

## The idea

Hand-written tests only catch bugs in the test cases that were written during development. Random testing can generate thousands of new designs and check each one automatically.

It needs two things:

1. A generator: that produces valid designs.
2. An oracle: a way to decide, for any design, whether the compiler got it right (here "right" means every stage of the compilation exhibits identical behaviour)

The oracle here is differential testing (the idea of running the same input through several implementations that should agree, and treating any disagreement as a bug [McKeeman 1998]). The "implementations" are the stages of the compiler itself, since the synthesis/compilation pipeline has a lot of intermediate representations of the input design. [`verify_design`](../src/openxc2064/verify.py) simulates the netlist after every compilation step on the same input values/sequence, and compares each stage with the first one:

```mermaid
flowchart LR
  W["word<br/>(reference)"] --> WO[word_optimised] --> B[bit] --> BO[bit_optimised] --> M[mapped] --> P[packed] --> R[routed]
```

If a stage's outputs differ from the reference, the first such stage where that happens tells you where the bug is.

This combination, random programs plus a differential oracle, is how Csmith found hundreds of previously unknown bugs in the GCC and LLVM C compilers [Yang 2011]. VeriSmith applied it to Verilog synthesis tools, including Yosys and Vivado, using formal equivalence checking as the oracle [Herklotz 2020].

## How it works here

### Generating designs

[`tests/hdl_strategies.py`](../tests/hdl_strategies.py) uses the Hypothesis property-based testing library. A strategy describes how to build a random value. Hypothesis draws values from a strategy and runs a test on each.

The strategies build a design as an AST (the same classes the parser produces), so every design is valid by construction:

| Part        | What is generated                                                                                                                               |
| ----------- | ----------------------------------------------------------------------------------------------------------------------------------------------- |
| Inputs      | One to three data inputs, at most 6 bits in total, so every combination of input values can be exhaustively simulated. optionally a clock `clk` |
| Wires       | Up to two intermediate wires                                                                                                                    |
| Outputs     | One to three outputs, each driven by an `assign` statement, a combinational `if`/`else` tree that assigns it on every path, or by a register    |
| Expressions | Signals, single bits, slices and sized literals, combined with `& \| ^ + - ~ == != << >> && \|\| !` up to three levels deep                     |

Nothing can read a value that depends on itself except a register, to ensure that a generated design never contains a combinational loop or a latch.

### Printing them

[`openxc2064/hdl/printer.py`](../src/openxc2064/hdl/printer.py) turns an AST back into source text. It puts every binary operation in parentheses, so the text means the same under any operator precedence. `test_printing_then_parsing_gives_back_the_same_ast` checks that on every generated design, which tests the parser and the printer at the same time.

### The property

```python
@given(designs())
def test_every_compilation_stage_behaves_like_the_synthesised_design(module):
    verify_design(format_module(module), "top", routed=False, ...)
```

Placement and routing are left out of this test (`routed=False`) to keep it fast.

### Shrinking

When a test fails, Hypothesis shrinks the failing design: it repeatedly tries smaller variants and keeps any that still fail. A failing design with three outputs and two nested `if`s typically comes back as one or two lines. That turns a random failure into a more readable bug report.

### Bugs that are already known

There are some known bugs already (before this testing was implemented). Each one has a switch at the top of `tests/hdl_strategies.py`, off by default, that stops the generator producing the construct that triggers it. CI then tests everything else. Switching one on reproduces its bug. Once the corresponding bug is fixed, the switch will be deleted.

| Switch                   | What it allows                                                                       |
| ------------------------ | ------------------------------------------------------------------------------------ |
| `WORD_LEVEL_CONSTANTS`   | Constants inside `& \| ^ ~ -`: literals, and identities such as `x ^ x` and `x & ~x` |
| `BUSES_AS_BOOLEANS`      | Multi-bit operands of `&& \|\| !` and multi-bit `if` conditions                      |
| `WIRE_WIDTH_CHANGES`     | A wire narrower or wider than the value assigned to it                               |
| `WIDE_SHIFT_AMOUNTS`     | A shift amount wider than the value being shifted                                    |
| `NARROW_REGISTER_VALUES` | A register assigned a narrower value                                                 |
| `REGISTER_FEEDBACK`      | Logic that reads registers                                                           |

Two more known bugs depend on how the packer happens to pair LUTs, so the generator cannot avoid them. The test skips any design that hits one of them. On a typical run about 3% of designs are skipped this way.

### Running it

| Command                                                                   | What it does                                    | Time            |
| ------------------------------------------------------------------------- | ----------------------------------------------- | --------------- |
| `uv run pytest tests/test_random_designs.py`                              | The `ci` profile: the same 50 designs every run | About 3 s       |
| `uv run pytest tests/test_random_designs.py --hypothesis-profile=explore` | The `explore` profile: 2,000 new random designs | About 3 minutes |

The profiles are defined in `tests/conftest.py`. CI runs the `ci` profile, which never changes. Run the `explore` profile by hand after changing the compiler.

## What it found

Hypothesis found four bugs that all code reviews had missed, and found several known ones again. Each example below is a minimal design that fails, found by shrinking and then tidied by hand.

### New bugs:

| Minimal design                                                                                                                                           | What happens                                                                                                                                                                                                                       |
| -------------------------------------------------------------------------------------------------------------------------------------------------------- | ---------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `input [1:0] a; output [1:0] y; assign y = a[0] << a;`                                                                                                   | Lowering crashes (`IndexError`). The result is sized to the wider operand (2 bits), and lowering reads past the end of the 1-bit value being shifted.                                                                              |
| A combinational output whose logic packs into two CLBs that feed each other: `if (a[0]) y = a; else if (a[1]) y = a; else y = ((a << a) == (a & a[1]));` | `RTLSimulator` reports a combinational loop in the packed netlist. There isn't one: one CLB's LUT ignores the pin that closes the cycle. The simulator decides dependencies from the input-mux settings, not from the truth table. |
| `input a; output reg [1:0] q; always : seq @(posedge clk) q <= a;`                                                                                       | Lowering crashes (`IndexError`) on a register assigned a narrower value.                                                                                                                                                           |
| `output reg [3:0] q; always : seq @(posedge clk) if (a[0]) if (a == q[2]) q <= a + 4'b0000;`                                                             | The mapper creates the same net twice (`Duplicate net name`). It maps recursively, and the register feedback brings it back to a net it is still in the middle of mapping.                                                         |

### Known bugs:

| Minimal design                                                                                                  | First stage that differs        |
| --------------------------------------------------------------------------------------------------------------- | ------------------------------- |
| `input a; assign y = a & 2'b10;` (should be 0)                                                                  | `word_optimised`                |
| `input [1:0] a; assign y = a == ~(a ^ a);`: the optimiser folds `a ^ a` to 0, then `~0` to 1 instead of `2'b11` | `word_optimised`                |
| `input a; wire [1:0] t; assign t = a; assign y = t[1];`                                                         | Lowering crashes (`IndexError`) |
| `input a; assign y = a && (a + 2'b01);` (should be 1)                                                           | `bit`                           |
| Two registers and a shared wire, packed so that one CLB would need three outputs                                | Packing fails (`CapacityError`) |

### A bug in the generator

One early failure was in the generator itself: a logical expression was recorded as 1 bit wide while the value it actually built was 2 bits wide, so it declared a wire too narrow for its value.

## References

- [McKeeman 1998] W. M. McKeeman. "Differential Testing for Software." _Digital Technical Journal_ 10(1), 1998.
- [Claessen 2000] K. Claessen and J. Hughes. "QuickCheck: A Lightweight Tool for Random Testing of Haskell Programs." ICFP, 2000.
- [Yang 2011] X. Yang, Y. Chen, E. Eide and J. Regehr. "Finding and Understanding Bugs in C Compilers." PLDI, 2011.
- [MacIver 2019] D. R. MacIver, Z. Hatfield-Dodds and many contributors. "Hypothesis: A New Approach to Property-Based Testing." _Journal of Open Source Software_ 4(43), 2019.
- [Herklotz 2020] Y. Herklotz and J. Wickerson. "Finding and Understanding Bugs in FPGA Synthesis Tools." FPGA, 2020.
