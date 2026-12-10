"""Hypothesis strategies that generate small, valid HDL designs.

A design is built as an AST (of openxc2064.hdl.ast_nodes) and printed with
openxc2064.hdl.printer.

Every generated module is called `top` and has:

- one to three data inputs, at most MAX_INPUT_BITS bits in total, so that
  verification can try every combination of input values
- optionally a clock input `clk`, used only to clock registers
- up to two intermediate wires, each read only by later code
- one to three outputs, each driven by a continuous assignment, a
  combinational if/else tree that assigns it on every path, or a register

See docs/random_testing.md
"""

from __future__ import annotations

from hypothesis import assume
from hypothesis import strategies as st

from openxc2064.hdl.ast_nodes import (
    AlwaysComb,
    AlwaysSeq,
    AssignStmt,
    BinaryOp,
    BlockStmt,
    Direction,
    Identifier,
    IfStmt,
    Index,
    Indexed,
    Module,
    Number,
    Port,
    ProcAssignStmt,
    Range,
    UnaryOp,
    WireDecl,
)

MAX_INPUT_BITS = 6
MAX_WIDTH = 4
MAX_DEPTH = 3

WORD_LEVEL_CONSTANTS = False
BUSES_AS_BOOLEANS = False
WIRE_WIDTH_CHANGES = False
WIDE_SHIFT_AMOUNTS = False
NARROW_REGISTER_VALUES = False
REGISTER_FEEDBACK = False

Signals = dict[str, int]  # readable signal name -> width


def _range(width: int) -> Range | None:
    return Range(msb=width - 1, lsb=0) if width > 1 else None


@st.composite
def leaves(draw, signals: Signals, literals: bool):
    """A signal, one bit of it, a slice of it, or (if allowed) a literal."""
    kinds = ["signal", "bit", "slice"] + (["literal"] if literals else [])
    kind = draw(st.sampled_from(kinds))
    if kind == "literal":
        width = draw(st.integers(1, MAX_WIDTH))
        value = draw(st.integers(0, 2**width - 1))
        return Number(f"{width}'b{value:0{width}b}"), width

    name = draw(st.sampled_from(sorted(signals)))
    width = signals[name]
    if kind == "bit" and width > 1:
        index = draw(st.integers(0, width - 1))
        return Indexed(Identifier(name), index=Index(str(index))), 1
    if kind == "slice" and width > 1:
        lsb = draw(st.integers(0, width - 1))
        msb = draw(st.integers(lsb, width - 1))
        return Indexed(Identifier(name), range=Range(msb, lsb)), msb - lsb + 1
    return Identifier(name), width


@st.composite
def conditions(draw, signals: Signals, depth: int):
    """A 1-bit value: a 1-bit signal or bit, a comparison, or a logical
    combination of conditions."""
    if BUSES_AS_BOOLEANS:
        return draw(expressions(signals, depth, literals=False))[0]

    kind = "bit" if depth == 0 else draw(st.sampled_from(["bit", "compare", "not", "logical"]))
    if kind == "compare":
        left, _ = draw(expressions(signals, depth - 1, literals=True))
        right, _ = draw(expressions(signals, depth - 1, literals=True))
        return BinaryOp(left, draw(st.sampled_from(["==", "!="])), right)
    if kind == "not":
        return UnaryOp("!", draw(conditions(signals, depth - 1)))
    if kind == "logical":
        left = draw(conditions(signals, depth - 1))
        right = draw(conditions(signals, depth - 1))
        return BinaryOp(left, draw(st.sampled_from(["&&", "||"])), right)

    name = draw(st.sampled_from(sorted(signals)))
    if signals[name] == 1:
        return Identifier(name)
    index = draw(st.integers(0, signals[name] - 1))
    return Indexed(Identifier(name), index=Index(str(index)))


@st.composite
def expressions(draw, signals: Signals, depth: int, literals: bool):
    """An expression and its width, following the toolchain's width rule: a
    binary operator is as wide as its wider operand; comparisons and logical
    operators are 1 bit wide."""
    if depth == 0 or draw(st.integers(0, 2)) == 0:
        return draw(leaves(signals, literals))

    kind = draw(st.sampled_from(["bitwise", "arithmetic", "unary", "compare", "shift", "logical"]))
    if kind == "bitwise":
        left, lw = draw(expressions(signals, depth - 1, WORD_LEVEL_CONSTANTS))
        right, rw = draw(expressions(signals, depth - 1, WORD_LEVEL_CONSTANTS))
        if not WORD_LEVEL_CONSTANTS:
            # x ^ x, x & ~x and the like fold to constants
            assume(left != right and UnaryOp("~", left) != right and UnaryOp("~", right) != left)
        return BinaryOp(left, draw(st.sampled_from(["&", "|", "^"])), right), max(lw, rw)
    if kind == "arithmetic":
        left, lw = draw(expressions(signals, depth - 1, literals=True))
        right, rw = draw(expressions(signals, depth - 1, literals=True))
        return BinaryOp(left, draw(st.sampled_from(["+", "-"])), right), max(lw, rw)
    if kind == "unary":
        operand, width = draw(expressions(signals, depth - 1, WORD_LEVEL_CONSTANTS))
        return UnaryOp(draw(st.sampled_from(["~", "-"])), operand), width
    if kind == "compare":
        left, _ = draw(expressions(signals, depth - 1, literals=True))
        right, _ = draw(expressions(signals, depth - 1, literals=True))
        return BinaryOp(left, draw(st.sampled_from(["==", "!="])), right), 1
    if kind == "shift":
        # the shift amount is a leaf: a wide computed amount makes the RTL
        # simulator build huge integers
        value, vw = draw(expressions(signals, depth - 1, literals=True))
        amount, aw = draw(leaves(signals, literals=True))
        if aw > vw and not WIDE_SHIFT_AMOUNTS:
            aw = vw
            amount = Number(f"{aw}'b{draw(st.integers(0, 2**aw - 1)):0{aw}b}")
        return BinaryOp(value, draw(st.sampled_from(["<<", ">>"])), amount), max(vw, aw)
    # logical: ! && || are 1 bit wide whatever their operands
    if draw(st.booleans()):
        return UnaryOp("!", draw(conditions(signals, depth - 1))), 1
    left = draw(conditions(signals, depth - 1))
    right = draw(conditions(signals, depth - 1))
    return BinaryOp(left, draw(st.sampled_from(["&&", "||"])), right), 1


@st.composite
def comb_trees(draw, target: str, signals: Signals, depth: int):
    """Assignments to `target` under nested if/else, assigning it on every path."""
    if depth == 0 or draw(st.booleans()):
        value, _ = draw(expressions(signals, MAX_DEPTH, WORD_LEVEL_CONSTANTS))
        return ProcAssignStmt(Identifier(target), "=", value)
    condition = draw(conditions(signals, 2))
    then_branch = draw(comb_trees(target, signals, depth - 1))
    else_branch = draw(comb_trees(target, signals, depth - 1))
    return IfStmt(condition, BlockStmt([then_branch]), BlockStmt([else_branch]))


@st.composite
def seq_trees(draw, target: str, target_width: int, signals: Signals, depth: int):
    """Non-blocking assignments to the register `target`, possibly under
    if/else; a path that does not assign it keeps its value."""
    if depth == 0 or draw(st.booleans()):
        value, width = draw(expressions(signals, MAX_DEPTH, WORD_LEVEL_CONSTANTS))
        if width < target_width and not NARROW_REGISTER_VALUES:
            # zero-extend explicitly: adding a zero as wide as the register
            value = BinaryOp(value, "+", Number(f"{target_width}'b{'0' * target_width}"))
        return ProcAssignStmt(Identifier(target), "<=", value)
    condition = draw(conditions(signals, 2))
    then_branch = BlockStmt([draw(seq_trees(target, target_width, signals, depth - 1))])
    else_branch = None
    if draw(st.booleans()):
        else_branch = BlockStmt([draw(seq_trees(target, target_width, signals, depth - 1))])
    return IfStmt(condition, then_branch, else_branch)


@st.composite
def designs(draw) -> Module:
    """A random module named `top`."""
    # data inputs
    widths = draw(st.lists(st.integers(1, MAX_WIDTH), min_size=1, max_size=3))
    while sum(widths) > MAX_INPUT_BITS:
        widths.pop()
    inputs = {name: width for name, width in zip("abc", widths)}
    clocked = draw(st.booleans())

    # outputs: kind and width first, so registers can be read before their
    # own logic is drawn
    outputs = {}
    for i in range(draw(st.integers(1, 3))):
        kinds = ["assign", "comb"] + (["register"] if clocked else [])
        outputs[f"y{i}"] = (draw(st.sampled_from(kinds)), draw(st.integers(1, MAX_WIDTH)))
    registers = {name: width for name, (kind, width) in outputs.items() if kind == "register"}

    readable: Signals = {**inputs, **(registers if REGISTER_FEEDBACK else {})}
    contents = []

    # intermediate wires, each read only by what comes after it
    for i in range(draw(st.integers(0, 2))):
        name = f"t{i}"
        value, width = draw(expressions(readable, MAX_DEPTH, WORD_LEVEL_CONSTANTS))
        if WIRE_WIDTH_CHANGES:
            width = draw(st.integers(1, MAX_WIDTH))
        contents += [WireDecl(name, _range(width)), AssignStmt(Identifier(name), value)]
        readable[name] = width

    for name, (kind, _) in outputs.items():
        if kind == "assign":
            value, _ = draw(expressions(readable, MAX_DEPTH, WORD_LEVEL_CONSTANTS))
            contents.append(AssignStmt(Identifier(name), value))
        elif kind == "comb":
            contents.append(AlwaysComb(draw(comb_trees(name, readable, 2))))
        else:
            tree = draw(seq_trees(name, registers[name], readable, 2))
            contents.append(AlwaysSeq("posedge", Identifier("clk"), tree))

    ports = [Port(Direction.INPUT, name, _range(width)) for name, width in inputs.items()]
    if clocked:
        ports.append(Port(Direction.INPUT, "clk"))
    ports += [
        Port(Direction.OUTPUT, name, _range(width), is_reg=(kind != "assign"))
        for name, (kind, width) in outputs.items()
    ]
    return Module("top", ports, contents)
