"""Advisory static review. No database calls, macro execution or external resolution."""

import argparse
import json
import re
import sqlite3
import struct
from pathlib import Path

import olefile
import sqlglot
import xlrd
from sqlglot import exp


def review_sql(code, db=None):
    parsed = sqlglot.parse(code, read="oracle")
    if len(parsed) != 1 or not isinstance(parsed[0], exp.Query):
        raise ValueError("Expected one query")
    tree = parsed[0]
    if any(isinstance(x, (exp.Into, exp.Lock, exp.DML, exp.DDL)) for x in tree.walk()):
        raise ValueError("Mutation or lock")
    tables = sorted({t.name.upper() for t in tree.find_all(exp.Table)})
    checks = [
        "Confirm entitlement predicates, grain, target metadata and control totals"
    ]
    if tree.find(exp.Star):
        checks.append("Check wildcard projection")
    if tree.find(exp.Distinct):
        checks.append("Check duplicate suppression and join grain")
    for block in tree.find_all(exp.Select):
        joins = block.args.get("joins", [])
        if not joins or not block.args.get("from_"):
            continue
        reached = {block.args["from_"].this.alias_or_name.upper()}
        edges = []
        for join in joins:
            if join.args.get("using"):
                reached.add(join.this.alias_or_name.upper())
        for condition in [block.args.get("where"), *(j.args.get("on") for j in joins)]:
            if condition is None:
                continue
            for eq in condition.find_all(exp.EQ):
                if eq.find_ancestor(exp.Select) is block and all(
                    isinstance(c, exp.Column) and c.table
                    for c in (eq.this, eq.expression)
                ):
                    edges.append({eq.this.table.upper(), eq.expression.table.upper()})
        for _ in joins:
            for edge in edges:
                if reached & edge:
                    reached.update(edge)
        if any(j.this.alias_or_name.upper() not in reached for j in joins):
            checks.append("Possible Cartesian product")
    if re.search(r"(?i)\b(TRUNC|TO_CHAR|NVL|UPPER)\s*\(", code):
        checks.append("Check function placement and predicate selectivity")
    if len(list(tree.find_all(exp.Select))) > 1:
        checks.append("Check correlated execution and pre-aggregation")
    result = {
        "objects": tables,
        "binds": sorted(set(re.findall(r":([A-Za-z_]\w*)", code))),
        "review": checks,
    }
    if db:
        c = sqlite3.connect(db.resolve().as_uri() + "?mode=ro", uri=True)
        result["observed_model_counts"] = {
            t: c.execute(
                "select count(distinct item) from refs where object_name=?", (t,)
            ).fetchone()[0]
            for t in tables
        }
        c.close()
    return result


def formulas(file):
    with olefile.OleFileIO(str(file)) as ole:
        data = ole.openstream("Workbook").read()
    i = 0
    while i + 4 <= len(data):
        tag, n = struct.unpack_from("<HH", data, i)
        i += 4
        if (
            tag == 6
            and n >= 35
            and data[i + 22] == 37
            and data[i + 31 : i + 33] == b"\x19\x10"
        ):
            yield struct.unpack_from("<HH", data, i + 23)
        i += n


def review_xls(file):
    w = xlrd.open_workbook(str(file))
    if w.biff_version != 80 or w.sheet_by_name("XDO_METADATA").visibility == 0:
        raise ValueError("Expected BIFF8 with hidden XDO_METADATA")
    names = {}
    for n in w.name_obj_list:
        if n.name.startswith("XDO_"):
            sheet, r1, r2, c1, c2 = n.area2d(clipped=False)
            if r2 > sheet.nrows or c2 > sheet.ncols:
                raise ValueError("Invalid reference")
            names[n.name] = [sheet.name, r1, r2, c1, c2]
    if not any(n.startswith("XDO_GROUP_") for n in names):
        raise ValueError("No repeating group")
    return {"names": names, "sum_ranges_zero_based": list(formulas(file))}


def review_rtf(file):
    s = file.read_text(encoding="latin1")
    if not s.startswith("{\\rtf") or s.count("{") != s.count("}"):
        raise ValueError("Check RTF structure")
    stack = []
    tags = re.findall(r"<\?([^?]+)\?>", s)
    for t in tags:
        op = t.split(":")[0]
        if op in ("for-each", "for-each-group", "if"):
            stack.append(op)
        if op.startswith("end ") and (not stack or stack.pop() != op[4:]):
            raise ValueError("Unbalanced instruction")
    if stack or not tags:
        raise ValueError("Unclosed or missing inline instructions")
    return {
        "inline_instructions": tags,
        "scope": "inline syntax only, confirm by Publisher preview",
    }


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("file", type=Path)
    p.add_argument("--catalog", type=Path)
    a = p.parse_args()
    fn = {
        ".rtf": review_rtf,
        ".xls": review_xls,
        ".sql": lambda file: review_sql(
            file.read_text(encoding="utf-8-sig"), a.catalog
        ),
    }
    print(json.dumps(fn[a.file.suffix.lower()](a.file), indent=2))
