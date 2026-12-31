"""Rank local source queries by direct table, join and field coverage."""

import argparse
import json
from collections import defaultdict
from pathlib import Path

from graph import facts, ro


def recommend(graph, sql):
    wanted = facts(sql)
    tables = {a for k, a, b in wanted if k == "reads"}
    if not tables:
        raise ValueError("No resolved base tables")
    db = ro(graph)
    try:
        lookup = defaultdict(set)
        for k, i, q, a, b in db.execute(
            "select kind,src,seq,a,b from edge where kind in ('reads','column','equality')"
        ):
            if (k, a, b) in wanted:
                lookup[i, q].add((k, a, b))
        weights = {"reads": 4, "column": 1, "equality": 6}
        score = lambda s: sum(weights[k] for k, a, b in s)
        full = score(wanted)
        ranked = []
        for (i, q), hits in lookup.items():
            if not any(k == "reads" for k, a, b in hits):
                continue
            ranked.append(
                {
                    "model": i,
                    "query": q,
                    "coverage": round(100 * score(hits) / full, 1),
                    "tables": sorted(a for k, a, b in hits if k == "reads"),
                    "joins": sorted(
                        a + " = " + b for k, a, b in hits if k == "equality"
                    ),
                    "matched_columns": sorted(
                        a + "." + b for k, a, b in hits if k == "column"
                    ),
                    "missing": sorted(
                        a
                        + ("." if k == "column" else " = " if k == "equality" else "")
                        + b
                        for k, a, b in wanted - hits
                    ),
                }
            )
        ranked.sort(key=lambda r: (-r["coverage"], r["model"], r["query"]))
        return {
            "scoring": "4 per object, 6 per equality, 1 per column. Coverage measures overlap only.",
            "source_queries": len(ranked),
            "candidates": ranked[:5],
            "advice": "Compare grain, filters and data access before reuse. No query imported."
            if ranked
            else "No direct matches. Validate against published and tenant metadata.",
        }
    finally:
        db.close()


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("graph", type=Path)
    p.add_argument("sql", type=Path)
    a = p.parse_args()
    print(
        json.dumps(recommend(a.graph, a.sql.read_text(encoding="utf-8-sig")), indent=2)
    )
