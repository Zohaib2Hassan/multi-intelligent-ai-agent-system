"""Exact calculations. The AI may only choose one; this code does the arithmetic, so a number is never guessed."""
from __future__ import annotations

import ast
import math
import operator
import statistics

from .formats import number, show

OPERATIONS = {"sum": "Sum", "average": "Average", "median": "Median", "min": "Lowest", "max": "Highest", "count": "Number of rows",
              "distinct": "Number of different values", "stdev": "Standard deviation", "correlation": "Correlation"}
_TESTS = {"=": operator.eq, "!=": operator.ne, ">": operator.gt, ">=": operator.ge, "<": operator.lt, "<=": operator.le}
MAX_GROUPS = 50


def is_number(value) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def tidy(value):
    """No 0.30000000000000004."""
    if isinstance(value, float):
        value = float(f"{value:.12g}")
        return int(value) if value.is_integer() and abs(value) < 1e15 else value
    return value


def profile(table: dict) -> dict:
    """What a table holds: a type, empty cells and basic statistics for each column."""
    rows, columns = table["rows"], []
    for i, name in enumerate(table["columns"]):
        values = [r[i] for r in rows if r[i] not in (None, "")]
        numbers = [v for v in values if is_number(v)]
        about = {"name": name, "empty": len(rows) - len(values), "different": len({show(v) for v in values}),
                 "type": "empty" if not values else "number" if len(numbers) == len(values) else "mixed" if numbers else "text"}
        if numbers:
            about |= {"min": tidy(min(numbers)), "max": tidy(max(numbers)), "average": tidy(math.fsum(numbers) / len(numbers)),
                      "median": tidy(statistics.median(numbers)), "sum": tidy(math.fsum(numbers))}
            if len(numbers) > 1:
                about["stdev"] = tidy(statistics.stdev(numbers))
        columns.append(about)
    seen = [tuple(show(c) for c in r) for r in rows]
    return {"name": table["name"], "rows": len(rows), "duplicates": len(seen) - len(set(seen)), "columns": columns}


def cleaned(table: dict) -> tuple[list[list], str]:
    """A copy without spaces at the ends, empty rows and repeated rows, and a sentence about what changed."""
    kept, seen, empty, double = [], set(), 0, 0
    for r in table["rows"]:
        r = [" ".join(c.split()) if isinstance(c, str) else c for c in r]
        key = tuple(show(c) for c in r)
        if not any(key):
            empty += 1
        elif key in seen:
            double += 1
        else:
            seen.add(key)
            kept.append(r)
    return kept, f"Removed {empty} empty rows and {double} repeated rows. {len(kept)} rows remain."


def _column(table: dict, name) -> int:
    names = [c.casefold().strip() for c in table["columns"]]
    if not isinstance(name, str) or name.casefold().strip() not in names:
        raise ValueError("The table has no such column.")
    return names.index(name.casefold().strip())


def _condition(table: dict, c) -> tuple:
    if not isinstance(c, dict):
        raise ValueError("A condition is not valid.")
    i, test, wanted = _column(table, c.get("column")), c.get("test"), number(c.get("value"))
    if isinstance(wanted, bool) or not isinstance(wanted, (int, float, str)) or not isinstance(test, str) or test not in {*_TESTS, "contains"}:
        raise ValueError("A condition is not valid.")

    def check(row) -> bool:
        have = row[i]
        if have in (None, ""):
            return False
        if test == "contains":
            return show(wanted).casefold() in show(have).casefold()
        if is_number(have) and is_number(wanted):
            return _TESTS[test](have, wanted)
        if test in {"=", "!="}:
            return _TESTS[test](show(have).casefold().strip(), show(wanted).casefold().strip())
        return isinstance(have, str) and isinstance(wanted, str) and _TESTS[test](have, wanted)   # such as 2026-01-31
    return check, f"{table['columns'][i]} {'is' if test == '=' else 'is not' if test == '!=' else test} {show(wanted)}"


def calculate(table: dict, plan: dict) -> dict:
    """Run one planned calculation, or raise ValueError when it does not fit the table."""
    operation = plan.get("operation")
    if not isinstance(operation, str) or operation not in OPERATIONS:
        raise ValueError("Unknown calculation.")
    where = plan.get("where") or []
    if not isinstance(where, list) or len(where) > 6:
        raise ValueError("The conditions are not valid.")
    tests = [_condition(table, c) for c in where]
    rows = [r for r in table["rows"] if all(check(r) for check, _ in tests)]
    needs = operation != "count"
    column = _column(table, plan.get("column")) if needs else None
    second = _column(table, plan.get("column2")) if operation == "correlation" else None
    group = _column(table, plan["group_by"]) if plan.get("group_by") else None
    if group is not None and operation == "correlation":
        raise ValueError("A correlation cannot be split into groups.")
    skipped = 0

    def one(part: list[list]):
        nonlocal skipped
        if operation == "count":
            return len(part)
        if operation == "distinct":
            return len({show(r[column]).casefold() for r in part if r[column] not in (None, "")})
        if operation == "correlation":
            pairs = [(r[column], r[second]) for r in part if is_number(r[column]) and is_number(r[second])]
            skipped += len(part) - len(pairs)
            try:
                return tidy(statistics.correlation(*zip(*pairs)))
            except (statistics.StatisticsError, TypeError) as exc:
                raise ValueError("There are not enough different numbers for a correlation.") from exc
        values = [r[column] for r in part if is_number(r[column])]
        skipped += len(part) - len(values)
        if len(values) < (2 if operation == "stdev" else 1):
            return None
        return tidy({"sum": math.fsum, "average": lambda v: math.fsum(v) / len(v), "median": statistics.median, "min": min, "max": max,
                     "stdev": statistics.stdev}[operation](values))

    label = OPERATIONS[operation]
    if needs:
        label += f" of {table['columns'][column]}" + (f" with {table['columns'][second]}" if second is not None else "")
    if group is not None:
        label += f" for each {table['columns'][group]}"
    if tests:
        label += " where " + " and ".join(text for _, text in tests)
    out = {"label": label, "rows": len(rows)}
    if group is not None:
        groups: dict[str, list] = {}
        for r in rows:
            groups.setdefault(show(r[group]) or "(empty)", []).append(r)
        values = {name: one(part) for name, part in groups.items()}
        found = [(name, value) for name, value in values.items() if value is not None]
        found.sort(key=lambda g: g[1], reverse=operation != "min")
        out |= {"groups": found[:MAX_GROUPS], "more": max(0, len(found) - MAX_GROUPS), "without": [name for name, value in values.items() if value is None][:MAX_GROUPS]}
        if not found:
            raise ValueError("No numbers were found for this calculation.")
    else:
        out["value"] = one(rows)
        if out["value"] is None:
            raise ValueError("No numbers were found for this calculation.")
        if operation in {"min", "max"}:
            r = next(r for r in rows if is_number(r[column]) and tidy(r[column]) == out["value"])
            out["row"] = "; ".join(f"{h}: {show(c)}" for h, c in zip(table["columns"], r) if c not in (None, ""))
    return out | {"skipped": skipped}


_MATHS = {ast.Add: operator.add, ast.Sub: operator.sub, ast.Mult: operator.mul, ast.Div: operator.truediv, ast.Pow: operator.pow, ast.USub: operator.neg}


def arithmetic(text) -> tuple[float, list]:
    """(result, numbers used) of + - * / ** and brackets. Nothing else is accepted, so no code can run."""
    if not isinstance(text, str) or len(text) > 200:
        raise ValueError("The calculation is not valid.")
    used: list = []

    def value(node):
        if isinstance(node, ast.Constant) and is_number(node.value):
            used.append(node.value)
            return node.value
        if isinstance(node, ast.UnaryOp) and type(node.op) in _MATHS:
            return -value(node.operand)
        if isinstance(node, ast.BinOp) and type(node.op) in _MATHS:
            a, b = value(node.left), value(node.right)
            if isinstance(node.op, ast.Pow) and (abs(b) > 100 or abs(a) > 1e6):
                raise ValueError("The numbers are too large.")
            return _MATHS[type(node.op)](a, b)
        raise ValueError("Only + - * / ** and brackets are allowed.")
    try:
        result = value(ast.parse(text.replace("^", "**").replace("×", "*").replace("÷", "/"), mode="eval").body)
        if isinstance(result, complex) or not math.isfinite(result):
            raise ValueError("The calculation has no result.")
    except (SyntaxError, ZeroDivisionError, OverflowError, RecursionError, MemoryError) as exc:
        raise ValueError("The calculation is not valid.") from exc
    return tidy(result), used
