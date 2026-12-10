"""Turn an AST back into HDL source text.

Every binary operation is printed inside parentheses so that the text reflects
operator precedence rules. For any module `m`:

    parse_hdl(format_module(m)) == [m]
"""

from __future__ import annotations

from .ast_nodes import (
    AlwaysComb,
    AlwaysSeq,
    AssignStmt,
    BinaryOp,
    BlockStmt,
    Expression,
    Identifier,
    IfStmt,
    Indexed,
    Instance,
    Module,
    Number,
    ParenExpr,
    Port,
    ProcAssignStmt,
    Range,
    RegDecl,
    Statement,
    UnaryOp,
    WireDecl,
)

INDENT = "    "


def format_range(rng: Range | None) -> str:
    return "" if rng is None else f"[{rng.msb}:{rng.lsb}] "


def format_expression(expr: Expression) -> str:
    if isinstance(expr, Identifier):
        return expr.name
    if isinstance(expr, Number):
        return expr.value
    if isinstance(expr, Indexed):
        if expr.index is not None:
            return f"{expr.base.name}[{expr.index.index}]"
        return f"{expr.base.name}[{expr.range.msb}:{expr.range.lsb}]"
    if isinstance(expr, UnaryOp):
        return f"{expr.op}{format_expression(expr.operand)}"
    if isinstance(expr, BinaryOp):
        return f"({format_expression(expr.left)} {expr.op} {format_expression(expr.right)})"
    if isinstance(expr, ParenExpr):
        return f"({format_expression(expr.expr)})"
    raise TypeError(f"not an expression: {expr!r}")


def format_statement(stmt: Statement, depth: int = 1) -> list[str]:
    pad = INDENT * depth
    if isinstance(stmt, ProcAssignStmt):
        target = format_expression(stmt.target)
        return [f"{pad}{target} {stmt.op} {format_expression(stmt.expr)};"]
    if isinstance(stmt, BlockStmt):
        lines = [f"{pad}begin"]
        for inner in stmt.statements:
            lines += format_statement(inner, depth + 1)
        return lines + [f"{pad}end"]
    if isinstance(stmt, IfStmt):
        then_branch = stmt.then_stmts
        if stmt.else_stmts is not None and isinstance(then_branch, IfStmt):
            # without begin/end the else would attach to the inner if
            then_branch = BlockStmt([then_branch])
        lines = [f"{pad}if ({format_expression(stmt.condition)})"]
        lines += format_statement(then_branch, depth + 1)
        if stmt.else_stmts is not None:
            lines += [f"{pad}else"] + format_statement(stmt.else_stmts, depth + 1)
        return lines
    raise TypeError(f"not a statement: {stmt!r}")


def format_port(port: Port) -> str:
    reg = "reg " if port.is_reg else ""
    return f"{port.direction.value} {reg}{format_range(port.range)}{port.name}"


def format_item(item) -> list[str]:
    """One module item (declaration, assignment, process, or instance) as lines."""
    if isinstance(item, WireDecl):
        return [f"{INDENT}wire {format_range(item.range)}{item.name};"]
    if isinstance(item, RegDecl):
        return [f"{INDENT}reg {format_range(item.range)}{item.name};"]
    if isinstance(item, AssignStmt):
        lhs, rhs = format_expression(item.lhs), format_expression(item.rhs)
        return [f"{INDENT}assign {lhs} = {rhs};"]
    if isinstance(item, AlwaysComb):
        return [f"{INDENT}always : comb"] + format_statement(item.stmt, 2)
    if isinstance(item, AlwaysSeq):
        header = f"{INDENT}always : seq @({item.edge} {item.signal.name})"
        return [header] + format_statement(item.statements, 2)
    if isinstance(item, Instance):
        params = ", ".join(f".{p.name}({format_expression(p.value)})" for p in item.params)
        connections = ", ".join(
            f".{c.port_name}({format_expression(c.expr)})" for c in item.connections
        )
        overrides = f" #({params})" if params else ""
        return [f"{INDENT}{item.module_name}{overrides} {item.instance_name} ({connections});"]
    raise TypeError(f"not a module item: {item!r}")


def format_module(module: Module) -> str:
    ports = ",\n".join(f"{INDENT}{format_port(port)}" for port in module.ports)
    lines = [f"module {module.name}(\n{ports}\n);"]
    for item in module.contents:
        lines += format_item(item)
    lines.append("endmodule")
    return "\n".join(lines) + "\n"
